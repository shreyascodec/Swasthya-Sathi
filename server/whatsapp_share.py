"""Send the patient copy of the sealed report to the woman's WhatsApp.

Flow: the kiosk's contact screen POSTs her 10-digit number to
``/api/session/{sid}/share``. The server renders the patient-copy PDF
(server/report_pdf.py — no risk tier / ANM action), stores it outside the
session folder (the session reaper must not delete it before Meta fetches it),
and sends an approved WhatsApp *template* through SwiftZap with a "रिपोर्ट
देखें" URL button that opens that PDF at /r/<token> (HMAC-signed, 7 days).

Why a link button, not the PDF as an attachment: SwiftZap's send API rejects a
per-message document header on templates ("This template needs a document
attached. Upload the file in the campaign's 'Attachment' step") whatever the
field spelling — it only takes one file uploaded to a dashboard campaign, which
can't be each woman's own report. Verified 2026-12-08 (8 variants, both paths).

Business-initiated WhatsApp messages must use a Meta-approved template; the
template name/language come from env. The phone is only ever logged masked.

Env:
  SS_SWIFTZAP_API_KEY        required to send (503 without it)
  SS_SWIFTZAP_BASE           default https://signetaiserver.swiftzap.in
  SS_SWIFTZAP_LINK_TEMPLATE  default swasthya_sakhi_report_link_hi (URL-button template)
  SS_SWIFTZAP_TEMPLATE       default swasthya_sakhi_report_hi (document-header template)
  SS_SWIFTZAP_TEMPLATE_LANG  default hi
  SS_SWIFTZAP_CAMPAIGN       default "Swasthya Sakhi Reports" (SwiftZap requires one)
  SS_PUBLIC_BASE_URL         e.g. https://3-110-41-160.nip.io (uvicorn sits behind Caddy)
  SS_SHARE_SECRET            HMAC key for PDF links (else one is generated and kept on disk)
  SS_SWIFTZAP_MODE           link | template | session | auto (default link;
                             auto = link, then session)
  SS_SHARE_LINK_DAYS         how long a report link opens (default 7; the template says 7)

"session" sends the PDF as an ordinary document message with a caption. Meta
only delivers that inside the 24-hour customer-service window (the woman has
messaged the business number in the last 24 h) — used until the report
template is approved.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel

log = logging.getLogger("swasthya.share")

router = APIRouter()

LINK_TTL_S = int(float(os.environ.get("SS_SHARE_LINK_DAYS", "7")) * 24 * 3600)
MAX_SENDS_PER_SESSION = 3
_IST = timezone(timedelta(hours=5, minutes=30))
_SID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")


# --- helpers -------------------------------------------------------------------
def normalise_phone(raw: str) -> str | None:
    """Indian mobile -> '91XXXXXXXXXX', or None. Accepts +91 / 91 / 0 prefixes."""
    d = re.sub(r"\D", "", raw or "")
    if len(d) == 12 and d.startswith("91"):
        d = d[2:]
    elif len(d) == 11 and d.startswith("0"):
        d = d[1:]
    if len(d) != 10 or d[0] not in "6789":
        return None
    return "91" + d


def mask_phone(p: str) -> str:
    return "******" + (p or "")[-4:]


def _data_dir() -> Path:
    from server.main import DATA_DIR  # late import: avoid a cycle
    return Path(DATA_DIR)


def _share_dir() -> Path:
    d = _data_dir() / "_shared"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _secret() -> bytes:
    env = os.environ.get("SS_SHARE_SECRET", "")
    if env:
        return env.encode()
    f = _share_dir() / ".secret"
    if not f.exists():
        f.write_text(secrets.token_hex(32), encoding="utf-8")
        try:
            f.chmod(0o600)
        except OSError:
            pass
    return f.read_text(encoding="utf-8").strip().encode()


def sign(sid: str, exp: int) -> str:
    return hmac.new(_secret(), f"{sid}.{exp}".encode(), hashlib.sha256).hexdigest()[:32]


def verify(sid: str, exp: int, sig: str, now: float | None = None) -> bool:
    if not _SID_RE.match(sid or "") or exp < int(now if now is not None else time.time()):
        return False
    return hmac.compare_digest(sign(sid, exp), sig or "")


def _public_base(request: Request) -> str:
    env = os.environ.get("SS_PUBLIC_BASE_URL", "").rstrip("/")
    if env:
        return env
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    return f"{proto}://{host}".rstrip("/")


def _first_name(content: dict, lang: str) -> str:
    """Template param 1. WhatsApp rejects empty params, so an anonymous visit
    gets a polite generic address instead."""
    prof = ((content.get("patient") or {}).get("profile") or {})
    if lang in ("hi", "mwr"):
        local = ((prof.get("localizedDetails") or {}).get("name") or "").strip()
        if local:
            return local.split()[0]
    first = (prof.get("firstName") or "").strip()
    if first:
        return first
    return "बहन" if lang in ("hi", "mwr") else "Madam"


def _visit_date(generated_at) -> str:
    if isinstance(generated_at, datetime):
        dt = generated_at
    else:
        try:
            dt = datetime.fromisoformat(str(generated_at).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            dt = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_IST).strftime("%d/%m/%Y")


def build_payload(phone: str, pdf_url: str, name: str, date: str) -> dict:
    return {
        "messaging_product": "whatsapp",
        "to": phone,
        "type": "template",
        "template": {
            "name": os.environ.get("SS_SWIFTZAP_TEMPLATE", "swasthya_sakhi_report_hi"),
            "language": {"code": os.environ.get("SS_SWIFTZAP_TEMPLATE_LANG", "hi")},
            "components": [
                {"type": "header", "parameters": [{"type": "document", "document": {
                    "link": pdf_url, "filename": "swasthya-sakhi-report.pdf"}}]},
                {"type": "body", "parameters": [{"type": "text", "text": name},
                                                {"type": "text", "text": date}]},
            ],
        },
        "campaignName": os.environ.get("SS_SWIFTZAP_CAMPAIGN", "Swasthya Sakhi Reports"),
    }


def make_token(sid: str, exp: int) -> str:
    """Single path segment for the template's button URL ({base}/r/{{1}})."""
    return f"{sid}.{exp}.{sign(sid, exp)}"


