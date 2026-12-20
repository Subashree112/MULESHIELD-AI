"""
Connects the detection engine to the database and the web API (Phase 4).

Results are kept in a small in-memory cache, so the dashboard does not
recalculate on every click. The cache is cleared whenever a new dataset is
generated.
"""
import json
from collections import OrderedDict

import config
from analysis.graph_filters import normalize_filters
from analysis.graph_service import AccountNotFound, load_graph
from analysis.graph_stats import to_builtin
from engine.detector import run_detection
from engine.reason_codes import PATTERN_TITLES, REASON_CODES

_CACHE = OrderedDict()
_CACHE_SIZE = 16


def clear_cache():
    _CACHE.clear()


def get_detection(raw_filters, db_path=None):
    """Run detection on the data selected by the filters (cached)."""
    filters = normalize_filters(raw_filters)
    if filters["statuses"] is None:
        filters["statuses"] = list(config.DETECTION["statuses"])
    key = (str(db_path), json.dumps(filters, sort_keys=True))
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]

    graph, _ = load_graph(filters, db_path)
    result = to_builtin(run_detection(graph))
    result["filters"] = filters
    _CACHE[key] = result
    while len(_CACHE) > _CACHE_SIZE:
        _CACHE.popitem(last=False)
    return result


def filter_findings(result, pattern=None, min_confidence=0.0, include_held_back=False):
    findings = list(result["findings"])
    if include_held_back:
        findings += result["held_back"]
    if pattern:
        findings = [f for f in findings if f["pattern_type"] == pattern]
    return [f for f in findings if f["confidence"] >= min_confidence]


def account_view(raw_filters, account_id, db_path=None):
    """Everything the detection found about one account."""
    account = (account_id or "").strip().upper()
    if not account:
        raise ValueError("account_id is required")
    filters = normalize_filters(raw_filters)
    graph, _ = load_graph(filters, db_path)
    if account not in graph:
        raise AccountNotFound(f"account {account} has no transactions in the current filter")
    result = get_detection(raw_filters, db_path)
    node = graph.nodes[account]
    return to_builtin({
        "account_id": account,
        "bank_name": node["bank_name"],
        "account_type": node["account_type"],
        "transaction_count": node["transaction_count"],
        "total_sent": node["total_sent"],
        "total_received": node["total_received"],
        "flagged_by_rules": account in result["flagged_account_ids"],
        "findings": [f for f in result["findings"] + result["held_back"]
                     if account in f["account_ids"]],
        "networks": [n for n in result["networks"] if account in n["involved_accounts"]],
    })


def detection_config():
    """The thresholds and explanations, so the dashboard can show them."""
    return to_builtin({
        "parameters": config.DETECTION,
        "reason_codes": REASON_CODES,
        "pattern_titles": PATTERN_TITLES,
        "notice": config.SIMULATION_NOTICE,
    })
