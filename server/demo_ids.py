"""Demo ABHA / Aadhaar identity lookup for the kiosk (no live ABDM call).

Four fictional women — the same ones as the sample ANC reports — each with an
ABHA number and an Aadhaar number. Profiles use the ABDM HIE-CM v3 "Get ABHA
profile" response shape (GET /abha/api/v3/profile/account), so swapping this
for the real ABDM sandbox later means replacing ``_find`` only.

Only these 8 IDs verify; anything else is rejected at the ID screen.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

_DATA = Path(__file__).resolve().parent.parent / "data" / "demo" / "abha_profiles.json"
_RECORDS: list[dict] = json.loads(_DATA.read_text(encoding="utf-8"))["records"]

router = APIRouter()


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s or "")


def _find(id_type: str, number: str) -> dict | None:
    n = _digits(number)
    for r in _RECORDS:
        if id_type == "abha" and _digits(r["profile"]["ABHANumber"]) == n:
            return r
        if id_type == "aadhaar" and r["aadhaar"] == n:
            return r
    return None


def _masked_aadhaar(a: str) -> str:
    return "XXXX XXXX " + a[-4:]


def _public(rec: dict, id_type: str) -> dict:
    """What the kiosk may show: the ABHA profile (mobile already masked) plus
    which ID was used. The full Aadhaar number is never sent back."""
    return {"id_type": id_type, "aadhaar_masked": _masked_aadhaar(rec["aadhaar"]),
            "demo": True, "profile": rec["profile"]}


class LookupBody(BaseModel):
    id_type: str
    number: str


@router.get("/api/id/demo")
def demo_ids() -> list[dict]:
    """The 8 demo IDs, for the presenter chips on the ID screen."""
    out = []
    for r in _RECORDS:
        p = r["profile"]
        out.append({"id_type": "abha", "number": _digits(p["ABHANumber"]),
                    "display": p["ABHANumber"], "name": p["name"]})
        out.append({"id_type": "aadhaar", "number": r["aadhaar"],
                    "display": f'{r["aadhaar"][:4]} {r["aadhaar"][4:8]} {r["aadhaar"][8:]}',
                    "name": p["name"]})
    return out


@router.post("/api/id/lookup")
def lookup(body: LookupBody) -> dict:
    rec = _find(body.id_type, body.number)
    if rec is None:
        raise HTTPException(404, "ID not found")
    return _public(rec, body.id_type)


@router.post("/api/session/{sid}/patient")
def attach_patient(sid: str, body: LookupBody) -> dict:
    """Attach the verified identity to a session. Re-looks the ID up on the
    server rather than trusting a profile sent by the browser."""
    from server.main import _persist_session, _sess  # late import: avoid a cycle

    rec = _find(body.id_type, body.number)
    if rec is None:
        raise HTTPException(404, "ID not found")
    s = _sess(sid)
    s.ctx.patient = _public(rec, body.id_type)
    s.ctx.log("patient.attached", detail=f"{body.id_type} {rec['profile']['ABHANumber']}")
    _persist_session(s)
    return {"ok": True, "name": rec["profile"]["name"]}
