"""ElevenLabs Scribe STT adapter — server-side answer transcription for the
GPU-free web demo (cloud_api), where faster-whisper is not installed.

The kiosk normally sends Chrome's own transcript with each spoken answer. When
it can't (another browser, a noisy room, the recognizer returned nothing), the
recording would otherwise be stored with NO words — the doctor would get an
empty answer and a spoken "yes" to a danger sign would be missed. This adapter
transcribes that recording instead.

Model choice (measured on a Marwadi answer, 2026-12-07): ``scribe_v2`` keeps
the patient's own words nearly verbatim ("हाँ दो दिना सुं घणो माथो दुखै …"),
while ``scribe_v1`` silently rewrote them into standard Hindi ("दो दिन से बहुत
सिर दर्द है …") — wrong for a medical record. Marwadi has no language code of
its own (``mwr`` is rejected), so it is sent as Hindi (``hin``), which also beat
auto-detection.

Env: ``SS_ELEVENLABS_API_KEY`` (required, same key as the TTS voice),
``SS_ELEVENLABS_STT_MODEL`` (optional override of the spec's model).
"""

from __future__ import annotations

import json
import mimetypes
import os
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from core.model_manager import register_adapter
from models.stt_base import STTAdapterBase, STTUnavailable, Transcript

_API = "https://api.elevenlabs.io/v1/speech-to-text"

# Kiosk language -> Scribe language_code (ISO 639-3). Marwadi -> Hindi: no code
# of its own, same script, and forcing Hindi transcribed it better than auto.
_LANG = {"hi": "hin", "mwr": "hin", "en": "eng", "mr": "mar", "bn": "ben",
         "ta": "tam", "te": "tel"}

_TYPES = {".webm": "audio/webm", ".ogg": "audio/ogg", ".wav": "audio/wav",
          ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".mp4": "audio/mp4"}


def _multipart(fields: dict[str, str], filename: str, content_type: str,
               data: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    out = bytearray()
    for name, value in fields.items():
        out += (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'
                f"\r\n\r\n{value}\r\n").encode("utf-8")
    out += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
            f'filename="{filename}"\r\nContent-Type: {content_type}\r\n\r\n').encode("utf-8")
    out += data + b"\r\n" + f"--{boundary}--\r\n".encode("utf-8")
    return bytes(out), f"multipart/form-data; boundary={boundary}"


class ElevenLabsSTTAdapter(STTAdapterBase):
    default_vram_mb = 0

    def vram_mb(self) -> int:
        return 0

    def _build(self):
        key = os.environ.get("SS_ELEVENLABS_API_KEY") or os.environ.get("ELEVENLABS_API_KEY")
        if not key:
            raise STTUnavailable("SS_ELEVENLABS_API_KEY not set — ElevenLabs STT unavailable")
        return {
            "key": key,
            "model": os.environ.get("SS_ELEVENLABS_STT_MODEL") or self.spec.get("model", "scribe_v2"),
            "timeout": float(self.spec.get("timeout_s", 30)),
        }

    def _transcribe(self, audio_path: str, lang: str) -> Transcript:
        h = self._handle
        path = Path(audio_path)
        data = path.read_bytes()
        if not data:
            return Transcript(text="", lang=lang, confidence=0.0)
        ctype = _TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] \
            or "application/octet-stream"
        fields = {"model_id": h["model"], "tag_audio_events": "false"}
        code = _LANG.get((lang or "").lower())
        if code:
            fields["language_code"] = code
        body, ct = _multipart(fields, path.name, ctype, data)
        req = urllib.request.Request(_API, data=body,
                                     headers={"xi-api-key": h["key"], "Content-Type": ct})
        try:
            with urllib.request.urlopen(req, timeout=h["timeout"]) as resp:
                out = json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode("utf-8", "replace")
            raise STTUnavailable(f"ElevenLabs STT HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise STTUnavailable(f"ElevenLabs STT unreachable: {exc}") from exc
        text = " ".join(str(out.get("text") or "").split())
        prob = out.get("language_probability")
        return Transcript(text=text, lang=lang,
                          confidence=float(prob) if isinstance(prob, (int, float)) else None)


register_adapter("elevenlabs_stt",
                 lambda logical_name, spec, env: ElevenLabsSTTAdapter(logical_name, spec, env))
