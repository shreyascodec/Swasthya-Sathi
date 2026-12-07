"""ABDM sandbox bridge callback accepts gateway pings with 202."""

from __future__ import annotations

from fastapi.testclient import TestClient

import server.main as m


def test_abdm_callback_accepts_post_and_nested_path():
    with TestClient(m.app) as client:
        root = client.post("/api/abdm/callback", json={"ping": True})
        nested = client.get("/api/abdm/v3/hip/patient/share")
    assert root.status_code == 202 and root.json()["ok"] is True
    assert nested.status_code == 202
    assert nested.json()["path"] == "/api/abdm/v3/hip/patient/share"