def parse_token(token: str) -> tuple[str, int, str] | None:
    parts = (token or "").split(".")
    if len(parts) != 3 or not parts[1].isdigit():
        return None
    return parts[0], int(parts[1]), parts[2]


def build_link_payload(phone: str, token: str, name: str, date: str) -> dict:
    """Template with body {{1}} name, {{2}} date and a dynamic URL button whose
    suffix is the signed token."""
    return {
        "messaging_product": "whatsapp",
        "to": phone,
        "type": "template",
        "template": {
            "name": os.environ.get("SS_SWIFTZAP_LINK_TEMPLATE", "swasthya_sakhi_report_link_hi"),
            "language": {"code": os.environ.get("SS_SWIFTZAP_TEMPLATE_LANG", "hi")},
            "components": [
                {"type": "body", "parameters": [{"type": "text", "text": name},
                                                {"type": "text", "text": date}]},
                {"type": "button", "sub_type": "url", "index": "0",
                 "parameters": [{"type": "text", "text": token}]},
            ],
        },
        "campaignName": os.environ.get("SS_SWIFTZAP_CAMPAIGN", "Swasthya Sakhi Reports"),
    }


_CAPTION = {
    "mwr": "नमस्ते {name} जी, स्वास्थ्य सखी पर {date} नै होई थांरी जांच री रिपोर्ट आ PDF में है। अगली जांच पर आ आपणी ANM या डॉक्टर नै जरूर दिखाओ। ई स्क्रीनिंग है, निदान कोनी।",
    "hi": "नमस्ते {name} जी, स्वास्थ्य सखी पर {date} को हुई आपकी जांच की रिपोर्ट इस PDF में है। अगली जांच पर इसे अपनी ANM या डॉक्टर को ज़रूर दिखाएं। यह स्क्रीनिंग है, निदान नहीं।",
    "en": "Hello {name}, your Swasthya Sakhi check-up report from {date} is attached as a PDF. Please show it to your ANM or doctor at your next visit. This is a screening, not a diagnosis.",
}


def build_session_payload(phone: str, pdf_url: str, name: str, date: str, lang: str) -> dict:
    cap = _CAPTION.get(lang, _CAPTION["hi"]).format(name=name, date=date)
    return {"messaging_product": "whatsapp", "to": phone, "type": "document",
            "document": {"link": pdf_url, "filename": "swasthya-sakhi-report.pdf", "caption": cap}}


def send_template(payload: dict, path: str = "/api/meta/messages") -> dict:
    key = os.environ.get("SS_SWIFTZAP_API_KEY", "")
    base = os.environ.get("SS_SWIFTZAP_BASE", "https://signetaiserver.swiftzap.in").rstrip("/")
    req = urllib.request.Request(
        base + path, method="POST",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"X-API-Key": key, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            body = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read() or b"{}")
        except ValueError:
            body = {}
        msg = (body.get("error") or {}).get("message") if isinstance(body.get("error"), dict) else body.get("error")
        raise HTTPException(502, f"whatsapp send failed: {msg or e.code}") from e
    except (urllib.error.URLError, OSError) as e:
        raise HTTPException(502, f"whatsapp provider unreachable: {e}") from e
    if body.get("error") or not (body.get("status") or body.get("messages")):
        err = body.get("error")
        msg = err.get("message") if isinstance(err, dict) else err
        raise HTTPException(502, f"whatsapp send failed: {msg or 'unknown error'}")
    return body


