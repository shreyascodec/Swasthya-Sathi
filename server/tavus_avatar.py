"""Direct Tavus CVI avatar — replaces the Brenin proxy when SS_TAVUS_API_KEY is set.

Same /api/avatar/* contract the kiosk bundle already speaks, so the built UI is
unchanged. The browser joins the Tavus (Daily) room through a drop-in
``<brenin-avatar>`` element served from /api-b-v1/sdk/brenin-avatar-sdk.js;
every spoken line goes through POST /api/avatar/say, where the SERVER:

  * voice=elevenlabs (default): synthesises the line with ElevenLabs (the key
    never leaves this box) and streams it to the PAL as Tavus *audio echo*, so
    the face lip-syncs the ElevenLabs voice;
  * voice=tavus, or if ElevenLabs fails: sends *text echo* (Tavus's own TTS).

The PAL is an echo-mode PAL (pipeline_mode=echo): it speaks only our lines —
no LLM, no listening. Tavus ends the call itself when the kiosk leaves
(participant_left_timeout) or at max_call_duration, so billing is bounded even
if /end is never called.

Env: SS_TAVUS_API_KEY, SS_TAVUS_PAL_ID, SS_TAVUS_FACE_ID, SS_TAVUS_VOICE.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path

import urllib.error
import urllib.request

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

log = logging.getLogger("swasthya.tavus")

TAVUS_BASE = "https://tavusapi.com"
_KEY = os.environ.get("SS_TAVUS_API_KEY", "")
_PAL = os.environ.get("SS_TAVUS_PAL_ID", "")
_FACE = os.environ.get("SS_TAVUS_FACE_ID", "")
_VOICE = os.environ.get("SS_TAVUS_VOICE", "elevenlabs").lower()
# A full-pipeline PAL greets on join in its OWN (Tavus) voice, and audio echo
# sent while it is still talking is dropped — that swallowed the kiosk's welcome
# line. So the join greeting must be (near) silent: a bare danda. It must NOT be
# a real word: every new conversation plays it — and the kiosk starts a new one
# on the idle screen, on each return to idle and after 2 idle minutes — so a
# spoken greeting ("खम्मा घणी") was heard again "in between", in a different
# voice from the ElevenLabs welcome line that already greets the patient.
_GREETING = os.environ.get("SS_TAVUS_GREETING", "।")
_ECHO_SR = 16000          # 1 s of PCM16 @16 kHz = 32 KB raw, ~43 KB base64 (< 64 KB cap)
_CHUNK_BYTES = 44800      # 1.4 s of PCM16 @16 kHz -> ~60 KB base64, under the 64 KB cap
_BYTES_PER_S = _ECHO_SR * 2
_TAIL = b"\x00\x00" * (_ECHO_SR // 5)   # 200 ms of silence closes each line (done=True)
_SDK = Path(__file__).resolve().parent / "static" / "tavus-avatar-sdk.js"


# --- one speaker per conversation -------------------------------------------
# Every kiosk screen speaks its own line. A /say used to run to completion no
# matter what: ElevenLabs synthesis plus chunk upload outlasted the audio, so
# when the patient moved to the next screen the PREVIOUS line kept arriving
# after the browser's interrupt (the old dialogue "continued" on the new page)
# and was then chopped mid-word when the new line's audio landed. Two /say calls
# also ran in parallel threads and could interleave chunks.
#
# Now each conversation has a generation counter: a new line bumps it at once,
# and any older line still streaming stops before its next chunk. If the face
# may still be talking it is silenced with ONE conversation.interrupt (the
# browser's own Daily interrupt does not stop this PAL): immediately, in
# parallel with opening the new audio, when no old chunk is mid-upload; else
# right after that upload lands, so the interrupt can never be overtaken by a
# stale chunk. Each Tavus API call costs ~1-1.4 s, so a second interrupt would
# delay the new line by that much. Lines are sent one at a time under a
# per-conversation lock, so chunks of two lines can never interleave.
#
# Measured from the box: ElevenLabs streams a 7.6 s line in ~0.5 s, while each
# 1.4 s chunk takes ~0.9 s to upload to Tavus — the upload, not synthesis, sets
# the pace, so chunks stay 1.4 s (smaller ones would fall behind playback).
class _Conv:
    __slots__ = ("gen", "send", "until", "touched", "sending")

    def __init__(self) -> None:
        self.gen = 0
        self.send = threading.Lock()
        self.until = 0.0          # monotonic time the last line's audio should end
        self.touched = time.monotonic()
        self.sending = False      # a chunk upload is in flight right now


_convs: dict[str, _Conv] = {}
_convs_lock = threading.Lock()


def _claim(cid: str) -> tuple[_Conv, int]:
    """Register a new line for ``cid``; every older line becomes stale."""
    now = time.monotonic()
    with _convs_lock:
        if len(_convs) > 64:   # drop conversations idle for an hour
            for k in [k for k, v in _convs.items() if now - v.touched > 3600]:
                _convs.pop(k, None)
        c = _convs.get(cid)
        if c is None:
            c = _convs[cid] = _Conv()
        c.gen += 1
        c.touched = now
        return c, c.gen


def _interrupt(cid: str) -> None:
    try:
        _app_message(cid, "conversation.interrupt")
    except HTTPException:
        pass   # best effort: the browser also interrupts on a screen change

router = APIRouter()


def enabled() -> bool:
    return bool(_KEY and (_PAL or _FACE))


def _call(method: str, path: str, body: dict | None = None, timeout: float = 30) -> dict:
    req = urllib.request.Request(
        TAVUS_BASE + path, method=method,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers={"x-api-key": _KEY, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        detail = e.read()[:300].decode("utf-8", "replace")
        log.warning("Tavus %s %s -> %s %s", method, path, e.code, detail)
        raise HTTPException(502 if e.code >= 500 else e.code, f"tavus: {detail}") from e
    except (urllib.error.URLError, OSError) as e:
        raise HTTPException(502, f"tavus unreachable: {e}") from e


_http = None


def _client():
    """One keep-alive HTTPS connection for app messages. A fresh TLS handshake
    per audio chunk (~1.7 s from India) was slower than the audio itself, so the
    face paused between chunks; reusing the connection keeps us ahead of playback."""
    global _http
    if _http is None:
        import httpx2
        _http = httpx2.Client(base_url=TAVUS_BASE, timeout=30.0,
                              headers={"x-api-key": _KEY})
    return _http


def _app_message(conv_id: str, event_type: str, properties: dict | None = None) -> None:
    body: dict = {"message_type": "conversation", "event_type": event_type}
    if properties is not None:
        body["properties"] = properties
    r = _client().post(f"/v2/conversations/{conv_id}/send-app-message", json=body)
    if r.status_code >= 400:
        log.warning("Tavus app-message %s -> %s %s", event_type, r.status_code, r.text[:200])
        raise HTTPException(502 if r.status_code >= 500 else r.status_code, f"tavus: {r.text[:200]}")


class SessionBody(BaseModel):
    language: str | None = "hi"
    languages: list[str] | None = None
    greeting: str | None = ""
    system_prompt: str | None = None
    conversational_context: str | None = None


class SayBody(BaseModel):
    session_id: str
    text: str
    session_token: str | None = None


class EndBody(BaseModel):
    session_id: str
    session_token: str | None = None


@router.post("/api/avatar/session")
def session(body: SessionBody) -> dict:
    payload: dict = {
        "conversation_name": "Swasthya Sakhi",
        "properties": {
            "max_call_duration": 900,
            "participant_left_timeout": 20,
            "participant_absent_timeout": 90,
        },
    }
    if _GREETING.strip():
        payload["custom_greeting"] = _GREETING
    if _PAL:
        payload["pal_id"] = _PAL
    if _FACE:
        payload["face_id"] = _FACE
    d = _call("POST", "/v2/conversations", payload)
    cid, url = d.get("conversation_id"), d.get("conversation_url")
    if not cid or not url:
        raise HTTPException(502, "tavus session missing id/url")
    log.info("Tavus conversation %s started", cid)
    # session_token = the Daily room URL the drop-in element joins.
    return {"session_id": cid, "session_token": url, "avatar_id": _FACE or _PAL}


_POSTER = Path(__file__).resolve().parent / "static" / "avatar-poster.jpg"


@router.get("/api/avatar/info")
def info() -> dict:
    """Still photo for the idle Welcome screen (no billable call until the
    patient taps Get Started). Served from this box — no Tavus API or CDN call
    — so the starting screen always shows the face. Replace
    server/static/avatar-poster.jpg when the PAL's face changes."""
    return {"thumbnail": "/avatar-poster.jpg" if _POSTER.exists() else None,
            "name": "Swasthya Sakhi"}


