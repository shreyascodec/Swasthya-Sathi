"""Patient copy of the sealed visit report, as a PDF (sent on WhatsApp).

Built from ``ctx.report.content`` — the same sealed, hashed record the doctor
gets — in the session language (Marwadi / Hindi / English labels).

It is the WOMAN's copy, so it follows the kiosk's promise ("आपको जोखिम श्रेणी
नहीं दिखाई जाएगी"): no risk tier, no ANM/doctor action, no PMSMA rule list.
It carries her details, the patient-facing message, her measured values against
the lab's printed ranges (out-of-range ones marked), her own answers, and a
"screening, not diagnosis — show this to your ANM/doctor" note.

Rendering: PyMuPDF's HTML Story (HarfBuzz shaping) with MuPDF's built-in Noto
Devanagari font, so Marwadi/Hindi conjuncts and matras render correctly
without any system font. A danda written straight after Latin text falls back
to the Latin font (a tofu box), so labels keep a space before "।".
"""

from __future__ import annotations

import html
import io
from datetime import datetime, timedelta, timezone

import pymupdf

from stages.s6_intake_qa import patient_age

_IST = timezone(timedelta(hours=5, minutes=30))

_L = {
    "mwr": {
        "title": "स्वास्थ्य सखी", "sub": "थांरी जांच रिपोर्ट — मरीज़ री कॉपी",
        "name": "नाम", "age": "उमर", "years": "बरस", "abha": "ABHA संख्या",
        "visit": "कियोस्क जांच", "lab": "लैब / अस्पताल", "doctor": "डॉक्टर", "rdate": "रिपोर्ट री तारीख",
        "message": "थांरै खातर", "values": "मापिया मान", "test": "जांच", "result": "नतीजो",
        "range": "सामान्य सीमा", "out": "सीमा सूं बारै", "answers": "थांरा जवाब",
        "note": "ई एक जोखम स्क्रीनिंग है, निदान कोनी। आ रिपोर्ट अगली जांच पर आपणी ANM या डॉक्टर नै जरूर दिखाओ।",
        "urgent": "तेज़ माथो दुखणो, धुंधळो दीखणो, खून या दाग, टाबर री हलचल कम होवणी या घणी सूजन होवै तो तुरत 108 पर कॉल करो।",
        "ref": "रिपोर्ट कोड",
    },
    "hi": {
        "title": "स्वास्थ्य सखी", "sub": "आपकी जांच रिपोर्ट — मरीज़ की कॉपी",
        "name": "नाम", "age": "उम्र", "years": "वर्ष", "abha": "ABHA संख्या",
        "visit": "कियोस्क जांच", "lab": "लैब / अस्पताल", "doctor": "डॉक्टर", "rdate": "रिपोर्ट की तारीख",
        "message": "आपके लिए", "values": "मापे गए मान", "test": "जांच", "result": "नतीजा",
        "range": "सामान्य सीमा", "out": "सीमा से बाहर", "answers": "आपके जवाब",
        "note": "यह एक जोखिम स्क्रीनिंग है, निदान नहीं। अगली जांच पर यह रिपोर्ट अपनी ANM या डॉक्टर को ज़रूर दिखाएं।",
        "urgent": "तेज़ सिरदर्द, धुंधला दिखना, खून या दाग, बच्चे की हलचल कम होना या बहुत सूजन हो तो तुरंत 108 पर कॉल करें।",
        "ref": "रिपोर्ट कोड",
    },
    "en": {
        "title": "Swasthya Sakhi", "sub": "Your check-up report — patient copy",
        "name": "Name", "age": "Age", "years": "years", "abha": "ABHA number",
        "visit": "Kiosk visit", "lab": "Lab / hospital", "doctor": "Doctor", "rdate": "Report date",
        "message": "For you", "values": "Measured values", "test": "Test", "result": "Result",
        "range": "Normal range", "out": "outside range", "answers": "Your answers",
        "note": "This is a risk screening, not a diagnosis. Please show this report to your ANM or doctor at your next visit.",
        "urgent": "If you have a severe headache, blurred vision, bleeding or spotting, reduced baby movement or heavy swelling, call 108 at once.",
        "ref": "Report code",
    },
}

_CSS = """
* { font-family: serif; }
body { font-size: 11px; color: #1d2b2a; }
h1 { font-size: 20px; color: #0f5c55; margin: 0; }
.sub { font-size: 12px; color: #4a6360; margin: 2px 0 10px 0; }
table { width: 100%; border-collapse: collapse; }
td, th { padding: 4px 6px; border-bottom: 1px solid #d7e8e4; text-align: left; vertical-align: top; }
th { color: #0f5c55; font-size: 11px; border-bottom: 1.5px solid #0f5c55; }
.kv { margin: 2px 0; }
.kv b { color: #4a6360; font-weight: normal; }
.msg { background: #eaf7ef; border: 1px solid #b9dfcf; padding: 8px 10px; margin: 10px 0; font-size: 12px; }
h2 { font-size: 13px; color: #0f5c55; margin: 14px 0 4px 0; }
td.out { color: #b3261e; font-weight: bold; }
.flag { color: #b3261e; font-size: 10px; font-weight: normal; }
.q { color: #4a6360; margin: 6px 0 1px 0; }
.a { font-weight: bold; margin: 0 0 4px 0; }
.note { margin-top: 14px; padding-top: 6px; border-top: 1px solid #d7e8e4; font-size: 10px; color: #4a6360; }
.urgent { color: #b3261e; font-size: 10px; margin-top: 4px; }
"""


