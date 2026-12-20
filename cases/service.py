"""Phase 8: investigation cases.

A case is an investigator's record about one account or one network. Evidence is
never typed in: every link is copied from the detector, risk and investigation
output at the moment it is attached, and the copy is stored with its source,
capture time and dataset generation time. If the engine did not report an item,
it cannot be attached.

Status flow:
    open -> under_investigation -> escalated -> closed
    any open state -> closed; closed -> open (reopen)
"""
import json
import re
import secrets
import sqlite3
from datetime import datetime, timezone

import config
from analysis.graph_service import AccountNotFound
from database.db import get_connection, read_meta
from engine import detection_service, investigation_service, risk_service
from engine.investigation_service import NetworkNotFound, STANDARD_CAVEAT

STATUSES = ("open", "under_investigation", "escalated", "closed")
SEVERITIES = ("low", "medium", "high", "critical")
TRANSITIONS = {
    "open": {"under_investigation", "escalated", "closed"},
    "under_investigation": {"open", "escalated", "closed"},
    "escalated": {"open", "under_investigation", "closed"},
    "closed": {"open"},  # reopening is allowed; any other move from closed is not
}
LINK_TYPES = ("account", "finding", "transaction", "network")
MAX_TRANSACTION_LINKS = 200  # bounds the stored snapshot size
ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
SEVERITY_FROM_LEVEL = {"none": "low", "low": "low", "medium": "medium", "high": "high", "critical": "critical"}
_CREATE_ATTEMPTS = 5


class CaseNotFound(Exception):
    """No case with this ID."""


class CaseValidationError(ValueError):
    """The request is not valid. The message is safe to show the user."""


class InvalidTransition(Exception):
    """The requested status change is not allowed from the current status."""


class EvidenceNotFound(Exception):
    """The item is not in the current detector or risk output, so it cannot be attached."""


def now_iso():
    """UTC timestamp to the second, written with a Z suffix, e.g. 2026-12-19T15:57:31Z."""
    return datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _text(value, field, min_len, max_len, required=True):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise CaseValidationError(f"{field} must be text.")
    value = value.strip()
    if required and len(value) < min_len:
        raise CaseValidationError(f"{field} must be at least {min_len} characters.")
    if len(value) > max_len:
        raise CaseValidationError(f"{field} must be at most {max_len} characters.")
    return value


def _severity(value, default):
    value = (value or default or "").strip().lower()
    if value not in SEVERITIES:
        raise CaseValidationError("severity must be one of: " + ", ".join(SEVERITIES))
    return value


def _status(value):
    value = (value or "").strip().lower()
    if value not in STATUSES:
        raise CaseValidationError("status must be one of: " + ", ".join(STATUSES))
    return value


def _new_case_id(conn):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    for _ in range(_CREATE_ATTEMPTS):
        candidate = f"CASE-{stamp}-{secrets.token_hex(3).upper()}"
        if not conn.execute("SELECT 1 FROM cases WHERE case_id = ?", (candidate,)).fetchone():
            return candidate
    raise CaseValidationError("Could not allocate a unique case ID. Please try again.")


def _event(conn, case_id, event_type, message, when=None):
    conn.execute(
        "INSERT INTO case_events (case_id, event_type, message, created_at) VALUES (?, ?, ?, ?)",
        (case_id, event_type, message, when or now_iso()),
    )


# ----------------------------------------------------------------------
# Evidence: copies of engine output, taken from the full dataset
# ----------------------------------------------------------------------
def _bundle(db_path):
    """Detector, risk and network output for the full dataset, computed once."""
    detection = detection_service.get_detection({}, db_path)
    risk = risk_service.get_risk({}, db_path)
    return {
        "detection": detection,
        "risk": risk,
        "findings": {f["finding_id"]: f for f in detection["findings"]},
        "networks": {n["network_id"]: n for n in detection["networks"]},
        "levels": {p["account_id"]: p["level"] for p in risk["profiles"]},
        "flagged_txns": {t for f in detection["findings"] for t in f["transaction_ids"]},
        "generated_at": read_meta("dataset_generated_at", db_path),
    }


