"""Patient-copy PDF to WhatsApp (server/whatsapp_share.py, server/report_pdf.py)."""

from __future__ import annotations

import time

import pymupdf
import pytest
from fastapi.testclient import TestClient

import server.main as m
import server.whatsapp_share as ws
from core.context import FinalReport
from server.report_pdf import build_patient_pdf

CONTENT = {
    "patient_language": "hi",
    "patient": {"id_type": "abha", "profile": {
        "name": "Kavita Kumari", "firstName": "Kavita", "ABHANumber": "91-5008-0022-0008",
        "yearOfBirth": "2004", "localizedDetails": {"name": "कविता कुमारी"}}},
    "facility": "Sanjeevani Hospital", "doctor": "Dr. Neelam Prasad",
    "report_dates": ["21/09/2026"],
    "lab_findings": [{"analyte": "Hemoglobin", "value": "10.4", "unit": "g/dL", "ref_range": "11.0-14.0"}],
    "interpretations": [{"analyte": "Hemoglobin", "value": "10.4", "unit": "g/dL", "status": "low"}],
    "maternal_risk": {"tier": "high", "tier_label": "High risk", "worker_action": "Immediate referral",
                      "patient_message": "कुछ जांच नतीजों पर डॉक्टर की और जांच ज़रूरी है।",
                      "parameters": [{"name": "Hemoglobin", "value": "10.4 g/dL", "status": "low"}]},
    "intake": [{"question": "क्या आपको सिरदर्द है?", "answer": "नहीं"}],
}


def test_normalise_and_mask_phone():
    assert ws.normalise_phone("98765 43210") == "919876543210"
    assert ws.normalise_phone("+91-98765-43210") == "919876543210"
    assert ws.normalise_phone("09876543210") == "919876543210"
    for bad in ("12345", "5876543210", "", "98765432101"):
        assert ws.normalise_phone(bad) is None
    assert ws.mask_phone("919876543210") == "******3210"


def test_signed_link_verifies_and_expires(monkeypatch):
    monkeypatch.setenv("SS_SHARE_SECRET", "test-secret")
    exp = int(time.time()) + 60
    sig = ws.sign("abc123", exp)
    assert ws.verify("abc123", exp, sig)
    assert not ws.verify("abc124", exp, sig)                 # other session
    assert not ws.verify("abc123", exp, "0" * 32)            # forged
    assert not ws.verify("abc123", exp, sig, now=exp + 1)    # expired
    assert not ws.verify("../etc", exp, ws.sign("../etc", exp))


def test_payload_is_a_document_template(monkeypatch):
    monkeypatch.delenv("SS_SWIFTZAP_TEMPLATE", raising=False)
    p = ws.build_payload("919876543210", "https://x/r.pdf", "कविता", "07/12/2026")
    assert p["type"] == "template" and p["to"] == "919876543210" and p["campaignName"]
    assert p["template"]["name"] == "swasthya_sakhi_report_hi"
    assert p["template"]["language"] == {"code": "hi"}
    header, body = p["template"]["components"]
    assert header["parameters"][0]["document"]["link"] == "https://x/r.pdf"
    assert [x["text"] for x in body["parameters"]] == ["कविता", "07/12/2026"]


def test_first_name_never_empty():
    assert ws._first_name(CONTENT, "hi") == "कविता"
    assert ws._first_name(CONTENT, "en") == "Kavita"
    assert ws._first_name({}, "mwr") == "बहन"


def test_patient_pdf_has_no_risk_category():
    pdf = build_patient_pdf(CONTENT, "hi", "2026-12-07T06:00:00+00:00", "deadbeefcafe1234")
    text = "".join(pg.get_text() for pg in pymupdf.open(stream=pdf, filetype="pdf"))
    assert "Hemoglobin" in text and "10.4" in text
    for leak in ("High risk", "Immediate referral", "tier"):
        assert leak not in text


