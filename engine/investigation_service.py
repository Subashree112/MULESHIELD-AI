"""Phase 7: investigation views built on the detection and risk results.

Every item shown here is copied from detector output or from database rows.
Nothing is invented: if the detector did not report a pattern, it is not shown.
Patterns are described as detected by rules. They are not conclusions about
anyone's intent.
"""
from collections import defaultdict

import config
from analysis.graph_service import load_graph
from analysis.visual_data import build_visual_data
from database.db import get_connection
from engine import detection_service, risk_service
from engine.reason_codes import PATTERN_TITLES

RISK_ORDER = {"none": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
MIN_RISK_CHOICES = ("low", "medium", "high", "critical")
_CHUNK = 500

PATTERN_HIGHLIGHTS = {
    "pass_through": "rapid_pass_through",
    "circular_flow": "circular_flow",
    "funnel": "funnel",
}
STANDARD_CAVEAT = (
    "These are patterns found by transparent rules in synthetic data. They show where the "
    "rules matched, not what anyone intended. A person must review the evidence before any "
    "conclusion is drawn."
)


class NetworkNotFound(Exception):
    """Raised when a network ID is not in the selected data."""


def _levels(risk):
    return {p["account_id"]: p["level"] for p in risk["profiles"]}


def _min_risk(raw):
    value = (raw.get("min_risk") or "").strip().lower()
    if not value:
        return None
    if value not in MIN_RISK_CHOICES:
        raise ValueError("min_risk must be one of: " + ", ".join(MIN_RISK_CHOICES))
    return value


def _meets(level, minimum):
    return minimum is None or RISK_ORDER.get(level, 0) >= RISK_ORDER[minimum]


def _bank_names(db_path=None):
    conn = get_connection(db_path)
    try:
        return {row["bank_id"]: row["bank_name"]
                for row in conn.execute("SELECT bank_id, bank_name FROM banks")}
    finally:
        conn.close()


def transactions_by_ids(transaction_ids, db_path=None):
    """Transaction rows for the given IDs, oldest first."""
    ids = sorted(set(transaction_ids))
    rows = []
    if not ids:
        return rows
    conn = get_connection(db_path)
    try:
        for start in range(0, len(ids), _CHUNK):
            chunk = ids[start:start + _CHUNK]
            marks = ",".join("?" * len(chunk))
            rows += [dict(r) for r in conn.execute(
                f"""SELECT transaction_id, sender_account_id, receiver_account_id,
                       sender_bank_id, receiver_bank_id, amount, currency, timestamp,
                       status, channel
                    FROM transactions WHERE transaction_id IN ({marks})""", chunk)]
    finally:
        conn.close()
    rows.sort(key=lambda r: (r["timestamp"], r["transaction_id"]))
    return rows


# ----------------------------------------------------------------------
# Graph with risk levels
# ----------------------------------------------------------------------
def graph_view(raw_filters, max_nodes, db_path=None):
    """Same shape as the Phase 3 graph payload, plus a risk level on every node.

    min_risk keeps only accounts at or above that level (and the links between them).
    Accounts with no risk profile are shown as level "none" unless min_risk is set.
    Statistics describe the whole filtered dataset, as before.
    """
    from analysis.graph_stats import compute_statistics

    min_risk = _min_risk(raw_filters)
    risk = risk_service.get_risk(raw_filters, db_path)
    graph = risk["graph"]
    levels = _levels(risk)
    shown = graph
    if min_risk:
        keep = [a for a in graph.nodes if _meets(levels.get(a, "none"), min_risk)]
        shown = graph.subgraph(keep).copy()
    stats_graph, transactions = load_graph(risk["filters"], db_path)
    return {
        "filters": risk["filters"],
        "min_risk": min_risk,
        "statistics": compute_statistics(stats_graph, transactions),
        "graph": build_visual_data(shown, max_nodes, risk_levels=levels),
        "risk_levels": list(MIN_RISK_CHOICES),
        "notice": config.SIMULATION_NOTICE,
    }


# ----------------------------------------------------------------------
# Networks
# ----------------------------------------------------------------------
def network_list(raw_filters, db_path=None):
    detection = detection_service.get_detection(raw_filters, db_path)
    risk = risk_service.get_risk(raw_filters, db_path)
    levels = _levels(risk)
    minimum = _min_risk(raw_filters)
    out = []
    for net in detection["networks"]:
        highest = max((levels.get(a, "none") for a in net["involved_accounts"]),
                      key=lambda lv: RISK_ORDER[lv], default="none")
        if not _meets(highest, minimum):
            continue
        out.append({
            "network_id": net["network_id"],
            "summary": net["summary"],
            "account_count": len(net["involved_accounts"]),
            "flagged_account_count": len(net["flagged_accounts"]),
            "bank_count": len(net["bank_ids"]),
            "patterns": net["patterns"],
            "transaction_count": len(net["transaction_ids"]),
            "total_volume": net["total_volume"],
            "confidence": net["confidence"],
            "highest_level": highest,
            "reason_codes": net["reason_codes"],
        })
    return {"count": len(out), "networks": out, "filters": detection["filters"],
            "min_risk": minimum, "notice": config.SIMULATION_NOTICE}


def network_detail(raw_filters, network_id, db_path=None):
    detection = detection_service.get_detection(raw_filters, db_path)
    risk = risk_service.get_risk(raw_filters, db_path)
    net = next((n for n in detection["networks"] if n["network_id"] == network_id), None)
    if net is None:
        raise NetworkNotFound(f"Network {network_id} is not in the selected data.")

    levels = _levels(risk)
    graph = risk["graph"]
    profiles = {p["account_id"]: p for p in risk["profiles"]}
    wanted_findings = set(net["finding_ids"])
    findings = [f for f in detection["findings"] if f["finding_id"] in wanted_findings]
    txns = transactions_by_ids(net["transaction_ids"], db_path)
    banks = _bank_names(db_path)

    sent = defaultdict(float)
    received = defaultdict(float)
    for t in txns:
        sent[t["sender_account_id"]] += t["amount"]
        received[t["receiver_account_id"]] += t["amount"]

    accounts = []
    for account in net["involved_accounts"]:
        node = graph.nodes[account] if account in graph else {}
        profile = profiles.get(account)
        accounts.append({
            "account_id": account,
            "bank_name": node.get("bank_name", banks.get(node.get("bank_id"), "")),
            "account_type": node.get("account_type", "unknown"),
            "level": levels.get(account, "none"),
            "score": profile["score"] if profile else 0.0,
            "flagged": account in net["flagged_accounts"],
            "sent_in_network": round(sent[account], 2),
            "received_in_network": round(received[account], 2),
        })

    flagged_reasons = [f["summary"] for f in findings]
    uncertainty = []
    for f in findings:
        if f["uncertainty"] not in uncertainty:
            uncertainty.append(f["uncertainty"])

    return {
        "network_id": net["network_id"],
        "summary": net["summary"],
        "why_flagged": {
            "statement": ("Flagged because rules matched the patterns listed below. "
                          "The rules reported these reasons:"),
            "findings": flagged_reasons,
            "reason_codes": net["reason_codes"],
        },
        "patterns": [{"pattern_type": p, "title": PATTERN_TITLES.get(p, p)} for p in net["patterns"]],
        "accounts": accounts,
        "evidence": [{
            "finding_id": f["finding_id"],
            "pattern_type": f["pattern_type"],
            "pattern_title": f["pattern_title"],
            "primary_account": f["primary_account"],
            "summary": f["summary"],
            "evidence": f["evidence"],
            "reason_codes": f["reason_codes"],
            "confidence": f["confidence"],
            "uncertainty": f["uncertainty"],
        } for f in findings],
        "money_flow": [{
            "transaction_id": t["transaction_id"],
            "timestamp": t["timestamp"],
            "source": t["sender_account_id"],
            "source_bank": banks.get(t["sender_bank_id"], t["sender_bank_id"]),
            "destination": t["receiver_account_id"],
            "destination_bank": banks.get(t["receiver_bank_id"], t["receiver_bank_id"]),
            "amount": round(t["amount"], 2),
            "status": t["status"],
            "channel": t["channel"],
        } for t in txns],
        "total_volume": net["total_volume"],
        "caveats": uncertainty + [STANDARD_CAVEAT],
        "filters": detection["filters"],
        "notice": config.SIMULATION_NOTICE,
    }


# ----------------------------------------------------------------------
# Account investigation
# ----------------------------------------------------------------------
ACCOUNT_TXN_LIMIT = 200


def account_investigation(raw_filters, account_id, db_path=None):
    """Risk profile, findings, networks and transactions for one account."""
    account = (account_id or "").strip().upper()
    if not account:
        raise ValueError("account_id is required")
    profile = risk_service.get_profile(raw_filters, account, db_path)  # AccountNotFound if absent
    risk = risk_service.get_risk(raw_filters, db_path)
    view = detection_service.account_view(raw_filters, account, db_path)
    node = risk["graph"].nodes[account]
    flagged_txns = set(profile["flagged_transaction_ids"])

    conn = get_connection(db_path)
    try:
        rows = [dict(r) for r in conn.execute(
            """SELECT transaction_id, sender_account_id, receiver_account_id,
                      sender_bank_id, receiver_bank_id, amount, timestamp, status, channel
               FROM transactions
               WHERE sender_account_id = ? OR receiver_account_id = ?
               ORDER BY timestamp, transaction_id""", (account, account))]
    finally:
        conn.close()

    total_out = sum(r["amount"] for r in rows if r["sender_account_id"] == account)
    total_in = sum(r["amount"] for r in rows if r["receiver_account_id"] == account)
    counterparties = defaultdict(lambda: {"sent_to": 0.0, "received_from": 0.0, "count": 0})
    for r in rows:
        sent_by_account = r["sender_account_id"] == account
        other = r["receiver_account_id"] if sent_by_account else r["sender_account_id"]
        entry = counterparties[other]
        entry["count"] += 1
        if sent_by_account:
            entry["sent_to"] += r["amount"]
        else:
            entry["received_from"] += r["amount"]

    banks = _bank_names(db_path)
    return {
        "account": {
            "account_id": account,
            "bank_name": node["bank_name"],
            "account_type": node["account_type"],
            "transaction_count": len(rows),
            "total_sent": round(total_out, 2),
            "total_received": round(total_in, 2),
        },
        "profile": profile,
        "findings": view["findings"],
        "networks": view["networks"],
        "transactions": [{
            **r,
            "source_bank": banks.get(r["sender_bank_id"], r["sender_bank_id"]),
            "destination_bank": banks.get(r["receiver_bank_id"], r["receiver_bank_id"]),
            "flagged": r["transaction_id"] in flagged_txns,
        } for r in rows[:ACCOUNT_TXN_LIMIT]],
        "transactions_total": len(rows),
        "transactions_truncated": len(rows) > ACCOUNT_TXN_LIMIT,
        "counterparties": sorted(
            ({"account_id": k, **v} for k, v in counterparties.items()),
            key=lambda c: -(c["sent_to"] + c["received_from"]))[:50],
        "caveats": profile["caveats"] + [STANDARD_CAVEAT],
        "notice": config.SIMULATION_NOTICE,
    }


# ----------------------------------------------------------------------
# Timeline
# ----------------------------------------------------------------------
def timeline(raw_filters, db_path=None, account_id=None, network_id=None, pattern=None,
             min_risk=None, limit=100, offset=0):
    """Suspicious transactions in time order, with the evidence each one appears in."""
    detection = detection_service.get_detection(raw_filters, db_path)
    risk = risk_service.get_risk(raw_filters, db_path)
    levels = _levels(risk)
    minimum = min_risk

    patterns_of = defaultdict(set)
    findings_of = defaultdict(set)
    for f in detection["findings"]:
        for t in f["transaction_ids"]:
            patterns_of[t].add(f["pattern_type"])
            findings_of[t].add(f["finding_id"])
    networks_of = defaultdict(set)
    network_members = set()
    if network_id:
        net = next((n for n in detection["networks"] if n["network_id"] == network_id), None)
        if net is None:
            raise NetworkNotFound(f"Network {network_id} is not in the selected data.")
        network_members = set(net["transaction_ids"])
    for n in detection["networks"]:
        for t in n["transaction_ids"]:
            networks_of[t].add(n["network_id"])

    rows = transactions_by_ids(patterns_of.keys(), db_path)
    banks = _bank_names(db_path)
    items = []
    for r in rows:
        tid = r["transaction_id"]
        if network_id and tid not in network_members:
            continue
        if account_id and account_id not in (r["sender_account_id"], r["receiver_account_id"]):
            continue
        if pattern and pattern not in patterns_of[tid]:
            continue
        txn_level = max(levels.get(r["sender_account_id"], "none"),
                        levels.get(r["receiver_account_id"], "none"),
                        key=lambda lv: RISK_ORDER[lv])
        if not _meets(txn_level, minimum):
            continue
        highlights = sorted(PATTERN_HIGHLIGHTS[p] for p in patterns_of[tid] if p in PATTERN_HIGHLIGHTS)
        items.append({
            "transaction_id": tid,
            "timestamp": r["timestamp"],
            "source": r["sender_account_id"],
            "source_bank": banks.get(r["sender_bank_id"], r["sender_bank_id"]),
            "destination": r["receiver_account_id"],
            "destination_bank": banks.get(r["receiver_bank_id"], r["receiver_bank_id"]),
            "amount": round(r["amount"], 2),
            "status": r["status"],
            "risk_level": txn_level,
            "patterns": sorted(patterns_of[tid]),
            "highlights": highlights,
            "finding_ids": sorted(findings_of[tid]),
            "network_ids": sorted(networks_of[tid]),
        })

    page = items[offset:offset + limit]
    return {
        "count": len(items),
        "limit": limit,
        "offset": offset,
        "items": page,
        "filters": detection["filters"],
        "note": ("Only transactions that the rules reported are shown. The rules do not detect "
                 "bursts on their own; rapid pass-through is the closest evidence of fast movement."),
        "notice": config.SIMULATION_NOTICE,
    }
