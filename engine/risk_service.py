"""Phase 5 service: connects the risk engine to the database, with a small cache.

The same graph filters as the detection pages apply (bank, status, dates, amounts).
Results are cached in memory and cleared when a new dataset is generated.
"""
import json
from collections import OrderedDict

import config
from analysis.graph_filters import normalize_filters
from analysis.graph_service import AccountNotFound, load_graph
from engine import detection_service
from engine.common import graph_transactions
from engine.reason_codes import PATTERN_TITLES
from engine.risk_scoring import level_for, score_accounts, unscored_profile, validate_risk_settings

_CACHE = OrderedDict()
_CACHE_SIZE = 16
LEVELS = ("low", "medium", "high", "critical")


def clear_cache():
    _CACHE.clear()


def get_risk(raw_filters, db_path=None):
    """Risk scores for every flagged account under the given filters."""
    filters = normalize_filters(raw_filters)
    if filters["statuses"] is None:
        filters["statuses"] = list(config.DETECTION["statuses"])
    key = (db_path, json.dumps(filters, sort_keys=True, default=str))
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]

    graph, _ = load_graph(filters, db_path)
    detection = detection_service.get_detection(raw_filters, db_path)
    records = graph_transactions(graph, detection["parameters"]["statuses"])
    risk = score_accounts(detection, records, graph)
    risk["filters"] = filters
    risk["graph"] = graph
    _CACHE[key] = risk
    while len(_CACHE) > _CACHE_SIZE:
        _CACHE.popitem(last=False)
    return risk


def filter_profiles(risk, level=None, min_score=0.0, pattern=None, search=None):
    """Profiles that match the filters, in rank order."""
    out = []
    needle = (search or "").strip().upper()
    for profile in risk["profiles"]:
        if level and profile["level"] != level:
            continue
        if profile["score"] < min_score:
            continue
        if pattern and not any(c["pattern_type"] == pattern for c in profile["counted_findings"]):
            continue
        if needle and needle not in profile["account_id"].upper():
            continue
        out.append(profile)
    return out


def get_profile(raw_filters, account_id, db_path=None):
    """Full risk profile for one account. Raises AccountNotFound if it is not in the graph."""
    risk = get_risk(raw_filters, db_path)
    graph = risk["graph"]
    if account_id not in graph:
        raise AccountNotFound(f"Account {account_id} is not in the selected data.")
    for profile in risk["profiles"]:
        if profile["account_id"] == account_id:
            return profile
    return unscored_profile(account_id, graph)


def risk_config():
    cfg = config.RISK
    validate_risk_settings(cfg)
    return {
        "parameters": cfg,
        "levels": list(LEVELS),
        "pattern_titles": PATTERN_TITLES,
        "merchant_guard": config.DETECTION["merchant_guard"],
        "notice": ("Risk scores are ordering aids for review built from transaction patterns. "
                   "A score is not a probability and does not show that an account is criminal."),
        "method": [
            "Each rule contributes its strongest finding only, and only transactions not already counted.",
            "Network, money-flow, volume and repetition points add context for flagged accounts.",
            "Busy business and merchant accounts are capped unless strong override evidence exists.",
            "Critical needs evidence from at least two separate findings.",
        ],
    }


def level_of(score):
    return level_for(score, config.RISK["level_minimums"])