def _session(client, with_report=True) -> str:
    sid = client.post("/api/session", json={"lang": "hi"}).json()["session_id"]
    if with_report:
        m._sess(sid).ctx.report = FinalReport(content=CONTENT, sha256="deadbeefcafe1234")
    return sid


def test_share_paths(monkeypatch):
    sent = []
    monkeypatch.setenv("SS_SHARE_SECRET", "test-secret")
    monkeypatch.setenv("SS_PUBLIC_BASE_URL", "https://demo.example")
    monkeypatch.setenv("SS_SWIFTZAP_MODE", "template")
    monkeypatch.setattr(ws, "send_template", lambda payload, path="/api/meta/messages": sent.append(payload) or
                        {"status": True, "messages": [{"id": "wamid.1"}]})
    with TestClient(m.app) as client:
        monkeypatch.delenv("SS_SWIFTZAP_API_KEY", raising=False)
        sid = _session(client)
        assert client.post(f"/api/session/{sid}/share", json={"phone": "9876543210"}).status_code == 503
        monkeypatch.setenv("SS_SWIFTZAP_API_KEY", "k")
        assert client.post(f"/api/session/{sid}/share", json={"phone": "123"}).status_code == 400
        nore = _session(client, with_report=False)
        assert client.post(f"/api/session/{nore}/share", json={"phone": "9876543210"}).status_code == 409

        r = client.post(f"/api/session/{sid}/share", json={"phone": "98765 43210"})
        assert r.status_code == 200 and r.json()["to"] == "******3210"
        link = sent[0]["template"]["components"][0]["parameters"][0]["document"]["link"]
        assert link.startswith("https://demo.example/api/report/")
        pdf = client.get(link.replace("https://demo.example", ""))
        assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
        assert "no-store" in pdf.headers["cache-control"]
        assert client.get(link.replace("https://demo.example", "")[:-10] + "0000000000.pdf").status_code == 404
        # audit keeps only the masked number
        details = [a.detail for a in m._sess(sid).ctx.audit if a.action == "share.whatsapp"]
        assert details and "9876543210" not in details[0] and "******3210" in details[0]

        for _ in range(2):
            assert client.post(f"/api/session/{sid}/share", json={"phone": "9876543210"}).status_code == 200
        assert client.post(f"/api/session/{sid}/share", json={"phone": "9876543210"}).status_code == 429


def test_provider_error_is_502(monkeypatch):
    class _Resp:
        def __init__(self, b): self.b = b
        def read(self): return self.b
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setenv("SS_SWIFTZAP_API_KEY", "k")
    monkeypatch.setattr(ws.urllib.request, "urlopen",
                        lambda *a, **k: _Resp(b'{"error":{"message":"template not approved"}}'))
    with pytest.raises(ws.HTTPException) as e:
        ws.send_template({"x": 1})
    assert e.value.status_code == 502 and "template not approved" in e.value.detail


def test_auto_mode_falls_back_to_session_document(monkeypatch):
    calls = []

    def fake(payload, path="/api/meta/messages"):
        calls.append((payload["type"], path))
        if payload["type"] == "template":
            raise ws.HTTPException(502, "whatsapp send failed: template does not exist")
        return {"status": True, "messages": [{"id": "wamid.2"}]}

    monkeypatch.setenv("SS_SHARE_SECRET", "test-secret")
    monkeypatch.setenv("SS_PUBLIC_BASE_URL", "https://demo.example")
    monkeypatch.setenv("SS_SWIFTZAP_API_KEY", "k")
    monkeypatch.setenv("SS_SWIFTZAP_MODE", "auto")
    monkeypatch.delenv("SS_SWIFTZAP_PHONE_NUMBER_ID", raising=False)
    monkeypatch.setattr(ws, "send_template", fake)
    with TestClient(m.app) as client:
        sid = _session(client)
        r = client.post(f"/api/session/{sid}/share", json={"phone": "9876543210"})
        assert r.status_code == 200 and r.json()["via"] == "session"
    assert calls == [("template", "/api/meta/messages"), ("document", "/api/meta/messages")]
    p = ws.build_session_payload("919876543210", "https://x/r.pdf", "कविता", "07/12/2026", "hi")
    assert p["document"]["link"] == "https://x/r.pdf" and "कविता" in p["document"]["caption"]