def _labels(lang: str | None) -> dict:
    return _L.get((lang or "").lower(), _L["hi"])


def _e(v) -> str:
    return html.escape(str(v if v is not None else "")).strip()


def _visit_date(generated_at: str | None) -> str:
    try:
        dt = datetime.fromisoformat(str(generated_at).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        dt = datetime.now(timezone.utc)
    return dt.astimezone(_IST).strftime("%d/%m/%Y")


def _name(profile: dict, lang: str) -> str:
    if lang in ("hi", "mwr"):
        local = ((profile.get("localizedDetails") or {}).get("name") or "").strip()
        if local:
            return local
    return (profile.get("name") or "").strip()


def _values(content: dict) -> list[dict]:
    """Her values: maternal-risk parameters (they carry the BP / urine-protein
    status the numeric interpreter can't), else the interpretations; ranges as
    PRINTED on the lab report (what the kiosk showed), else the interpreter's."""
    printed = {str(f.get("analyte", "")).strip().lower(): f.get("ref_range")
               for f in content.get("lab_findings", [])}
    interp = {str(f.get("analyte", "")).strip().lower(): f
              for f in content.get("interpretations", [])}
    mr = content.get("maternal_risk") or {}
    rows = []
    if mr.get("parameters"):
        for p in mr["parameters"]:
            key = str(p.get("name", "")).strip().lower()
            rng = printed.get(key) or (interp.get(key) or {}).get("ref_range")
            rows.append({"name": p.get("name"), "value": p.get("value"), "range": rng,
                         "status": str(p.get("status") or "unknown").lower()})
    else:
        for f in content.get("interpretations", []):
            key = str(f.get("analyte", "")).strip().lower()
            value = f"{f.get('value', '')} {f.get('unit') or ''}".strip()
            rows.append({"name": f.get("analyte"), "value": value,
                         "range": printed.get(key) or f.get("ref_range"),
                         "status": str(f.get("status") or "unknown").lower()})
    return rows


def patient_report_html(content: dict, lang: str | None, generated_at: str | None,
                        report_sha256: str | None = None) -> str:
    lang = (lang or content.get("patient_language") or "hi").lower()
    L = _labels(lang)
    profile = ((content.get("patient") or {}).get("profile") or {})
    mr = content.get("maternal_risk") or {}
    out: list[str] = [f"<h1>{_e(L['title'])}</h1><p class='sub'>{_e(L['sub'])}</p>"]

    rows = []
    name = _name(profile, lang)
    if name:
        rows.append((L["name"], name))
    age = patient_age(profile)
    if age is not None:
        rows.append((L["age"], f"{age} {L['years']}"))
    if profile.get("ABHANumber"):
        rows.append((L["abha"], profile["ABHANumber"]))
    rows.append((L["visit"], _visit_date(generated_at)))
    if content.get("report_dates"):
        rows.append((L["rdate"], ", ".join(map(str, content["report_dates"]))))
    if content.get("facility"):
        rows.append((L["lab"], content["facility"]))
    if content.get("doctor"):
        rows.append((L["doctor"], content["doctor"]))
    # Plain "label: value" lines — Story ignores column widths, so a 2-column
    # table let long Devanagari labels run into their values.
    out.append("".join(f"<p class='kv'><b>{_e(k)}:</b> {_e(v)}</p>" for k, v in rows))

    if mr.get("patient_message"):
        out.append(f"<h2>{_e(L['message'])}</h2><div class='msg'>{_e(mr['patient_message'])}</div>")

    vals = _values(content)
    if vals:
        body = []
        for v in vals:
            off = v["status"] in ("low", "high", "critical")
            flag = f" <span class='flag'>({_e(L['out'])})</span>" if off else ""
            # No row backgrounds: they bled as shaded bars when the table
            # flowed onto a new page. Out-of-range = red text only.
            body.append(f"<tr><td>{_e(v['name'])}</td>"
                        f"<td class='{'out' if off else ''}'>{_e(v['value'])}{flag}</td>"
                        f"<td>{_e(v['range'] or '—')}</td></tr>")
        out.append(f"<h2>{_e(L['values'])}</h2><table><tr><th>{_e(L['test'])}</th>"
                   f"<th>{_e(L['result'])}</th><th>{_e(L['range'])}</th></tr>{''.join(body)}</table>")

    qa = [i for i in content.get("intake", []) if (i.get("answer") or "").strip()]
    if qa:
        out.append(f"<h2>{_e(L['answers'])}</h2>")
        for i in qa:
            out.append(f"<p class='q'>{_e(i.get('question'))}</p><p class='a'>{_e(i.get('answer'))}</p>")

    out.append(f"<div class='note'>{_e(L['note'])}<div class='urgent'>{_e(L['urgent'])}</div>")
    if report_sha256:
        out.append(f"<div>{_e(L['ref'])}: {_e(report_sha256[:12])}</div>")
    out.append("</div>")
    return "<body>" + "".join(out) + "</body>"


def build_patient_pdf(content: dict, lang: str | None, generated_at: str | None,
                      report_sha256: str | None = None) -> bytes:
    """A4 PDF, flowing onto as many pages as the content needs."""
    story = pymupdf.Story(html=patient_report_html(content, lang, generated_at, report_sha256),
                          user_css=_CSS)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    page = pymupdf.paper_rect("a4")
    where = page + (40, 40, -40, -40)
    more = True
    while more:
        dev = writer.begin_page(page)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()
    return buf.getvalue()