def _cleanup(now: float) -> None:
    for f in _share_dir().glob("*.pdf"):
        try:
            if int(f.stem.split("_")[-1]) < now:
                f.unlink()
        except (ValueError, OSError):
            continue


# --- routes --------------------------------------------------------------------
class ShareBody(BaseModel):
    phone: str


@router.post("/api/session/{sid}/share")
def share(sid: str, body: ShareBody, request: Request) -> dict:
    from server.main import _persist_session, _sess  # late import: avoid a cycle
    from server.report_pdf import build_patient_pdf

    phone = normalise_phone(body.phone)
    if phone is None:
        raise HTTPException(400, "enter a 10-digit Indian mobile number")
    s = _sess(sid)
    rep = s.ctx.report
    if rep is None or not rep.content:
        raise HTTPException(409, "report is not ready yet")
    if not os.environ.get("SS_SWIFTZAP_API_KEY"):
        raise HTTPException(503, "WhatsApp sending is not configured")
    sent = sum(1 for a in s.ctx.audit if a.action == "share.whatsapp")
    if sent >= MAX_SENDS_PER_SESSION:
        raise HTTPException(429, "already sent the maximum number of times for this visit")

    now = time.time()
    _cleanup(now)
    lang = (s.ctx.lang or rep.content.get("patient_language") or "hi").lower()
    exp = int(now) + LINK_TTL_S
    pdf = build_patient_pdf(rep.content, lang, rep.generated_at.isoformat(), rep.sha256)
    (_share_dir() / f"{sid}_{exp}.pdf").write_bytes(pdf)
    url = f"{_public_base(request)}/api/report/{sid}/{exp}/{sign(sid, exp)}.pdf"

    name, date = _first_name(rep.content, lang), _visit_date(rep.generated_at)
    mode = os.environ.get("SS_SWIFTZAP_MODE", "link").lower()
    first = {"link": "link", "auto": "link", "template": "template"}.get(mode)
    res, used = None, mode
    if first:
        payload = (build_link_payload(phone, make_token(sid, exp), name, date) if first == "link"
                   else build_payload(phone, url, name, date))
        try:
            res, used = send_template(payload), first
        except HTTPException as e:
            if mode != "auto":
                raise
            log.warning("%s template send failed (%s); falling back to a session document "
                        "message (delivers only inside the 24 h window)", first, e.detail)
    if res is None:
        pnid = os.environ.get("SS_SWIFTZAP_PHONE_NUMBER_ID", "")
        path = f"/api/meta/{pnid}/messages" if pnid else "/api/meta/messages"
        res, used = send_template(build_session_payload(phone, url, name, date, lang), path), "session"
    msg_id = ((res.get("messages") or [{}])[0] or {}).get("id", "")
    s.ctx.log("share.whatsapp", detail=f"to {mask_phone(phone)} via={used} msg={msg_id}")
    _persist_session(s)
    log.info("report %s sent on WhatsApp to %s (msg %s)", sid, mask_phone(phone), msg_id)
    return {"ok": True, "to": mask_phone(phone), "message_id": msg_id, "via": used}


def _serve_pdf(sid: str, exp: int, sig: str) -> Response:
    if not verify(sid, exp, sig):
        raise HTTPException(404, "not found")
    f = _share_dir() / f"{sid}_{exp}.pdf"
    if not f.exists():
        raise HTTPException(404, "not found")
    return Response(f.read_bytes(), media_type="application/pdf", headers={
        "Content-Disposition": 'inline; filename="swasthya-sakhi-report.pdf"',
        "Cache-Control": "private, no-store",
        "X-Robots-Tag": "noindex",
        "Referrer-Policy": "no-referrer",
    })


@router.get("/api/report/{sid}/{exp}/{sig}.pdf")
def report_pdf(sid: str, exp: int, sig: str) -> Response:
    return _serve_pdf(sid, exp, sig)


@router.get("/r/{token}")
def report_link(token: str) -> Response:
    """The template's "रिपोर्ट देखें" button: {base}/r/<sid>.<exp>.<sig>."""
    parsed = parse_token(token)
    if parsed is None:
        raise HTTPException(404, "not found")
    return _serve_pdf(*parsed)
