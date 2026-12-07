"""Avatar speech hand-off between kiosk screens (server/tavus_avatar.py).

Regression for: moving to the next screen while the avatar was talking let the
PREVIOUS line keep streaming after the browser's interrupt (dialogue carried on
into the new page), then got chopped when the new line's audio arrived. A newer
/say must silence the face at once, stop the older line before its next chunk,
and only then send its own audio. No network: Tavus calls are recorded and the
ElevenLabs stream is a generator.
"""

from __future__ import annotations

import json
import threading
import time

import pytest

import server.tavus_avatar as ta


def _pcm(seconds: float) -> bytes:
    return b"\x01\x00" * int(ta._ECHO_SR * seconds)


@pytest.fixture
def rig(monkeypatch):
    """Records Tavus calls; queue ElevenLabs streams for successive /say calls."""
    log: list[tuple] = []
    streams: list = []
    hooks: dict = {}

    def fake_app_message(cid, event_type, properties=None):
        p = properties or {}
        entry = (event_type, p.get("inference_id"), p.get("done"))
        hook = hooks.get(len([e for e in log if e[0] == "conversation.echo"]))
        if event_type == "conversation.echo" and hook:
            hook()                          # simulate a slow chunk upload
        log.append(entry)

    monkeypatch.setattr(ta, "_app_message", fake_app_message)
    monkeypatch.setattr(ta, "_open_audio", lambda text, lang: streams.pop(0))
    monkeypatch.setattr(ta, "_VOICE", "elevenlabs")
    ta._convs.clear()
    return log, streams, hooks


def _say(cid, text="x"):
    return ta.say(ta.SayBody(session_id=cid, text=text))


def test_single_line_streams_in_chunks_and_closes(rig):
    log, streams, _ = rig
    streams.append(iter([_pcm(1.0), _pcm(2.5)]))          # 3.5 s of audio
    res = _say("conv-a")
    assert res["superseded"] is False and res["audio_s"] == pytest.approx(3.7, abs=0.05)
    assert [e[2] for e in log] == [False, False, True]    # only the last chunk closes it
    assert len({e[1] for e in log}) == 1                   # one utterance
    assert not any(e[0] == "conversation.interrupt" for e in log)


@pytest.mark.parametrize("seconds", [0.1, 1.25, 1.39, 1.41, 2.65, 2.79, 2.81, 7.5, 9.33])
def test_no_echo_message_exceeds_the_tavus_cap(monkeypatch, seconds):
    # Regression: the 200 ms closing tail was glued onto the last chunk, so a
    # remainder > 1.2 s pushed it past Tavus's 64 KB cap -> HTTP 413 and the end
    # of the line was silently lost (heard as lines "ending abruptly").
    import base64
    sizes: list[tuple[int, bool]] = []

    def fake(cid, event_type, properties=None):
        p = properties or {}
        if event_type == "conversation.echo":
            raw = len(base64.b64decode(p["audio"]))
            sizes.append((raw, p["done"]))
            body = len(json.dumps({"message_type": "conversation", "event_type": event_type,
                                   "properties": p}))
            assert body < 64 * 1024, (seconds, body)

    monkeypatch.setattr(ta, "_app_message", fake)
    ta._convs.clear()
    c, g = ta._claim("conv-cap")
    pcm = _pcm(seconds)
    res = ta._stream_echo("conv-cap", c, g, iter([pcm[i:i + 5000] for i in range(0, len(pcm), 5000)]))
    assert res["superseded"] is False
    assert all(raw <= ta._CHUNK_BYTES for raw, _ in sizes)
    assert [d for _, d in sizes].count(True) == 1 and sizes[-1][1] is True
    assert sum(raw for raw, _ in sizes) == len(pcm) // 2 * 2 + len(ta._TAIL)   # nothing dropped


def test_next_line_on_idle_face_does_not_interrupt(rig):
    log, streams, _ = rig
    streams.extend([iter([_pcm(0.5)]), iter([_pcm(0.5)])])
    _say("conv-i")
    ta._convs["conv-i"].until = 0.0                         # first line finished playing
    _say("conv-i")
    assert not any(e[0] == "conversation.interrupt" for e in log)


