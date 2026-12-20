"""
Detection orchestrator (Phase 4).

run_detection() is the one function that runs everything, in order:
1. Read the completed transactions from the graph.
2. Run the three pattern rules (funnel, pass-through, circular flow).
3. Apply the merchant guard (holds back weak findings about busy businesses).
4. Group the reported findings into networks.
5. Summarise the results.
"""
import copy

import config
from engine.common import account_activity, confidence_level, graph_transactions
from engine.merchant_guard import apply_merchant_guard
from engine.networks import build_networks
from engine.reason_codes import PATTERN_ORDER
from engine.rules import detect_circular_flows, detect_funnels, detect_pass_through

NOTICE = (
    "Detection results are indicators for human review, built from synthetic data. "
    "A finding is not proof that any account is involved in crime."
)


def run_detection(graph, settings=None):
    """Run every rule on `graph` and return a plain dictionary of results.

    `settings` defaults to config.DETECTION. A copy is used, so the original
    settings are never changed by a run.
    """
    cfg = copy.deepcopy(settings if settings is not None else config.DETECTION)
    records = graph_transactions(graph, cfg["statuses"])
    activity = account_activity(records)

    raw = (detect_funnels(records, graph, cfg)
           + detect_pass_through(records, graph, cfg)
           + detect_circular_flows(records, graph, cfg))
    raw.sort(key=lambda f: (PATTERN_ORDER.index(f["pattern_type"]),
                            f["primary_account"], f["transaction_ids"][0]))
    for number, finding in enumerate(raw, start=1):
        finding["finding_id"] = f"F-{number:04d}"

    levels = cfg["confidence_levels"]
    for finding in raw:
        finding["confidence_level"] = confidence_level(finding["confidence"], levels)

    reported, held_back = apply_merchant_guard(raw, graph, activity, cfg)

    networks = build_networks(reported, records, cfg)
    flagged = sorted({a for f in reported for a in f["flagged_accounts"]})
    involved = sorted({a for f in reported for a in f["account_ids"]})
    by_pattern = {name: 0 for name in PATTERN_ORDER}
    for finding in reported:
        by_pattern[finding["pattern_type"]] += 1

    return {
        "notice": NOTICE,
        "summary": {
            "accounts_analysed": graph.number_of_nodes(),
            "transactions_analysed": len(records),
            "findings_total": len(raw),
            "findings_reported": len(reported),
            "findings_held_back": len(held_back),
            "findings_by_pattern": by_pattern,
            "flagged_accounts": len(flagged),
            "involved_accounts": len(involved),
            "networks": len(networks),
        },
        "findings": reported,
        "held_back": held_back,
        "networks": networks,
        "flagged_account_ids": flagged,
        "parameters": cfg,
    }