def _account_row(bundle, account_id, db_path):
    node = bundle["risk"]["graph"].nodes[account_id]
    profile = next((p for p in bundle["risk"]["profiles"] if p["account_id"] == account_id), None)
    return {
        "account_id": account_id,
        "bank_name": node["bank_name"],
        "account_type": node["account_type"],
        "level": bundle["levels"].get(account_id, "none"),
        "score": profile["score"] if profile else None,
    }


def _link(link_type, ref_id, source, explanation, data, account_id=None, transaction_id=None):
    return {
        "link_type": link_type,
        "ref_id": ref_id,
        "account_id": account_id,
        "transaction_id": transaction_id,
        "source": source,
        "explanation": explanation,
        "data": data,
    }


def _finding_link(bundle, finding_id):
    finding = bundle["findings"].get(finding_id)
    if finding is None:
        raise EvidenceNotFound(f"Finding {finding_id} is not in the current detection output.")
    held = bool(finding.get("held_back"))
    explanation = (finding["summary"] + (" The merchant guard held this finding back, so it is not in the score."
                                          if held else ""))
    return _link("finding", finding_id, "detection (rule " + finding["pattern_type"] + ")", explanation,
                 finding, account_id=finding.get("primary_account"))


def _transaction_link(bundle, txn_row, db_path):
    tid = txn_row["transaction_id"]
    reasons = sorted(f["finding_id"] for f in bundle["detection"]["findings"] if tid in f["transaction_ids"])
    explanation = ("Part of reported finding(s) " + ", ".join(reasons) + "."
                   if reasons else "Transaction copied from the dataset.")
    return _link("transaction", tid, "dataset transaction, linked to rule findings", explanation,
                 txn_row, account_id=None, transaction_id=tid)


def _network_link(bundle, network_id):
    net = bundle["networks"].get(network_id)
    if net is None:
        raise EvidenceNotFound(f"Network {network_id} is not in the current detection output.")
    return _link("network", network_id, "detection (network grouping)", net["summary"], {
        "network_id": net["network_id"], "summary": net["summary"],
        "involved_accounts": net["involved_accounts"], "flagged_accounts": net["flagged_accounts"],
        "finding_ids": net["finding_ids"], "transaction_ids": net["transaction_ids"],
        "total_volume": net["total_volume"], "confidence": net["confidence"],
    })


def _account_link(bundle, account_id, db_path):
    if account_id not in bundle["risk"]["graph"].nodes:
        raise EvidenceNotFound(f"Account {account_id} is not in the dataset.")
    row = _account_row(bundle, account_id, db_path)
    return _link("account", account_id, "risk scoring and dataset",
                 f"Risk level {row['level']}." if row["level"] != "none" else "Not scored by the risk rules.",
                 row, account_id=account_id)


def _transactions_for(bundle, transaction_ids, db_path):
    rows = investigation_service.transactions_by_ids(transaction_ids, db_path)
    return rows


