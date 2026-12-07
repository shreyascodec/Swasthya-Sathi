"""SS_ENV=cloud_api: GPU-free web demo profile (Bedrock LLM, ElevenLabs TTS)."""

import pytest

import models  # noqa: F401  (registers adapters)
from core.env import AppConfig
from core.model_manager import ModelManager
from models.llm_base import LLMUnavailable
from models.tts_base import TTSUnavailable


def test_cloud_api_is_cpu_only_with_hosted_llm_and_tts() -> None:
    cfg = AppConfig.load("cloud_api")
    assert cfg.env.device == "cpu"
    assert cfg.models["llm"]["primary"]["impl"] == "bedrock_llm"
    assert cfg.models["tts"]["primary"]["impl"] == "elevenlabs_tts"
    assert cfg.models["tts_en"]["primary"]["impl"] == "elevenlabs_tts"
    # No local model may be placed on a GPU.
    for name in ("ocr", "image_tag", "llm", "tts", "tts_en"):
        assert cfg.models[name]["primary"]["device"] == "cpu", name
    assert cfg.stages["interpret"]["mode"] == "maternal"


def test_missing_keys_fail_soft(monkeypatch) -> None:
    for k in ("AWS_BEARER_TOKEN_BEDROCK", "ANTHROPIC_AWS_API_KEY",
              "SS_ELEVENLABS_API_KEY", "ELEVENLABS_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    mm = ModelManager(AppConfig.load("cloud_api"))
    with pytest.raises(LLMUnavailable):
        mm.get("llm")
    with pytest.raises(TTSUnavailable):
        mm.get("tts")


def test_patient_message_follows_session_language() -> None:
    from stages.maternal_risk import _TIER_META, assess_maternal_risk, patient_message

    for tier in _TIER_META:
        hi = patient_message(tier, "hi")
        assert any("ऀ" <= ch <= "ॿ" for ch in hi), tier   # Devanagari
        assert patient_message(tier, "en") == _TIER_META[tier]["patient_message"]
    r_hi = assess_maternal_risk([], [], lang="hi")
    r_en = assess_maternal_risk([], [])
    assert r_hi["patient_message"] == patient_message(r_hi["tier"], "hi")
    assert r_hi["patient_message_en"] == r_en["patient_message"]
    assert r_hi["worker_action"] == r_en["worker_action"]          # ANM copy stays English


def test_patient_message_marwadi_is_not_english() -> None:
    # Regression: lang[:2] turned "mwr" into "mw" and served the English copy.
    from stages.maternal_risk import _TIER_META, patient_message

    for tier in _TIER_META:
        mwr = patient_message(tier, "mwr")
        assert any("ऀ" <= ch <= "ॿ" for ch in mwr), tier
        assert mwr != patient_message(tier, "hi"), tier
    assert patient_message("low", "xx") == _TIER_META["low"]["patient_message"]