def test_screen_change_silences_face_at_once_and_old_line_never_resumes(rig):
    log, streams, _ = rig
    started, release = threading.Event(), threading.Event()

    def slow_old_line():
        yield _pcm(2.8)               # two chunks go out
        started.set()
        release.wait(5)               # ...patient taps to the next screen here
        yield _pcm(5.0)               # the rest must never be sent

    streams.extend([slow_old_line(), iter([_pcm(1.0)])])
    out: dict = {}
    ta_old = threading.Thread(target=lambda: out.setdefault("old", _say("conv-b", "old")))
    ta_old.start()
    assert started.wait(5)

    new = threading.Thread(target=lambda: out.setdefault("new", _say("conv-b", "new")))
    new.start()
    deadline = time.monotonic() + 5
    while not any(e[0] == "conversation.interrupt" for e in log) and time.monotonic() < deadline:
        time.sleep(0.01)
    # The face is silenced BEFORE the old line's stream yields again.
    assert any(e[0] == "conversation.interrupt" for e in log)
    release.set()
    ta_old.join(5)
    new.join(5)

    assert out["old"]["superseded"] is True and out["new"]["superseded"] is False
    old_id = log[0][1]
    old = [e for e in log if e[1] == old_id]
    assert len(old) == 2 and not any(e[2] for e in old)    # stopped, never finished
    i = [e[0] for e in log].index("conversation.interrupt")
    assert all(e[1] != old_id for e in log[i + 1:])        # nothing stale after the cut
    assert log[-1][0] == "conversation.echo" and log[-1][2] is True


def test_cut_waits_for_an_in_flight_old_chunk_and_interrupts_once(rig):
    # An interrupt sent while an old chunk is still uploading could be overtaken
    # by that chunk (old audio resumes). So the cut is sent once, right after the
    # upload lands — never twice (each Tavus call costs ~1 s of silence).
    log, streams, hooks = rig
    in_upload, finish_upload = threading.Event(), threading.Event()

    def slow_second_upload():
        in_upload.set()
        finish_upload.wait(5)

    hooks[1] = slow_second_upload      # the old line's 2nd chunk upload is in flight...
    streams.extend([iter([_pcm(2.8), _pcm(2.8)]), iter([_pcm(0.5)])])
    t_old = threading.Thread(target=lambda: _say("conv-r", "old"))
    t_old.start()
    assert in_upload.wait(5)
    ta._convs["conv-r"].until = time.monotonic() + 10      # face is mid-sentence

    t_new = threading.Thread(target=lambda: _say("conv-r", "new"))
    t_new.start()
    time.sleep(0.1)                    # ...when the new screen's line cuts in
    assert not any(e[0] == "conversation.interrupt" for e in log)   # not yet: chunk in flight
    finish_upload.set()                # the upload lands
    t_old.join(5)
    t_new.join(5)
    events = [e[0] for e in log]
    assert events.count("conversation.interrupt") == 1
    i = events.index("conversation.interrupt")
    old_id = log[0][1]
    assert [e[1] for e in log[:i]] == [old_id, old_id]     # both old chunks landed first
    assert all(e[1] != old_id for e in log[i + 1:])        # nothing stale after the cut


def test_superseded_line_that_has_not_started_sends_nothing(rig):
    log, _, _ = rig
    c, g1 = ta._claim("conv-c")
    ta._claim("conv-c")               # a newer line arrived while this one was synthesising
    res = ta._stream_echo("conv-c", c, g1, iter([_pcm(2.0)]))
    assert res["superseded"] is True and res["audio_s"] == 0
    assert log == []


def test_end_stops_streaming_and_forgets_the_conversation(rig, monkeypatch):
    log, _, _ = rig
    monkeypatch.setattr(ta, "_call", lambda *a, **k: {})
    c, g = ta._claim("conv-d")
    ta.end(ta.EndBody(session_id="conv-d"))
    assert "conv-d" not in ta._convs
    assert ta._stream_echo("conv-d", c, g, iter([_pcm(1.0)]))["superseded"] is True
    assert log == []


def test_stream_iterator_is_closed_when_superseded(rig):
    closed = []

    def gen():
        try:
            yield _pcm(0.5)
            ta._claim("conv-e")        # the next screen's line arrives mid-stream
            yield _pcm(0.5)
            yield _pcm(0.5)
        finally:
            closed.append(True)

    c, g = ta._claim("conv-e")
    assert ta._stream_echo("conv-e", c, g, gen())["superseded"] is True
    assert closed == [True]            # the ElevenLabs download is released, not drained