@router.get("/avatar-poster.jpg")
def poster() -> Response:
    return Response(_POSTER.read_bytes(), media_type="image/jpeg",
                    headers={"Cache-Control": "public, max-age=3600"})


def _open_audio(text: str, lang: str):
    """PCM16 16 kHz for ``text`` as an iterator of byte strings: streamed from
    ElevenLabs when the adapter supports it (first audio in ~1-2 s), else one
    synthesised block. None means fall back to Tavus's own TTS (text echo)."""
    try:
        from server.main import PIPELINE  # late import: avoids a circular import
        tts = PIPELINE.models.get("tts_en" if lang == "en" else "tts")
        if hasattr(tts, "open_stream"):
            return tts.open_stream(text, lang, _ECHO_SR)
        tts.spec = {**tts.spec, "sample_rate": _ECHO_SR}
        return iter([tts.synthesize(text, lang=lang).data[44:]])   # strip WAV header
    except Exception as exc:  # noqa: BLE001 - fall back to Tavus TTS
        log.warning("ElevenLabs audio echo unavailable (%s); using text echo", exc)
        return None


def _close(pcm_iter) -> None:
    close = getattr(pcm_iter, "close", None)
    if close:
        close()                            # stop the ElevenLabs download too


def _stream_echo(cid: str, c: _Conv, gen: int, pcm_iter) -> dict:
    """Send ``pcm_iter`` to the face as audio echo in 1.4 s chunks, as soon as
    each chunk is ready. Caller holds ``c.send``. Stops (without finishing) the
    moment a newer line is claimed for this conversation."""
    inference_id = uuid.uuid4().hex
    sent = 0                       # bytes of audio already sent
    t0 = None

    def send(chunk: bytes, done: bool) -> None:
        nonlocal sent, t0
        c.sending = True
        try:
            _app_message(cid, "conversation.echo", {
                "modality": "audio", "audio": base64.b64encode(chunk).decode("ascii"),
                "sample_rate": _ECHO_SR, "inference_id": inference_id, "done": done,
            })
        finally:
            c.sending = False
        now = time.monotonic()
        if t0 is None:
            t0 = now
        sent += len(chunk)
        c.until = t0 + sent / _BYTES_PER_S + 0.3

    def stale() -> dict:
        return {"superseded": True, "audio_s": round(sent / _BYTES_PER_S, 2)}

    try:
        buf = bytearray()
        for part in pcm_iter:
            if c.gen != gen:
                return stale()
            buf += part
            while len(buf) >= _CHUNK_BYTES:
                if c.gen != gen:
                    return stale()
                chunk = bytes(buf[:_CHUNK_BYTES])
                del buf[:_CHUNK_BYTES]
                send(chunk, done=False)
        if c.gen != gen:
            return stale()
        last = bytes(buf[: len(buf) // 2 * 2]) + _TAIL
        if len(last) > _CHUNK_BYTES:
            # The remainder + tail would exceed Tavus's ~64 KB message cap -> 413,
            # and the line's ending would be lost. Send them as two messages.
            send(last[:_CHUNK_BYTES], done=False)
            last = last[_CHUNK_BYTES:]
        send(last, done=True)
        return {"superseded": False, "audio_s": round(sent / _BYTES_PER_S, 2)}
    finally:
        _close(pcm_iter)


def _text_echo(cid: str, c: _Conv, gen: int, text: str) -> dict:
    """Tavus-TTS fallback for one line. Caller holds ``c.send``."""
    _app_message(cid, "conversation.echo", {"modality": "text", "text": text, "done": True})
    c.until = time.monotonic() + max(2.0, len(text) * 0.08)
    return {"superseded": False}


def _lang_of(text: str) -> str:
    return "hi" if any("ऀ" <= ch <= "ॿ" for ch in text) else "en"


@router.post("/api/avatar/say")
def say(body: SayBody) -> dict:
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "text is empty")
    cid = body.session_id
    c, gen = _claim(cid)             # older lines for this face stop before their next chunk
    cut = None
    if time.monotonic() < c.until and not c.sending:
        # The previous screen's line is still playing and no chunk of it is in
        # flight: silence it now, while the new audio is being opened.
        c.until = 0.0
        cut = threading.Thread(target=_interrupt, args=(cid,), daemon=True)
        cut.start()
    pcm = _open_audio(text, _lang_of(text)) if _VOICE == "elevenlabs" else None
    with c.send:                     # the older line has let go by now
        if cut is not None:
            cut.join()               # the interrupt must reach Tavus before our audio
        if c.gen != gen:             # an even newer line arrived meanwhile
            _close(pcm)
            return {"ok": True, "mode": "superseded", "superseded": True}
        if time.monotonic() < c.until:
            c.until = 0.0            # an old chunk was mid-upload; it has landed — cut once
            _interrupt(cid)
        if pcm is not None:
            return {"ok": True, "mode": "audio", **_stream_echo(cid, c, gen, pcm)}
        return {"ok": True, "mode": "text", **_text_echo(cid, c, gen, text)}


@router.post("/api/avatar/heartbeat")
def heartbeat(body: EndBody) -> dict:
    return {"ok": True}  # Tavus timeouts bound the call; nothing to defer here


@router.post("/api/avatar/end")
def end(body: EndBody) -> dict:
    with _convs_lock:
        c = _convs.pop(body.session_id, None)
    if c is not None:
        c.gen += 1                 # stop any line still streaming to this face
    try:
        _call("POST", f"/v2/conversations/{body.session_id}/end")
        log.info("Tavus conversation %s ended", body.session_id)
        return {"status": True}
    except HTTPException:
        return {"status": False}


@router.get("/api-b-v1/sdk/brenin-avatar-sdk.js")
def sdk() -> Response:
    return Response(_SDK.read_text(encoding="utf-8"), media_type="application/javascript",
                    headers={"Cache-Control": "no-cache"})