def _capture_account(account_id, db_path):
    """All links for an account case: the account, its findings, networks and flagged transactions."""
    bundle = _bundle(db_path)
    account_id = account_id.upper()
    profile = risk_service.get_profile({}, account_id, db_path)  # raises AccountNotFound
    view = detection_service.account_view({}, account_id, db_path)
    links = [_account_link(bundle, account_id, db_path)]
    for fid in profile["finding_ids"] + profile["held_back_finding_ids"]:
        links.append(_finding_link(bundle, fid))
    for net in view["networks"]:
        links.append(_network_link(bundle, net["network_id"]))
    flagged = sorted(profile["flagged_transaction_ids"])
    truncated = max(0, len(flagged) - MAX_TRANSACTION_LINKS)
    for row in _transactions_for(bundle, flagged[:MAX_TRANSACTION_LINKS], db_path):
        links.append(_transaction_link(bundle, row, db_path))

    involved = {account_id}
    for net in view["networks"]:
        involved.update(bundle["networks"][net["network_id"]]["involved_accounts"])
    accounts = [_account_row(bundle, a, db_path) for a in sorted(involved) if a in bundle["risk"]["graph"].nodes]
    snapshot = {
        "source": {"type": "account", "id": account_id},
        "risk": {"score": profile["score"], "level": profile["level"], "explanation": profile["explanation"],
                 "components": profile["components"], "caveats": profile["caveats"]},
        "accounts": accounts,
        "truncated_transaction_links": truncated,
        "dataset_generated_at": bundle["generated_at"],
        "caveats": profile["caveats"] + [STANDARD_CAVEAT],
    }
    severity = SEVERITY_FROM_LEVEL.get(profile["level"], "low")
    title = f"Account {account_id} review"
    summary = f"Opened from account {account_id}."
    return {"source_type": "account", "source_id": account_id, "snapshot": snapshot,
            "links": links, "default_severity": severity, "default_title": title,
            "default_description": summary}


def _capture_network(network_id, db_path):
    bundle = _bundle(db_path)
    try:
        detail = investigation_service.network_detail({}, network_id, db_path)
    except NetworkNotFound:
        raise EvidenceNotFound(f"Network {network_id} is not in the current detection output.")
    links = [_network_link(bundle, network_id)]
    for f in detail["evidence"]:
        links.append(_finding_link(bundle, f["finding_id"]))
    for a in detail["accounts"]:
        links.append(_account_link(bundle, a["account_id"], db_path))
    flow = detail["money_flow"][:MAX_TRANSACTION_LINKS]
    truncated = max(0, len(detail["money_flow"]) - MAX_TRANSACTION_LINKS)
    for row in _transactions_for(bundle, [t["transaction_id"] for t in flow], db_path):
        links.append(_transaction_link(bundle, row, db_path))
    highest = max((a["level"] for a in detail["accounts"]),
                  key=lambda lv: investigation_service.RISK_ORDER.get(lv, 0), default="none")
    snapshot = {
        "source": {"type": "network", "id": network_id},
        "risk": {"score": None, "level": highest,
                 "explanation": ["Networks have no single score. The level shown is the highest account level in the network."],
                 "components": [], "caveats": detail["caveats"]},
        "accounts": [{"account_id": a["account_id"], "bank_name": a["bank_name"],
                      "account_type": a["account_type"], "level": a["level"], "score": a["score"]}
                     for a in detail["accounts"]],
        "truncated_transaction_links": truncated,
        "dataset_generated_at": bundle["generated_at"],
        "caveats": detail["caveats"],
    }
    severity = SEVERITY_FROM_LEVEL.get(highest, "low")
    return {"source_type": "network", "source_id": network_id, "snapshot": snapshot, "links": links,
            "default_severity": severity, "default_title": f"Network {network_id} review",
            "default_description": detail["summary"]}


# ----------------------------------------------------------------------
# Public operations
# ----------------------------------------------------------------------
def _row_to_case(row):
    case = dict(row)
    case["snapshot"] = json.loads(case["snapshot"])
    return case