# --- link-button template (default) ------------------------------------------
def test_link_payload_has_body_and_dynamic_url_button(monkeypatch):
    monkeypatch.delenv("SS_SWIFTZAP_LINK_TEMPLATE", raising=False)
    p = ws.build_link_payload("919876543210", "sid1.1797000000.abc", "कविता", "07/12/2026")
    assert p["type"] == "template" and p["campaignName"]
    assert p["template"]["name"] == "swasthya_sakhi_report_link_hi"
    body, button = p["template"]["components"]
    assert [x["text"] for x in body["parameters"]] == ["कविता", "07/12/2026"]
    assert button == {"type": "button", "sub_type": "url", "index": "0",
                      "parameters": [{"type": "text", "text": "sid1.1797000000.abc"}]}


def test_report_link_lasts_seven_days_by_default():
    assert ws.LINK_TTL_S == 7 * 24 * 3600          # the template text promises 7 days


def test_default_send_uses_link_and_r_route_serves_pdf(monkeypatch):
    sent = []
    monkeypatch.setenv("SS_SHARE_SECRET", "test-secret")
    monkeypatch.setenv("SS_PUBLIC_BASE_URL", "https://demo.example")
    monkeypatch.setenv("SS_SWIFTZAP_API_KEY", "k")
    monkeypatch.delenv("SS_SWIFTZAP_MODE", raising=False)
    monkeypatch.setattr(ws, "send_template", lambda payload, path="/api/meta/messages": sent.append(payload) or
                        {"status": True, "messages": [{"id": "wamid.3"}]})
    with TestClient(m.app) as client:
        sid = _session(client)
        r = client.post(f"/api/session/{sid}/share", json={"phone": "9876543210"})
        assert r.status_code == 200 and r.json()["via"] == "link"
        token = sent[0]["template"]["components"][1]["parameters"][0]["text"]
        assert token.startswith(sid + ".") and "/" not in token

        pdf = client.get(f"/r/{token}")
        assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
        assert "no-store" in pdf.headers["cache-control"]
        assert pdf.headers["referrer-policy"] == "no-referrer"

        s, exp, sig = token.split(".")
        assert client.get(f"/r/{s}.{exp}.{'0' * 32}").status_code == 404        # forged
        assert client.get(f"/r/{s}.{int(exp) + 1}.{sig}").status_code == 404     # tampered expiry
        assert client.get("/r/not-a-token").status_code == 404                  # malformed
        monkeypatch.setattr(ws.time, "time", lambda: int(exp) + 1)
        assert client.get(f"/r/{token}").status_code == 404                     # expired


def test_link_mode_failure_is_reported_not_downgraded(monkeypatch):
    # A session-document fallback only reaches women who messaged us in the last
    # 24 h, so in link mode a provider error must reach the kiosk (it then offers
    # "skip") instead of a send that silently never arrives.
    calls = []

    def fake(payload, path="/api/meta/messages"):
        calls.append(payload["type"])
        raise ws.HTTPException(502, "whatsapp send failed: template paused")

    monkeypatch.setenv("SS_SHARE_SECRET", "test-secret")
    monkeypatch.setenv("SS_PUBLIC_BASE_URL", "https://demo.example")
    monkeypatch.setenv("SS_SWIFTZAP_API_KEY", "k")
    monkeypatch.setenv("SS_SWIFTZAP_MODE", "link")
    monkeypatch.setattr(ws, "send_template", fake)
    with TestClient(m.app) as client:
        sid = _session(client)
        r = client.post(f"/api/session/{sid}/share", json={"phone": "9876543210"})
        assert r.status_code == 502 and "template paused" in r.json().get("detail", r.text)
    assert calls == ["template"]
