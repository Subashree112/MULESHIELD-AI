"""Phase 5: explainable 0-100 risk score for each account flagged by the Phase 4 rules.

The score is built from components. Each component has a fixed maximum number of
points (config.RISK["weights"]). Every point is explained in plain language.

Rules used to avoid double counting:
  1. Findings for an account are read strongest first. A finding earns points only
     for transactions that no stronger finding has already counted. Its strength is
     scaled by the share of new transactions.
  2. Within one pattern type, only the strongest finding counts. Several findings of
     the same type add no points, but they still appear in the explanation.
  3. Money and volume are summed over unique transactions, so a transaction shared by
     two findings is counted once.

The score never uses the synthetic evaluation labels. It uses only the detection
result, the transactions and the account types. A score is an ordering aid for
review. It is not a probability that an account is involved in crime.
"""
import copy
import math
from collections import defaultdict

import config
from engine.common import MAX_CONFIDENCE, account_activity
from engine.merchant_guard import has_busy_business_profile
from engine.reason_codes import PATTERN_ORDER, PATTERN_TITLES

COMPONENT_LABELS = {
    "funnel": "Funnel evidence",
    "pass_through": "Rapid pass-through evidence",
    "circular_flow": "Circular flow evidence",
    "network": "Network connections",
    "money_flow": "Share of money in flagged transactions",
    "volume": "Flagged money volume",
    "repetition": "Repeated suspicious activity",
}
PATTERN_KEYS = PATTERN_ORDER


def validate_risk_settings(cfg):
    """Raise ValueError if the risk settings are inconsistent."""
    total = sum(cfg["weights"].values())
    if total != 100:
        raise ValueError(f"risk weights must add up to 100, got {total}")
    missing = set(COMPONENT_LABELS) - set(cfg["weights"])
    if missing:
        raise ValueError(f"risk weights missing: {sorted(missing)}")
    minimums = cfg["level_minimums"]
    if minimums["low"] != 0 or not (minimums["low"] < minimums["medium"]
                                    < minimums["high"] < minimums["critical"] <= 100):
        raise ValueError("level_minimums must increase from low to critical, ending at most at 100")


def level_for(score, minimums):
    """Name of the level for a score, using the lowest-score rule."""
    chosen = "low"
    for name in ("low", "medium", "high", "critical"):
        if score >= minimums[name]:
            chosen = name
    return chosen


def _component(key, points, maximum, detail, finding_ids=(), transaction_ids=()):
    return {"key": key, "label": COMPONENT_LABELS.get(key, PATTERN_TITLES.get(key, key)),
            "points": round(points, 2), "max_points": maximum, "detail": detail,
            "finding_ids": sorted(finding_ids), "transaction_ids": sorted(transaction_ids)}


def _fraction(value, full):
    return 0.0 if full <= 0 else min(1.0, value / full)


def score_accounts(result, records, graph, settings=None):
    """Score every account that the Phase 4 rules flagged.

    result   : output of engine.detector.run_detection (plain dictionaries)
    records  : Tx records for the same transactions (engine.common.graph_transactions)
    graph    : the NetworkX graph used for the detection run
    settings : optional copy of config.RISK for tests
    """
    cfg = copy.deepcopy(settings if settings is not None else config.RISK)
    validate_risk_settings(cfg)
    guard = result["parameters"]["merchant_guard"]
    weights = cfg["weights"]
    minimums = cfg["level_minimums"]

    amounts = {t.txn_id: t.amount for t in records}
    parties = {t.txn_id: (t.sender, t.receiver) for t in records}
    totals = defaultdict(float)
    for t in records:
        totals[t.sender] += t.amount
        totals[t.receiver] += t.amount
    activity = account_activity(records)

    reported = result["findings"]
    held = result["held_back"]
    findings_for = defaultdict(list)
    for finding in reported:
        for account in finding["flagged_accounts"]:
            findings_for[account].append(finding)
    held_for = defaultdict(list)
    for finding in held:
        for account in finding["flagged_accounts"]:
            held_for[account].append(finding["finding_id"])

    networks_for = defaultdict(list)
    for network in result["networks"]:
        for account in network["involved_accounts"]:
            networks_for[account].append(network)

    profiles = [
        _score_one(account, findings_for[account], held_for[account], networks_for[account],
                   amounts, parties, totals[account], activity, graph, guard, weights,
                   minimums, cfg)
        for account in sorted(result["flagged_account_ids"])
    ]
    profiles.sort(key=lambda p: (-p["score"], p["account_id"]))
    for rank, profile in enumerate(profiles, start=1):
        profile["rank"] = rank

    return {
        "summary": _summary(profiles),
        "profiles": profiles,
        "parameters": cfg,
        "merchant_guard": guard,
        "notice": ("Risk scores are ordering aids for review built from transaction patterns. "
                   "A score is not a probability and does not show that an account is criminal."),
    }


