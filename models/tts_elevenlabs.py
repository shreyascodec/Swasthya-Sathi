"""ElevenLabs TTS adapter — hosted voice for the GPU-free web demo (cloud_api).

Speaks Hindi and English with one multilingual voice, so the box needs neither
Kokoro (GPU-preferred) nor Piper. Requests raw 16-bit PCM and wraps it with the
base class's WAV helper, so the voice stage / avatar endpoints see the same
Audio object as with the local engines.

Env: ``SS_ELEVENLABS_API_KEY`` (required), ``SS_ELEVENLABS_VOICE_ID`` and
``SS_ELEVENLABS_MODEL`` (optional overrides of the spec).
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

from core.model_manager import register_adapter
from models.tts_base import Audio, TTSAdapterBase, TTSUnavailable

_API = "https://api.elevenlabs.io/v1/text-to-speech/{voice}?output_format=pcm_{sr}"
_STREAM_API = "https://api.elevenlabs.io/v1/text-to-speech/{voice}/stream?output_format=pcm_{sr}"


class ElevenLabsTTSAdapter(TTSAdapterBase):
    default_vram_mb = 0
    warm_text = "नमस्ते"

    def vram_mb(self) -> int:
        return 0

    def warm(self) -> None:
        # Don't spend API characters on boot; just validate config.
        try:
            self.load()
        except TTSUnavailable:
            pass

    def _build(self):
        key = os.environ.get("SS_ELEVENLABS_API_KEY") or os.environ.get("ELEVENLABS_API_KEY")
        if not key:
            raise TTSUnavailable("SS_ELEVENLABS_API_KEY not set — ElevenLabs TTS unavailable")
        return {
            "key": key,
            "voice": os.environ.get("SS_ELEVENLABS_VOICE_ID") or self.spec.get("voice", "21m00Tcm4TlvDq8ikWAM"),
            "model": os.environ.get("SS_ELEVENLABS_MODEL") or self.spec.get("model", "eleven_multilingual_v2"),
        }

    def _synthesize(self, text: str, lang: str) -> Audio:
        h = self._handle
        sr = int(self.spec.get("sample_rate", 22050))
        body = {"text": text, "model_id": h["model"]}
        if lang and h["model"].startswith(("eleven_flash_v2_5", "eleven_turbo_v2_5")):
            body["language_code"] = lang  # only the v2.5 models accept this
        req = urllib.request.Request(
            _API.format(voice=h["voice"], sr=sr),
            data=json.dumps(body).encode("utf-8"),
            headers={"xi-api-key": h["key"], "Content-Type": "application/json",
                     "Accept": "audio/pcm"},
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                pcm = resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode("utf-8", "replace")
            raise TTSUnavailable(f"ElevenLabs HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise TTSUnavailable(f"ElevenLabs unreachable: {exc}") from exc
        if len(pcm) % 2:
            pcm = pcm[:-1]
        self.sample_rate = sr
        return Audio(data=self.pcm_to_wav(pcm, sr), sample_rate=sr,
                     duration_ms=int(len(pcm) / 2 / sr * 1000), lang=lang)

    def open_stream(self, text: str, lang: str, sample_rate: int):
        """Start a streaming synthesis and return an iterator of raw PCM16 LE
        mono bytes as ElevenLabs produces them. The request is made HERE, so an
        auth/quota/network error raises TTSUnavailable before any audio is
        played (the caller can still fall back cleanly); errors after that end
        the iterator early. Used by the live avatar so speech starts within a
        second or two instead of after the whole line is synthesised."""
        self.load()
        h = self._handle
        body = {"text": text, "model_id": h["model"]}
        if lang and h["model"].startswith(("eleven_flash_v2_5", "eleven_turbo_v2_5")):
            body["language_code"] = lang
        req = urllib.request.Request(
            _STREAM_API.format(voice=h["voice"], sr=int(sample_rate)),
            data=json.dumps(body).encode("utf-8"),
            headers={"xi-api-key": h["key"], "Content-Type": "application/json",
                     "Accept": "audio/pcm"},
        )
        try:
            resp = urllib.request.urlopen(req, timeout=30)
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode("utf-8", "replace")
            raise TTSUnavailable(f"ElevenLabs HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise TTSUnavailable(f"ElevenLabs unreachable: {exc}") from exc

        def _iter():
            try:
                while True:
                    try:
                        part = resp.read1(8192)
                    except (urllib.error.URLError, OSError):
                        return
                    if not part:
                        return
                    yield part
            finally:
                resp.close()

        return _iter()


register_adapter("elevenlabs_tts", lambda logical_name, spec, env: ElevenLabsTTSAdapter(logical_name, spec, env))