def create_case(payload, db_path=None):
    """Create a case from an account or a network. Returns the full case detail."""
    if not isinstance(payload, dict):
        raise CaseValidationError("Request body must be a JSON object.")
    source_type = (payload.get("source_type") or "").strip().lower()
    source_id = (payload.get("source_id") or payload.get("account_id") or payload.get("network_id") or "").strip()
    if source_type not in ("account", "network"):
        raise CaseValidationError("source_type must be 'account' or 'network'.")
    if not ID_PATTERN.match(source_id):
        raise CaseValidationError("source_id is missing or not a valid ID.")

    try:
        if source_type == "account":
            captured = _capture_account(source_id, db_path)
        else:
            captured = _capture_network(source_id, db_path)
    except AccountNotFound as exc:
        raise CaseValidationError(str(exc)) from exc
    except EvidenceNotFound as exc:
        raise CaseValidationError(str(exc)) from exc
    except NetworkNotFound as exc:
        raise CaseValidationError(str(exc)) from exc

    title = _text(payload.get("title") or captured["default_title"], "title", 3, 120)
    description = _text(payload.get("description") or captured["default_description"], "description", 0, 2000,
                        required=False)
    severity = _severity(payload.get("severity"), captured["default_severity"])

    conn = get_connection(db_path)
    try:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
        case_id = None
        for _ in range(_CREATE_ATTEMPTS):
            candidate = _new_case_id(conn)
            try:
                stamp = now_iso()
                conn.execute(
                    """INSERT INTO cases (case_id, title, description, severity, status, source_type,
                       source_id, created_at, updated_at, closed_at, snapshot)
                       VALUES (?, ?, ?, ?, 'open', ?, ?, ?, ?, NULL, ?)""",
                    (candidate, title, description, severity, captured["source_type"],
                     captured["source_id"], stamp, stamp, json.dumps(captured["snapshot"])),
                )
                case_id = candidate
                break
            except sqlite3.IntegrityError:
                continue  # extremely unlikely collision; try another ID
        if case_id is None:
            conn.execute("ROLLBACK")
            raise CaseValidationError("Could not allocate a unique case ID. Please try again.")

        stamp = now_iso()
        for link in captured["links"]:
            conn.execute(
                """INSERT OR IGNORE INTO case_links (case_id, link_type, ref_id, account_id, transaction_id,
                   source, explanation, captured_at, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (case_id, link["link_type"], link["ref_id"], link["account_id"], link["transaction_id"],
                 link["source"], link["explanation"], stamp, json.dumps(link["data"])),
            )
        _event(conn, case_id, "created",
               f"Case opened from {captured['source_type']} {captured['source_id']} with "
               f"{len(captured['links'])} evidence item(s) copied from the detector and risk output.", stamp)
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()

    detail = get_case(case_id, db_path)
    warnings = []
    if captured["source_type"] == "account":
        open_cases = [c for c in list_cases({"status": "open,under_investigation,escalated"}, db_path)["cases"]
                      if c["source_type"] == "account" and c["source_id"] == captured["source_id"]
                      and c["case_id"] != case_id]
        if open_cases:
            warnings.append("Other open cases already exist for this account: " +
                            ", ".join(c["case_id"] for c in open_cases) + ".")
    detail["warnings"] = warnings
    return detail


def get_case(case_id, db_path=None):
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
        if row is None:
            raise CaseNotFound(f"Case {case_id} does not exist.")
        case = _row_to_case(row)
        links = [dict(r) for r in conn.execute(
            "SELECT * FROM case_links WHERE case_id = ? ORDER BY link_id", (case_id,))]
        events = [dict(r) for r in conn.execute(
            "SELECT * FROM case_events WHERE case_id = ? ORDER BY event_id", (case_id,))]
    finally:
        conn.close()
    for link in links:
        link["data"] = json.loads(link["data"])
    return {
        "case": {k: v for k, v in case.items() if k != "snapshot"},
        "snapshot": case["snapshot"],
        "links": links,
        "events": events,
        "notes": [e for e in events if e["event_type"] == "note"],
        "allowed_statuses": sorted(TRANSITIONS.get(case["status"], set())),
        "notice": config.SIMULATION_NOTICE,
    }


def list_cases(params, db_path=None):
    """Filter by status (comma list), severity, created date range and free text."""
    where, values = [], []
    status = (params.get("status") or "").strip()
    if status:
        wanted = [s.strip().lower() for s in status.split(",") if s.strip()]
        for s in wanted:
            if s not in STATUSES:
                raise CaseValidationError("status must be one of: " + ", ".join(STATUSES))
        where.append("status IN (" + ",".join("?" * len(wanted)) + ")")
        values += wanted
    severity = (params.get("severity") or "").strip().lower()
    if severity:
        _severity(severity, None)
        where.append("severity = ?")
        values.append(severity)
    for key, op in (("date_from", ">="), ("date_to", "<=")):
        raw = (params.get(key) or "").strip()
        if raw:
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", raw):
                raise CaseValidationError(f"{key} must be a date in YYYY-MM-DD form.")
            if op == ">=":
                where.append("created_at >= ?")
                values.append(raw)
            else:
                where.append("created_at < ?")
                values.append(raw + "T99")
    text = (params.get("q") or "").strip()
    if text:
        if len(text) > 80:
            raise CaseValidationError("Search text must be at most 80 characters.")
        where.append("(case_id LIKE ? OR title LIKE ? OR source_id LIKE ? OR description LIKE ?)")
        values += [f"%{text}%"] * 4
    try:
        limit = min(max(int(params.get("limit", 50)), 1), 200)
        offset = max(int(params.get("offset", 0)), 0)
    except (TypeError, ValueError):
        raise CaseValidationError("limit and offset must be whole numbers.")

    clause = (" WHERE " + " AND ".join(where)) if where else ""
    conn = get_connection(db_path)
    try:
        count = conn.execute("SELECT COUNT(*) FROM cases" + clause, values).fetchone()[0]
        rows = conn.execute(
            "SELECT case_id, title, severity, status, source_type, source_id, created_at, updated_at, closed_at "
            "FROM cases" + clause + " ORDER BY created_at DESC, case_id DESC LIMIT ? OFFSET ?",
            values + [limit, offset]).fetchall()
    finally:
        conn.close()
    return {"count": count, "limit": limit, "offset": offset, "cases": [dict(r) for r in rows]}


def update_case(case_id, payload, db_path=None):
    """Change title, description or severity. Status changes use update_status."""
    if not isinstance(payload, dict):
        raise CaseValidationError("Request body must be a JSON object.")
    current = get_case(case_id, db_path)["case"]
    changes = {}
    if "title" in payload:
        changes["title"] = _text(payload["title"], "title", 3, 120)
    if "description" in payload:
        changes["description"] = _text(payload["description"], "description", 0, 2000, required=False)
    if "severity" in payload:
        changes["severity"] = _severity(payload["severity"], None)
    if not changes:
        raise CaseValidationError("Nothing to update. Send title, description or severity.")
    changed = [k for k in changes if changes[k] != current[k]]
    if not changed:
        return get_case(case_id, db_path)
    conn = get_connection(db_path)
    try:
        stamp = now_iso()
        sets = ", ".join(f"{k} = ?" for k in changed)
        conn.execute(f"UPDATE cases SET {sets}, updated_at = ? WHERE case_id = ?",
                     [changes[k] for k in changed] + [stamp, case_id])
        for key in changed:
            _event(conn, case_id, "updated", f"{key} changed from '{current[key]}' to '{changes[key]}'.", stamp)
        conn.commit()
    finally:
        conn.close()
    return get_case(case_id, db_path)


def update_status(case_id, new_status, db_path=None):
    target = _status(new_status)
    current = get_case(case_id, db_path)["case"]["status"]
    if target == current:
        raise CaseValidationError(f"The case is already {current.replace('_', ' ')}.")
    if target not in TRANSITIONS[current]:
        raise InvalidTransition(f"A case cannot move from {current.replace('_', ' ')} to "
                                f"{target.replace('_', ' ')}. Allowed: "
                                + (", ".join(sorted(TRANSITIONS[current])) or "none") + ".")
    conn = get_connection(db_path)
    try:
        stamp = now_iso()
        closed_at = stamp if target == "closed" else None
        conn.execute("UPDATE cases SET status = ?, updated_at = ?, closed_at = ? WHERE case_id = ?",
                     (target, stamp, closed_at, case_id))
        event = "reopened" if current == "closed" else "status_changed"
        _event(conn, case_id, event, f"Status changed from {current} to {target}.", stamp)
        conn.commit()
    finally:
        conn.close()
    return get_case(case_id, db_path)


def add_note(case_id, text, db_path=None):
    note = _text(text, "note", 1, 1000)
    get_case(case_id, db_path)  # raises CaseNotFound
    conn = get_connection(db_path)
    try:
        stamp = now_iso()
        _event(conn, case_id, "note", note, stamp)
        conn.execute("UPDATE cases SET updated_at = ? WHERE case_id = ?", (stamp, case_id))
        conn.commit()
    finally:
        conn.close()
    return get_case(case_id, db_path)


def attach_evidence(case_id, link_type, ref_id, db_path=None):
    """Attach one item copied from the current detector, risk or network output."""
    link_type = (link_type or "").strip().lower()
    if link_type not in LINK_TYPES:
        raise CaseValidationError("link_type must be one of: " + ", ".join(LINK_TYPES))
    ref_id = (ref_id or "").strip()
    if not ID_PATTERN.match(ref_id):
        raise CaseValidationError("ref_id is missing or not a valid ID.")
    get_case(case_id, db_path)  # raises CaseNotFound

    bundle = _bundle(db_path)
    if link_type == "finding":
        link = _finding_link(bundle, ref_id)
    elif link_type == "network":
        link = _network_link(bundle, ref_id)
    elif link_type == "account":
        link = _account_link(bundle, ref_id.upper(), db_path)
    else:
        rows = [r for r in _transactions_for(bundle, [ref_id], db_path)]
        if not rows or ref_id not in bundle["flagged_txns"]:
            raise EvidenceNotFound(f"Transaction {ref_id} is not in any reported finding.")
        link = _transaction_link(bundle, rows[0], db_path)

    conn = get_connection(db_path)
    try:
        stamp = now_iso()
        cursor = conn.execute(
            """INSERT OR IGNORE INTO case_links (case_id, link_type, ref_id, account_id, transaction_id,
               source, explanation, captured_at, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (case_id, link["link_type"], link["ref_id"], link["account_id"], link["transaction_id"],
             link["source"], link["explanation"], stamp, json.dumps(link["data"])))
        if cursor.rowcount:
            _event(conn, case_id, "evidence_added",
                   f"Evidence added: {link['link_type']} {link['ref_id']}.", stamp)
            conn.execute("UPDATE cases SET updated_at = ? WHERE case_id = ?", (stamp, case_id))
        conn.commit()
    finally:
        conn.close()
    return get_case(case_id, db_path)


def case_summary(db_path=None, recent_limit=10):
    conn = get_connection(db_path)
    try:
        total = conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0]
        by_status = {s: 0 for s in STATUSES}
        for row in conn.execute("SELECT status, COUNT(*) AS n FROM cases GROUP BY status"):
            by_status[row["status"]] = row["n"]
        critical = conn.execute(
            "SELECT COUNT(*) FROM cases WHERE severity = 'critical' AND status != 'closed'").fetchone()[0]
        recent = [dict(r) for r in conn.execute(
            """SELECT e.event_id, e.case_id, e.event_type, e.message, e.created_at, c.title
               FROM case_events e JOIN cases c ON c.case_id = e.case_id
               ORDER BY e.event_id DESC LIMIT ?""", (recent_limit,))]
    finally:
        conn.close()
    return {
        "total": total,
        "open": by_status["open"] + by_status["under_investigation"],
        "under_investigation": by_status["under_investigation"],
        "escalated": by_status["escalated"],
        "closed": by_status["closed"],
        "critical_open": critical,
        "by_status": by_status,
        "recent_activity": recent,
        "notice": config.SIMULATION_NOTICE,
    }
