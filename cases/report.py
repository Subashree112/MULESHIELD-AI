"""Phase 8: investigation reports in JSON and PDF.

Reports are built only from the case record stored in SQLite. Detection is not
run again, so an exported report matches what the case held when it was made.
Detected patterns are listed as rule output. The report does not draw conclusions
about any account.
"""
import io
import json
from xml.sax.saxutils import escape

import config
from cases.service import get_case, now_iso
from engine.investigation_service import STANDARD_CAVEAT

REPORT_VERSION = 1
DISCLAIMER = (
    "SIMULATION. All accounts, banks and transactions in this report are synthetic. "
    "Patterns are listed as output of transparent rules. This report does not conclude "
    "that any account is criminal. A person must review the evidence before drawing any conclusion."
)


def _transactions(links):
    rows = [l["data"] for l in links if l["link_type"] == "transaction"]
    return sorted(rows, key=lambda t: (t["timestamp"], t["transaction_id"]))


def report_dict(case_id, db_path=None):
    detail = get_case(case_id, db_path)
    case = detail["case"]
    snap = detail["snapshot"]
    links = detail["links"]
    findings = [l["data"] for l in links if l["link_type"] == "finding"]
    txns = _transactions(links)
    return {
        "report_type": "MULESHIELD AI investigation report",
        "report_version": REPORT_VERSION,
        "generated_at": now_iso(),
        "simulation_notice": config.SIMULATION_NOTICE,
        "disclaimer": DISCLAIMER,
        "case": case,
        "summary": {
            "title": case["title"],
            "description": case["description"],
            "opened_from": f"{case['source_type']} {case['source_id']}",
            "status": case["status"],
            "severity": case["severity"],
            "risk": snap["risk"],
            "dataset_generated_at": snap.get("dataset_generated_at"),
        },
        "detected_patterns": {
            "note": "Output of the transparent rules. Each entry is a rule match, not a conclusion.",
            "findings": [{
                "finding_id": f["finding_id"],
                "pattern_type": f["pattern_type"],
                "pattern_title": f["pattern_title"],
                "summary": f["summary"],
                "reason_codes": f["reason_codes"],
                "confidence": f["confidence"],
                "uncertainty": f["uncertainty"],
                "evidence": f["evidence"],
            } for f in findings],
        },
        "linked_accounts": snap["accounts"],
        "networks": [l["data"] for l in links if l["link_type"] == "network"],
        "transaction_flow": [{
            "transaction_id": t["transaction_id"], "timestamp": t["timestamp"],
            "source": t["sender_account_id"], "destination": t["receiver_account_id"],
            "amount": t["amount"], "status": t["status"],
        } for t in txns],
        "timeline": [{
            "timestamp": t["timestamp"], "transaction_id": t["transaction_id"],
            "source": t["sender_account_id"], "destination": t["receiver_account_id"],
            "amount": t["amount"],
        } for t in txns],
        "evidence": [{
            "link_type": l["link_type"], "ref_id": l["ref_id"], "source": l["source"],
            "explanation": l["explanation"], "captured_at": l["captured_at"], "data": l["data"],
        } for l in links],
        "investigator_notes": [{"created_at": e["created_at"], "note": e["message"]}
                               for e in detail["notes"]],
        "activity_log": [{"created_at": e["created_at"], "type": e["event_type"], "message": e["message"]}
                         for e in detail["events"]],
        "limitations": {
            "rule_caveats": snap.get("caveats", []),
            "truncated_transaction_links": snap.get("truncated_transaction_links", 0),
            "standard": STANDARD_CAVEAT,
            "synthetic_data": "All data is synthetic. The results show behaviour in simulated data only.",
        },
        "conclusions": {
            "system": "The system does not draw conclusions about any account or person.",
            "investigator": "No conclusion has been recorded by the system. See investigator_notes.",
        },
    }


def report_json_bytes(case_id, db_path=None):
    return (json.dumps(report_dict(case_id, db_path), indent=2, ensure_ascii=False, default=str) + "\n").encode("utf-8")


def _p(text):
    """Escape user or data text for reportlab Paragraph markup."""
    return escape("" if text is None else str(text))