def _score_one(account, findings, held_ids, networks, amounts, parties, total_volume,
               activity, graph, guard, weights, minimums, cfg):
    # 1. Read the findings strongest first and count only new transactions.
    ordered = sorted(findings, key=lambda f: (-f["confidence"], f["finding_id"]))
    claimed = set()
    counted = []
    repeated_ids = []
    for finding in ordered:
        txns = set(finding["transaction_ids"])
        new = txns - claimed
        if not new:
            repeated_ids.append(finding["finding_id"])
            continue
        effective = finding["confidence"] * len(new) / len(txns)
        claimed |= new
        counted.append({
            "finding_id": finding["finding_id"],
            "pattern_type": finding["pattern_type"],
            "confidence": round(finding["confidence"], 3),
            "effective_confidence": round(effective, 3),
            "new_transaction_ids": sorted(new),
            "overlap_transaction_ids": sorted(txns - new),
        })

    components = []
    rule_breakdown = {}
    for pattern in PATTERN_KEYS:
        mine = [c for c in counted if c["pattern_type"] == pattern]
        best = max((c["effective_confidence"] for c in mine), default=0.0)
        points = weights[pattern] * _fraction(best, MAX_CONFIDENCE)
        ids = [c["finding_id"] for c in mine]
        if mine:
            detail = (f"{len(mine)} finding(s) of this type. The strongest counts with rule-match "
                      f"strength {best:.2f} (out of {MAX_CONFIDENCE}), using only new transactions. "
                      f"Findings: {', '.join(ids)}.")
        else:
            detail = "No reported finding of this type counted for this account."
        components.append(_component(pattern, points, weights[pattern], detail, ids,
                                     [t for c in mine for t in c["new_transaction_ids"]]))
        rule_breakdown[pattern] = {"points": round(points, 2), "max_points": weights[pattern],
                                   "finding_ids": ids, "best_effective_confidence": round(best, 3)}

    # 2. Network connections: other flagged accounts that share a network with this one.
    others = set()
    network_ids = []
    for network in networks:
        network_ids.append(network["network_id"])
        others |= set(network["flagged_accounts"]) - {account}
    others = sorted(others)
    n_other = len(others)
    net_points = weights["network"] * _fraction(n_other, cfg["network_saturation_accounts"])
    shown = ", ".join(others[:5]) + (" and more" if n_other > 5 else "")
    net_detail = (f"Shares {len(network_ids)} network(s) with {n_other} other flagged account(s)"
                  + (f": {shown}." if n_other else "."))
    components.append(_component("network", net_points, weights["network"], net_detail,
                                 network_ids))

    # 3. Money flow and volume. Only transactions where this account is a party count,
    # so a share cannot exceed 100%. Each transaction is counted once.
    own = sorted(t for t in claimed if account in parties[t])
    flagged_volume = sum(amounts[t] for t in own)
    share = flagged_volume / total_volume if total_volume > 0 else 0.0
    flow_points = weights["money_flow"] * _fraction(share, cfg["money_flow_full_share"])
    components.append(_component(
        "money_flow", flow_points, weights["money_flow"],
        f"INR {flagged_volume:,.2f} of INR {total_volume:,.2f} ({share:.0%}) moved through "
        f"transactions tied to reported findings.", transaction_ids=own))

    vol_points = weights["volume"] * (
        math.log10(1 + flagged_volume) / math.log10(1 + cfg["volume_saturation_inr"])
        if cfg["volume_saturation_inr"] > 0 else 0.0)
    vol_points = min(weights["volume"], max(0.0, vol_points))
    components.append(_component(
        "volume", vol_points, weights["volume"],
        f"Flagged money is INR {flagged_volume:,.2f} (log scale, full points at "
        f"INR {cfg['volume_saturation_inr']:,}).", transaction_ids=own))

    # 4. Repetition: findings that added new transactions, beyond the first.
    extra = max(0, len(counted) - 1)
    rep_points = weights["repetition"] * _fraction(extra, cfg["repetition_saturation"])
    rep_detail = (f"{len(counted)} finding(s) added new transactions; {extra} beyond the first."
                  + (f" {len(repeated_ids)} other finding(s) repeated transactions already "
                     f"counted and added no points." if repeated_ids else ""))
    components.append(_component("repetition", rep_points, weights["repetition"], rep_detail,
                                 [c["finding_id"] for c in counted]))

    raw = sum(c["points"] for c in components)
    adjustments = []
    score = raw

    # 5. Merchant cap: ordinary busy-business activity cannot reach High or Critical.
    busy = has_busy_business_profile(account, graph, activity, guard)
    strong = [c for c in counted if c["pattern_type"] in guard["override_patterns"]
              and c["confidence"] >= guard["override_confidence"]]
    if busy and not strong and score > cfg["merchant_score_cap"]:
        adjustments.append({
            "type": "merchant_cap", "from": round(score, 1), "to": cfg["merchant_score_cap"],
            "text": (f"Capped at {cfg['merchant_score_cap']} because this is a busy business or "
                     f"merchant account. Only funnel-shaped evidence was reported, and that "
                     f"pattern alone cannot override the merchant guard."),
        })
        score = cfg["merchant_score_cap"]

    # 6. Critical needs at least N separate findings.
    critical_floor = minimums["critical"]
    if score >= critical_floor and len(counted) < cfg["critical_min_findings"]:
        cap = round(critical_floor - 0.1, 1)
        adjustments.append({
            "type": "critical_needs_corroboration", "from": round(score, 1), "to": cap,
            "text": (f"Capped below Critical: Critical needs evidence from at least "
                     f"{cfg['critical_min_findings']} separate findings, and this account has "
                     f"{len(counted)}."),
        })
        score = cap

    score = round(min(100.0, max(0.0, score)), 1)
    level = level_for(score, minimums)

    explanation = [f"{c['label']}: {c['points']:.1f} of {c['max_points']} points. {c['detail']}"
                   for c in components]
    if held_ids:
        explanation.append(f"Not counted: {len(held_ids)} held-back finding(s) from the merchant "
                           f"guard ({', '.join(sorted(held_ids))}).")
    for adj in adjustments:
        explanation.append(f"Adjustment: {adj['text']} Score changed from {adj['from']} to {adj['to']}.")
    explanation.append(f"Total before adjustments: {raw:.1f}. Final score: {score:.1f} ({level}).")

    caveats = sorted({f["uncertainty"] for f in findings if f.get("uncertainty")})
    return {
        "account_id": account,
        "account_type": graph.nodes[account]["account_type"] if account in graph else "unknown",
        "score": score,
        "raw_score": round(raw, 2),
        "level": level,
        "is_merchant_profile": busy,
        "rank": None,
        "components": components,
        "rule_breakdown": rule_breakdown,
        "adjustments": adjustments,
        "explanation": explanation,
        "counted_findings": counted,
        "repeated_finding_ids": sorted(repeated_ids),
        "held_back_finding_ids": sorted(held_ids),
        "finding_ids": sorted(f["finding_id"] for f in findings),
        "network_ids": sorted(network_ids),
        "flagged_transaction_ids": sorted(claimed),
        "flagged_volume": round(flagged_volume, 2),
        "total_volume": round(total_volume, 2),
        "caveats": caveats,
    }


def unscored_profile(account, graph):
    """Profile for an account that no rule flagged. It has no evidence and a zero score."""
    return {
        "account_id": account,
        "account_type": graph.nodes[account]["account_type"] if account in graph else "unknown",
        "score": 0.0, "raw_score": 0.0, "level": "low", "is_merchant_profile": False,
        "rank": None, "components": [], "rule_breakdown": {}, "adjustments": [],
        "explanation": ["No reported detection evidence. Score 0.0 (low)."],
        "counted_findings": [], "repeated_finding_ids": [], "held_back_finding_ids": [],
        "finding_ids": [], "network_ids": [], "flagged_transaction_ids": [],
        "flagged_volume": 0.0, "total_volume": 0.0, "caveats": [],
    }


def _summary(profiles):
    levels = {name: 0 for name in ("low", "medium", "high", "critical")}
    for p in profiles:
        levels[p["level"]] += 1
    return {
        "accounts_scored": len(profiles),
        "levels": levels,
        "merchant_profiles": sum(1 for p in profiles if p["is_merchant_profile"]),
        "capped_adjustments": sum(len(p["adjustments"]) for p in profiles),
        "highest_score": profiles[0]["score"] if profiles else 0.0,
    }
