"""Typed intake answers reach the server (server/main.py /answer).

Regression: the kiosk's type-your-answer box showed the answer on screen but
never sent it, so the doctor report had no patient responses and a typed "yes"
to a danger sign was lost. The box now reuses the voice-answer call with an
empty audio file + the typed transcript; the server must attach the text,
must not store a fake zero-byte recording, and must reject a blank answer.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

import server.main as m
from core.context import IntakeQuestion


def _session_with_question(client) -> tuple[str, str]:
    sid = client.post("/api/session", json={"lang": "mwr"}).json()["session_id"]
    s = m._sess(sid)
    qid = f"{sid}:danger_headache_vision"
    s.ctx.questions = [IntakeQuestion(id=qid, pattern_id="danger_headache_vision",
                                      slot=None, rendered_text="q", lang="mwr")]
    return sid, qid


def test_typed_answer_is_attached_without_a_fake_recording():
    with TestClient(m.app) as client:
        sid, qid = _session_with_question(client)
        r = client.post(f"/api/session/{sid}/answer",
                        data={"question_id": qid, "transcript": "हाँ, घणो माथो दुखै"},
                        files={"file": ("answer.webm", b"", "text/plain")})
        assert r.status_code == 200
        answers = m._sess(sid).ctx.answers
        assert [(a.question_id, a.transcript) for a in answers] == [(qid, "हाँ, घणो माथो दुखै")]
        assert not list((m.DATA_DIR / sid / "audio").glob("*"))   # nothing written


def test_blank_answer_is_rejected():
    with TestClient(m.app) as client:
        sid, qid = _session_with_question(client)
        r = client.post(f"/api/session/{sid}/answer",
                        data={"question_id": qid, "transcript": "   "},
                        files={"file": ("answer.webm", b"", "text/plain")})
        assert r.status_code == 400
        assert m._sess(sid).ctx.answers == []


def test_voice_answer_with_transcript_still_keeps_the_audio():
    with TestClient(m.app) as client:
        sid, qid = _session_with_question(client)
        r = client.post(f"/api/session/{sid}/answer",
                        data={"question_id": qid, "transcript": "नीं"},
                        files={"file": ("answer.webm", b"\x1a\x45\xdf\xa3audio", "audio/webm")})
        assert r.status_code == 200
        saved = list((m.DATA_DIR / sid / "audio").glob("*"))
        assert len(saved) == 1 and saved[0].read_bytes().startswith(b"\x1a\x45")
