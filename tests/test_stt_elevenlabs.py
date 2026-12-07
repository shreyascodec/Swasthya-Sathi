"""Server-side transcription of spoken answers (cloud_api / ElevenLabs Scribe).

Regression: on the GPU-free box there was no server STT, so a spoken answer the
browser could not transcribe was stored with NO words — the doctor got a blank
answer and a spoken "yes" to a danger sign was missed. Now the recording is
transcribed by ElevenLabs Scribe v2; if that fails or hears nothing, nothing is
stored and the kiosk asks the patient to speak again. No network here.
"""

from __future__ import annotations

import io
import json
import types
import urllib.error

import pytest

import models.stt_elevenlabs as el
from core.context import IntakeQuestion
from models.stt_base import STTUnavailable, Transcript


@pytest.fixture
def adapter(monkeypatch):
    monkeypatch.setenv("SS_ELEVENLABS_API_KEY", "test-key")
    monkeypatch.delenv("SS_ELEVENLABS_STT_MODEL", raising=False)
    return el.ElevenLabsSTTAdapter("stt", {"model": "scribe_v2", "device": "cpu"},
                                   types.SimpleNamespace(device="cpu"))


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_marwadi_recording_is_sent_as_hindi_with_scribe_v2(adapter, monkeypatch, tmp_path):
    seen = {}

    def fake_urlopen(req, timeout=None):
        seen["url"], seen["headers"], seen["body"] = req.full_url, dict(req.headers), req.data
        return _Resp(json.dumps({"text": "  हाँ दो दिना सुं  घणो माथो दुखै ",
                                 "language_code": "hin", "language_probability": 1.0}).encode())

    monkeypatch.setattr(el.urllib.request, "urlopen", fake_urlopen)
    clip = tmp_path / "03_answer.webm"
    clip.write_bytes(b"\x1a\x45\xdf\xa3opus")
    t = adapter.transcribe(str(clip), lang="mwr")

    assert t.text == "हाँ दो दिना सुं घणो माथो दुखै"          # whitespace normalised
    assert seen["url"] == el._API and seen["headers"]["Xi-api-key"] == "test-key"
    body = seen["body"]
    assert b'name="model_id"\r\n\r\nscribe_v2' in body
    assert b'name="language_code"\r\n\r\nhin' in body           # mwr -> hin (mwr is rejected)
    assert b"Content-Type: audio/webm" in body and b"\x1a\x45\xdf\xa3opus" in body


def test_http_error_becomes_stt_unavailable(adapter, monkeypatch, tmp_path):
    def boom(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 401, "no", {}, io.BytesIO(b'{"detail":"bad key"}'))

    monkeypatch.setattr(el.urllib.request, "urlopen", boom)
    clip = tmp_path / "a.webm"
    clip.write_bytes(b"x")
    with pytest.raises(STTUnavailable, match="401"):
        adapter.transcribe(str(clip), lang="hi")


def test_empty_recording_is_not_uploaded(adapter, monkeypatch, tmp_path):
    monkeypatch.setattr(el.urllib.request, "urlopen",
                        lambda *a, **k: pytest.fail("empty clip must not be uploaded"))
    clip = tmp_path / "a.webm"
    clip.write_bytes(b"")
    assert adapter.transcribe(str(clip), lang="mwr").text == ""


def test_missing_key_is_unavailable(monkeypatch):
    monkeypatch.delenv("SS_ELEVENLABS_API_KEY", raising=False)
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    a = el.ElevenLabsSTTAdapter("stt", {"device": "cpu"}, types.SimpleNamespace(device="cpu"))
    with pytest.raises(STTUnavailable):
        a.load()


def test_cloud_api_profile_uses_scribe_v2():
    from core.pipeline import Pipeline
    spec = Pipeline(env_name="cloud_api").config.models["stt"]["primary"]
    assert spec["impl"] == "elevenlabs_stt" and spec["model"] == "scribe_v2"


# --- stage: never store a wordless answer -----------------------------------
class _FakeSTT:
    def __init__(self, result=None, exc=None):
        self.result, self.exc = result, exc

    def transcribe(self, path, lang="hi"):
        if self.exc:
            raise self.exc
        return Transcript(text=self.result, lang=lang)


def _stage_ctx(monkeypatch, fake):
    from core.context import SessionContext, SummaryDoc
    from core.pipeline import Pipeline
    stage = Pipeline(env_name="cloud_api").stage_by_name("intake_qa")
    monkeypatch.setattr(stage, "_get_stt", lambda: fake)
    ctx = SessionContext(session_id="stt", lang="mwr")
    ctx.summary = SummaryDoc(version=1, content={})
    ctx.questions = [IntakeQuestion(id="stt:danger_headache_vision", pattern_id="danger_headache_vision",
                                    slot=None, rendered_text="q", lang="mwr")]
    return stage, ctx


@pytest.mark.parametrize("fake", [_FakeSTT(result="   "), _FakeSTT(exc=STTUnavailable("down"))],
                         ids=["heard-nothing", "stt-down"])
def test_wordless_answer_is_not_attached(monkeypatch, tmp_path, fake):
    stage, ctx = _stage_ctx(monkeypatch, fake)
    out = stage.capture_answer(ctx, "stt:danger_headache_vision", str(tmp_path / "a.webm"))
    assert out.transcript == ""
    assert ctx.answers == [] and ctx.summary.content.get("intake_answers", []) == []


def test_failed_retake_keeps_the_earlier_answer(monkeypatch, tmp_path):
    stage, ctx = _stage_ctx(monkeypatch, _FakeSTT(result="हाँ, घणो माथो दुखै"))
    stage.capture_answer(ctx, "stt:danger_headache_vision", str(tmp_path / "a.webm"))
    monkeypatch.setattr(stage, "_get_stt", lambda: _FakeSTT(exc=STTUnavailable("down")))
    stage.capture_answer(ctx, "stt:danger_headache_vision", str(tmp_path / "b.webm"))
    assert [a.transcript for a in ctx.answers] == ["हाँ, घणो माथो दुखै"]


# --- end to end through the /answer endpoint --------------------------------
def test_spoken_answer_without_browser_transcript_is_transcribed_on_server(monkeypatch):
    from fastapi.testclient import TestClient

    import server.main as m
    stage = m.PIPELINE.stage_by_name("intake_qa")
    monkeypatch.setattr(stage, "_get_stt", lambda: _FakeSTT(result="हाँ, घणो माथो दुखै"))
    with TestClient(m.app) as client:
        sid = client.post("/api/session", json={"lang": "mwr"}).json()["session_id"]
        qid = f"{sid}:danger_headache_vision"
        m._sess(sid).ctx.questions = [IntakeQuestion(id=qid, pattern_id="danger_headache_vision",
                                                     slot=None, rendered_text="q", lang="mwr")]
        r = client.post(f"/api/session/{sid}/answer", data={"question_id": qid},
                        files={"file": ("answer.webm", b"\x1a\x45\xdf\xa3opus", "audio/webm")})
        assert r.status_code == 200
        answers = r.json()["ctx"]["answers"]
        assert [(a["question_id"], a["transcript"]) for a in answers] == [(qid, "हाँ, घणो माथो दुखै")]