def report_pdf_bytes(case_id, db_path=None):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    rep = report_dict(case_id, db_path)
    case = rep["case"]
    styles = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=styles["BodyText"], fontSize=9.5, leading=12.5)
    small = ParagraphStyle("small", parent=body, fontSize=8, leading=10, textColor=colors.HexColor("#555555"))
    h1 = ParagraphStyle("h1", parent=styles["Heading1"], fontSize=17, spaceAfter=6)
    h2 = ParagraphStyle("h2", parent=styles["Heading2"], fontSize=12.5, spaceBefore=10, spaceAfter=4)
    cell = ParagraphStyle("cell", parent=body, fontSize=8, leading=10)

    def table(header, rows, widths):
        data = [[Paragraph("<b>" + _p(h) + "</b>", cell) for h in header]]
        data += [[Paragraph(_p(v), cell) for v in row] for row in rows]
        t = Table(data, colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#DCE7DC")),
            ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#888888")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        return t

    def money(v):
        return f"INR {float(v):,.2f}" if v is not None else "-"

    story = [
        Paragraph("MULESHIELD AI investigation report", h1),
        Paragraph(_p(rep["simulation_notice"]), body),
        Spacer(1, 4),
        Paragraph(_p(rep["disclaimer"]), small),
        Spacer(1, 8),
        Paragraph("Case summary", h2),
        table(["Field", "Value"], [
            ("Case ID", case["case_id"]), ("Title", case["title"]),
            ("Status", case["status"].replace("_", " ")), ("Severity", case["severity"]),
            ("Opened from", f"{case['source_type']} {case['source_id']}"),
            ("Created", case["created_at"]), ("Last updated", case["updated_at"]),
            ("Closed", case["closed_at"] or "-"),
            ("Dataset generated", rep["summary"]["dataset_generated_at"] or "-"),
            ("Report generated", rep["generated_at"]),
        ], [45 * mm, 120 * mm]),
    ]
    if case["description"]:
        story += [Spacer(1, 4), Paragraph("Description: " + _p(case["description"]), body)]

    risk = rep["summary"]["risk"] or {}
    story.append(Paragraph("Risk", h2))
    score = "not applicable (network)" if risk.get("score") is None else f"{float(risk['score']):.1f} / 100"
    story.append(Paragraph(f"Score: {_p(score)}. Level: {_p(risk.get('level', 'none'))}.", body))
    for line in risk.get("explanation") or []:
        story.append(Paragraph("&bull; " + _p(line), body))

    story.append(Paragraph("Detected patterns (rule output, not conclusions)", h2))
    story.append(Paragraph(_p(rep["detected_patterns"]["note"]), small))
    if rep["detected_patterns"]["findings"]:
        story.append(table(["Finding", "Pattern", "Summary", "Reason codes"], [
            (f["finding_id"], f["pattern_title"], f["summary"], ", ".join(f["reason_codes"]) or "-")
            for f in rep["detected_patterns"]["findings"]], [22 * mm, 30 * mm, 80 * mm, 33 * mm]))
    else:
        story.append(Paragraph("No rule findings are linked to this case.", body))

    story.append(Paragraph("Linked accounts", h2))
    if rep["linked_accounts"]:
        story.append(table(["Account", "Bank", "Type", "Level", "Score"], [
            (a["account_id"], a["bank_name"], a["account_type"], a["level"],
             "-" if a["score"] is None else f"{float(a['score']):.1f}") for a in rep["linked_accounts"]],
            [28 * mm, 60 * mm, 26 * mm, 22 * mm, 22 * mm]))
    else:
        story.append(Paragraph("No accounts are linked.", body))

    story.append(Paragraph("Transaction flow (oldest first)", h2))
    if rep["transaction_flow"]:
        story.append(table(["Time", "From", "To", "Amount", "Status"], [
            (t["timestamp"], t["source"], t["destination"], money(t["amount"]), t["status"])
            for t in rep["transaction_flow"]], [40 * mm, 28 * mm, 28 * mm, 42 * mm, 25 * mm]))
    else:
        story.append(Paragraph("No transactions are linked to this case.", body))
    if rep["limitations"]["truncated_transaction_links"]:
        story.append(Paragraph(f"{rep['limitations']['truncated_transaction_links']} further transactions "
                               "were not copied into this case.", small))

    story.append(Paragraph("Evidence register", h2))
    if rep["evidence"]:
        story.append(table(["Type", "Reference", "Source", "Explanation", "Captured"], [
            (e["link_type"], e["ref_id"], e["source"], e["explanation"], e["captured_at"])
            for e in rep["evidence"]], [20 * mm, 26 * mm, 36 * mm, 60 * mm, 26 * mm]))

    story.append(Paragraph("Investigator notes", h2))
    if rep["investigator_notes"]:
        for n in rep["investigator_notes"]:
            story.append(Paragraph(f"{_p(n['created_at'])}: {_p(n['note'])}", body))
    else:
        story.append(Paragraph("No notes have been added.", body))

    story.append(Paragraph("Activity log", h2))
    story.append(table(["Time", "Event", "Detail"], [
        (a["created_at"], a["type"], a["message"]) for a in rep["activity_log"]],
        [40 * mm, 26 * mm, 99 * mm]))

    story.append(Paragraph("Limitations", h2))
    for line in rep["limitations"]["rule_caveats"] + [rep["limitations"]["standard"],
                                                       rep["limitations"]["synthetic_data"]]:
        story.append(Paragraph("&bull; " + _p(line), body))
    story.append(Spacer(1, 6))
    story.append(Paragraph("Conclusions: " + _p(rep["conclusions"]["system"]) + " " +
                           _p(rep["conclusions"]["investigator"]), body))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#555555"))
        canvas.drawString(15 * mm, 9 * mm, "SIMULATION: synthetic data only. " + case["case_id"])
        canvas.drawRightString(A4[0] - 15 * mm, 9 * mm, f"Page {doc.page}")
        canvas.restoreState()

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=18 * mm,
                            title=f"MULESHIELD AI report {case['case_id']}",
                            author="MULESHIELD AI (synthetic data)")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
