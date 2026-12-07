"""Run the GPU-free web demo: loads .env.webapp, then starts uvicorn.

    python scripts/run_webapp.py            # reads ./.env.webapp
    python scripts/run_webapp.py --check    # verify Bedrock + ElevenLabs keys, no server
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path) -> None:
    if not path.exists():
        sys.exit(f"{path.name} not found — copy .env.webapp.example to .env.webapp and fill it in.")
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip().strip('"').strip("'")
        if v:  # empty values don't clobber the real environment
            os.environ.setdefault(k.strip(), v)


def check() -> int:
    sys.path.insert(0, str(ROOT))
    import models  # noqa: F401  (registers adapters)
    from core.env import AppConfig
    from core.model_manager import ModelManager

    cfg = AppConfig.load()
    mm = ModelManager(cfg)
    ok = True
    try:
        out = mm.get("llm").generate("Reply with JSON only.", 'Return {"ok": true}', max_tokens=64)
        print("LLM (Bedrock):", out[:120])
    except Exception as exc:  # noqa: BLE001
        ok = False
        print("LLM (Bedrock) FAILED:", exc)
    try:
        a = mm.get("tts").synthesize("नमस्ते, मैं स्वास्थ्य सखी हूँ।", lang="hi")
        print(f"TTS (ElevenLabs): {a.duration_ms} ms of audio")
    except Exception as exc:  # noqa: BLE001
        ok = False
        print("TTS (ElevenLabs) FAILED:", exc)
    if os.environ.get("SS_TAVUS_API_KEY"):
        print("Avatar: direct Tavus | PAL set:", bool(os.environ.get("SS_TAVUS_PAL_ID")),
              "| voice:", os.environ.get("SS_TAVUS_VOICE", "elevenlabs"))
    else:
        print("Avatar: Brenin proxy | key set:", bool(os.environ.get("SS_BRENIN_API_KEY")),
              "| avatar id set:", bool(os.environ.get("SS_BRENIN_AVATAR_ID")))
    return 0 if ok else 1


def main() -> None:
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    load_env(ROOT / ".env.webapp")
    os.environ.setdefault("SS_ENV", "cloud_api")
    os.environ.setdefault("SS_DIST", str(ROOT / "webapp" / "dist"))
    if "--check" in sys.argv:
        sys.exit(check())
    import uvicorn

    uvicorn.run("server.main:app", host=os.environ.get("SS_HOST", "127.0.0.1"),
                port=int(os.environ.get("SS_PORT", "8000")), workers=1)


if __name__ == "__main__":
    main()
