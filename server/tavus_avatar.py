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
# A full-pipeline PAL greets on join in its own voice, and audio echo sent while
# it is still talking is dropped — that swallowed the kiosk's welcome line. A
# one-word custom greeting finishes long before the first kiosk line arrives.
_GREETING = os.environ.get("SS_TAVUS_GREETING", "नमस्ते।")
_ECHO_SR = 16000          # 1 s of PCM16 @16 kHz = 32 KB raw, ~43 KB base64 (< 64 KB cap)
_CHUNK_BYTES = 44800      # 1.4 s of PCM16 @16 kHz -> ~60 KB base64, under the 64 KB cap
_SDK = Path(__file__).resolve().parent / "static" / "tavus-avatar-sdk.js"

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


_poster: dict | None = None


@router.get("/api/avatar/info")
def info() -> dict:
    """Still photo of the face for the idle Welcome screen (no billable call
    until the patient taps Get Started). Uses the PAL's default face unless
    SS_TAVUS_FACE_ID overrides it; cached after the first lookup."""
    global _poster
    if _poster is None:
        thumb = None
        try:
            face = _FACE
            if not face and _PAL:
                face = _call("GET", f"/v2/pals/{_PAL}").get("default_face_id")
            if face:
                f = _call("GET", f"/v2/faces/{face}")
                thumb = f.get("thumbnail_image_url")
        except HTTPException:
            return {"thumbnail": None, "name": "Swasthya Sakhi"}  # retry next time
        _poster = {"thumbnail": thumb, "name": "Swasthya Sakhi"}
    return _poster


def _say_audio(cid: str, text: str, lang: str) -> bool:
    try:
        from server.main import PIPELINE  # late import: avoids a circular import
        logical = "tts_en" if lang == "en" else "tts"
        tts = PIPELINE.models.get(logical)
        # Ask ElevenLabs for 16 kHz PCM directly via the spec's sample_rate.
        tts.spec = {**tts.spec, "sample_rate": _ECHO_SR}
        audio = tts.synthesize(text, lang=lang)
    except Exception as exc:  # noqa: BLE001 - fall back to Tavus TTS
        log.warning("ElevenLabs audio echo unavailable (%s); using text echo", exc)
        return False
    pcm = audio.data[44:]  # strip the 44-byte WAV header -> raw PCM16 LE mono
    inference_id = uuid.uuid4().hex
    chunks = [pcm[i:i + _CHUNK_BYTES] for i in range(0, len(pcm), _CHUNK_BYTES)] or [b""]
    for n, chunk in enumerate(chunks):
        _app_message(cid, "conversation.echo", {
            "modality": "audio",
            "audio": base64.b64encode(chunk).decode("ascii"),
            "sample_rate": _ECHO_SR,
            "inference_id": inference_id,
            "done": n == len(chunks) - 1,
        })
    return True


def _lang_of(text: str) -> str:
    return "hi" if any("ऀ" <= ch <= "ॿ" for ch in text) else "en"


@router.post("/api/avatar/say")
def say(body: SayBody) -> dict:
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "text is empty")
    cid = body.session_id
    if _VOICE == "elevenlabs" and _say_audio(cid, text, _lang_of(text)):
        return {"ok": True, "mode": "audio"}
    _app_message(cid, "conversation.echo", {"modality": "text", "text": text, "done": True})
    return {"ok": True, "mode": "text"}


@router.post("/api/avatar/heartbeat")
def heartbeat(body: EndBody) -> dict:
    return {"ok": True}  # Tavus timeouts bound the call; nothing to defer here


@router.post("/api/avatar/end")
def end(body: EndBody) -> dict:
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
