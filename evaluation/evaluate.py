"""Compare detector output with the synthetic ground truth.

Data flow (one direction only):
    database -> graph and transactions -> detector (engine/) -> detector output
    database -> evaluation_labels -> ground truth (this package only)
    detector output + ground truth -> metrics, errors, reports

Nothing is written back to the detector, the settings or the database.
"""
import copy
from collections import defaultdict

import config
from analysis.graph_filters import normalize_filters
from analysis.graph_service import load_graph
from engine.common import graph_transactions
from engine.detector import run_detection
from engine.reason_codes import PATTERN_ORDER, PATTERN_TITLES
from engine.risk_scoring import score_accounts
from evaluation.ground_truth import (
    load_labels,
    rule_truth,
    suspicious_accounts,
    suspicious_transactions,
    transactions_within,
    truth_networks,
)
from evaluation.metrics import classification_metrics, histogram, score_cutoff_curve

RULE_KEYS = {"funnel": "funnel", "pass_through": "pass_through", "circular_flow": "circular_flow"}
LEVELS = ("low", "medium", "high", "critical")
SCORE_EDGES = [0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100]

LIMITATIONS = [
    "All data is synthetic. Results show how the detector behaves on the generator's planted patterns. They do not show real-world accuracy.",
    "The ground truth is what the generator planted, not confirmed criminal activity. Planted patterns are simpler and more regular than real money-laundering schemes.",
    "The generator is designed around the detector's rules. A detector that matches the generator is not proof that it would find real schemes.",
    "Per-rule truth uses a documented mapping (config.EVALUATION truth_map). A cash-out account is suspicious but counts as truth for no rule, so it can only appear as a network-level or account-level miss.",
    "Thresholds were chosen while the detector was being built, using this same synthetic data. Scores on this data are therefore optimistic. Held-out data and real data are needed.",
    "Experiments and sweeps show trade-offs. They are not a basis for automatically changing settings. Any change must be reviewed by people, and must be checked on new data.",
    "Small datasets give noisy metrics. A single account can change precision or recall noticeably at small sizes.",
    "Metrics are undefined (shown as None) when the denominator is zero. They are never treated as zero.",
    "Risk scores are ordering aids. Precision-recall over score cut-offs shows the trade-off for a chosen cut-off, not a probability of crime.",
]


def apply_overrides(cfg, overrides):
    """Set dotted paths such as 'funnel.min_sources' in a copy of the settings."""
    for path, value in overrides.items():
        parts = path.split(".")
        node = cfg
        for part in parts[:-1]:
            if part not in node:
                raise ValueError(f"unknown setting: {path}")
            node = node[part]
        if parts[-1] not in node:
            raise ValueError(f"unknown setting: {path}")
        node[parts[-1]] = value
    return cfg


def _detect(graph, overrides=None):
    cfg = apply_overrides(copy.deepcopy(config.DETECTION), overrides or {})
    detection = run_detection(graph, cfg)
    records = graph_transactions(graph, cfg["statuses"])
    return detection, records


def _rule_accounts(findings, pattern):
    return {a for f in findings if f["pattern_type"] == pattern for a in f["flagged_accounts"]}


def _rule_txns(findings, pattern):
    return {t for f in findings if f["pattern_type"] == pattern for t in f["transaction_ids"]}


def evaluate(db_path, include_experiments=True):
    """Full evaluation report for the dataset in db_path."""
    labels = load_labels(db_path)
    if not labels:
        raise ValueError("the dataset has no ground-truth labels. Generate a dataset first.")
    universe = set(labels)
    suspicious = suspicious_accounts(labels)

    graph, _ = load_graph(normalize_filters({"statuses": "completed"}), db_path)
    detection, records = _detect(graph)
    risk = score_accounts(detection, records, graph)
    scores = {p["account_id"]: p["score"] for p in risk["profiles"]}
    levels = {p["account_id"]: p["level"] for p in risk["profiles"]}
    profiles = {p["account_id"]: p for p in risk["profiles"]}
    findings = detection["findings"]

    tx_universe = {t.txn_id for t in records}
    txn_truth = suspicious_transactions(records, suspicious)
    txn_pred = {t for f in findings for t in f["transaction_ids"]}

    tx_accounts = {t.sender for t in records} | {t.receiver for t in records}
    unobservable = universe - tx_accounts

    report = {
        "notice": ("Synthetic evaluation. Ground-truth labels are used only to score the detector. "
                   "They are never used to train, tune or change detection."),
        "ground_truth": _ground_truth_summary(labels, records, suspicious, unobservable),
        "detection_output": _detection_summary(detection),
        "account_level": _account_block(universe, set(detection["flagged_account_ids"]), suspicious,
                                        unobservable),
        "transaction_level": _txn_block(tx_universe, txn_pred, txn_truth),
        "by_rule": {},
        "networks": _network_block(detection, records, suspicious, universe),
        "risk": _risk_block(universe, suspicious, scores, levels, risk),
        "errors": {},
        "limitations": LIMITATIONS,
    }

    for rule in PATTERN_ORDER:
        truth = rule_truth(labels, rule)
        pred = _rule_accounts(findings, rule)
        truth_t = transactions_within(records, truth)
        pred_t = _rule_txns(findings, rule)
        report["by_rule"][rule] = {
            "title": PATTERN_TITLES[rule],
            "truth_accounts": len(truth),
            "predicted_accounts": len(pred),
            "account_level": _account_block(universe, pred, truth, unobservable),
            "transaction_level": _txn_block(tx_universe, pred_t, truth_t),
        }

    report["by_role"] = _by_role(labels, detection, universe, unobservable)
    report["errors"] = _errors(labels, detection, records, profiles, universe, suspicious, txn_truth,
                               tx_universe, txn_pred)
    if include_experiments:
        report["experiments"] = _experiments(graph, labels, universe, suspicious, tx_universe)
        report["sweeps"] = _sweeps(graph, labels, universe, suspicious, tx_universe)
    return report


# ----------------------------------------------------------------------
# Blocks
# ----------------------------------------------------------------------
def _by_role(labels, detection, universe, unobservable):
    """For each planted pattern: how many accounts were planted, found, and not found.

    Also shows which normal patterns were wrongly flagged. Used to see WHERE misses happen.
    """
    flagged = set(detection["flagged_account_ids"])
    roles = defaultdict(lambda: {"scenario": None, "planted": 0, "flagged": 0, "without_transactions": 0})
    for account, info in labels.items():
        row = roles[info["pattern"]]
        row["scenario"] = info["scenario"]
        row["planted"] += 1
        row["suspicious"] = info["is_suspicious"]
        if account in flagged:
            row["flagged"] += 1
        if account in unobservable:
            row["without_transactions"] += 1
    out = {}
    for pattern in sorted(roles):
        row = roles[pattern]
        planted = row["planted"]
        visible = planted - row["without_transactions"]
        row["recall"] = _ratio(row["flagged"], planted) if row["suspicious"] else None
        row["recall_on_observable"] = _ratio(row["flagged"], visible) if row["suspicious"] else None
        row["false_positive_rate"] = None if row["suspicious"] else _ratio(row["flagged"], planted)
        row["note"] = ("planted suspicious role" if row["suspicious"]
                       else "normal role: flagged count is false positives")
        out[pattern] = row
    return out


def _ground_truth_summary(labels, records, suspicious, unobservable):
    scenarios = defaultdict(int)
    patterns = defaultdict(int)
    for info in labels.values():
        scenarios[info["scenario"]] += 1
        patterns[info["pattern"]] += 1
    return {
        "source": "evaluation_labels table (generator output)",
        "accounts": len(labels),
        "suspicious_accounts": len(suspicious),
        "normal_accounts": len(labels) - len(suspicious),
        "suspicious_transactions": len(suspicious_transactions(records, suspicious)),
        "suspicious_without_transactions": len(set(suspicious) & set(unobservable)),
        "truth_networks": len(truth_networks(records, suspicious, config.EVALUATION["truth_network_min_accounts"])),
        "by_scenario": dict(sorted(scenarios.items())),
        "by_pattern": dict(sorted(patterns.items())),
    }


def _detection_summary(detection):
    return {
        "source": "detector output (engine/), no labels used",
        "accounts_flagged": len(detection["flagged_account_ids"]),
        "findings_reported": detection["summary"]["findings_reported"],
        "findings_held_back": detection["summary"]["findings_held_back"],
        "findings_by_pattern": detection["summary"]["findings_by_pattern"],
        "networks": detection["summary"]["networks"],
        "transactions_analysed": detection["summary"]["transactions_analysed"],
    }


def _account_block(universe, predicted, truth, unobservable):
    """Account metrics, plus recall over planted accounts that have at least one transaction.

    A planted account with no completed transactions cannot be seen by any rule, so it
    lowers the ceiling for recall. Both numbers are shown.
    """
    block = classification_metrics(predicted, truth, universe)
    hidden = set(truth) & set(unobservable)
    visible = set(truth) - hidden
    block["unobservable_positive"] = len(hidden)
    block["observable_positive"] = len(visible)
    block["recall_on_observable"] = _ratio(len(set(predicted) & visible), len(visible))
    return block


def _txn_block(universe, predicted, truth):
    return classification_metrics(predicted, truth, universe)


def _network_block(detection, records, suspicious, universe):
    min_accounts = config.EVALUATION["truth_network_min_accounts"]
    truth_groups = truth_networks(records, suspicious, min_accounts)
    truth_accounts = {a for g in truth_groups for a in g}
    detected = detection["networks"]
    predicted_accounts = {a for n in detected for a in n["involved_accounts"]}

    correct = 0
    for n in detected:
        members = n["involved_accounts"]
        if members and sum(1 for a in members if a in suspicious) * 2 >= len(members):
            correct += 1
    found = 0
    for group in truth_groups:
        covered = sum(1 for a in group if a in predicted_accounts)
        if covered * 2 >= len(group):
            found += 1
    return {
        "truth_groups": len(truth_groups),
        "detected_networks": len(detected),
        "correct_detected_networks": correct,
        "truth_groups_found": found,
        "network_precision": _ratio(correct, len(detected)),
        "network_recall": _ratio(found, len(truth_groups)),
        "rule": "A detected network is correct if at least half its accounts are planted suspicious. "
                "A truth group is found if at least half its accounts appear in a detected network.",
        "account_level": classification_metrics(predicted_accounts, truth_accounts, universe),
    }


def _ratio(numerator, denominator):
    return None if denominator == 0 else round(numerator / denominator, 4)


def _risk_block(universe, suspicious, scores, levels, risk):
    all_scores = {a: scores.get(a, 0.0) for a in universe}
    sus_scores = [all_scores[a] for a in universe if a in suspicious]
    normal_scores = [all_scores[a] for a in universe if a not in suspicious]
    crosstab = {lvl: {"suspicious": 0, "normal": 0} for lvl in LEVELS}
    for a in universe:
        lvl = levels.get(a, "low")
        crosstab[lvl]["suspicious" if a in suspicious else "normal"] += 1
    return {
        "score_edges": SCORE_EDGES,
        "histogram_suspicious": histogram(sus_scores, SCORE_EDGES),
        "histogram_normal": histogram(normal_scores, SCORE_EDGES),
        "level_crosstab": crosstab,
        "level_counts": {lvl: risk["summary"]["levels"][lvl] for lvl in LEVELS},
        "cutoff_curve": score_cutoff_curve(all_scores, suspicious, universe,
                                           config.EVALUATION["risk_cutoffs"]),
        "note": ("Unflagged accounts have score 0. A cut-off is the minimum score to be predicted "
                 "positive, so the curve shows the trade-off for each cut-off."),
    }


# ----------------------------------------------------------------------
# Errors with explanations
# ----------------------------------------------------------------------
def _errors(labels, detection, records, profiles, universe, suspicious, txn_truth, tx_universe, txn_pred):
    findings = detection["findings"]
    held = detection["held_back"]
    tx_count = defaultdict(int)
    for t in records:
        tx_count[t.sender] += 1
        if t.receiver != t.sender:
            tx_count[t.receiver] += 1

    out = {"account": [], "transaction": []}
    flagged = set(detection["flagged_account_ids"])

    def finding_ids_for(account, pattern=None):
        return sorted(f["finding_id"] for f in findings
                      if account in f["flagged_accounts"] and (pattern is None or f["pattern_type"] == pattern))

    def held_ids_for(account, pattern=None):
        return sorted(f["finding_id"] for f in held
                      if account in f["flagged_accounts"] and (pattern is None or f["pattern_type"] == pattern))

    for account in sorted(universe):
        info = labels[account]
        truth_overall = account in suspicious
        pred_overall = account in flagged
        if pred_overall and not truth_overall:
            out["account"].append(_fp_entry("overall", account, info, profiles, finding_ids_for(account)))
        if truth_overall and not pred_overall:
            out["account"].append(_fn_entry("overall", account, info, held_ids_for(account),
                                            tx_count[account]))

    for rule in PATTERN_ORDER:
        truth = rule_truth(labels, rule)
        pred = _rule_accounts(findings, rule)
        for account in sorted(universe):
            info = labels[account]
            if account in pred and account not in truth:
                out["account"].append(_fp_entry(rule, account, info, profiles, finding_ids_for(account, rule)))
            if account in truth and account not in pred:
                out["account"].append(_fn_entry(rule, account, info, held_ids_for(account, rule),
                                                tx_count[account]))

    by_id = {t.txn_id: t for t in records}
    for txn in sorted(txn_pred - txn_truth):
        t = by_id[txn]
        out["transaction"].append({
            "kind": "false_positive", "transaction_id": txn, "sender": t.sender, "receiver": t.receiver,
            "amount": round(t.amount, 2),
            "explanation": ("Included in a reported finding, but not both parties are planted suspicious "
                            f"accounts (sender: {labels[t.sender]['pattern']}, receiver: "
                            f"{labels[t.receiver]['pattern']})."),
        })
    for txn in sorted(txn_truth - txn_pred):
        t = by_id[txn]
        out["transaction"].append({
            "kind": "false_negative", "transaction_id": txn, "sender": t.sender, "receiver": t.receiver,
            "amount": round(t.amount, 2),
            "explanation": "Both parties are planted suspicious, but no reported finding includes this transaction.",
        })
    # Overall entries (rule == "overall") match the account confusion matrix exactly.
    # Per-rule entries are listed too, so a missed account can appear once overall and once per rule.
    overall = [e for e in out["account"] if e["rule"] == "overall"]
    per_rule = {}
    for rule in PATTERN_ORDER:
        mine = [e for e in out["account"] if e["rule"] == rule]
        per_rule[rule] = {"false_positive": sum(1 for e in mine if e["kind"] == "false_positive"),
                          "false_negative": sum(1 for e in mine if e["kind"] == "false_negative")}
    return {
        "account_false_positive_count": sum(1 for e in overall if e["kind"] == "false_positive"),
        "account_false_negative_count": sum(1 for e in overall if e["kind"] == "false_negative"),
        "per_rule_counts": per_rule,
        "transaction_false_positive_count": sum(1 for e in out["transaction"] if e["kind"] == "false_positive"),
        "transaction_false_negative_count": sum(1 for e in out["transaction"] if e["kind"] == "false_negative"),
        "account": out["account"],
        "transaction": out["transaction"],
    }


def _fp_entry(rule, account, info, profiles, finding_ids):
    profile = profiles.get(account, {})
    titles = (PATTERN_TITLES[rule] if rule in PATTERN_TITLES else "any rule")
    return {
        "kind": "false_positive", "rule": rule, "account_id": account,
        "scenario": info["scenario"], "pattern": info["pattern"],
        "score": profile.get("score", 0.0), "level": profile.get("level", "low"),
        "finding_ids": finding_ids,
        "explanation": (f"Flagged by {titles.lower()} (findings {', '.join(finding_ids) or 'none'}), "
                        f"score {profile.get('score', 0.0):.1f} ({profile.get('level', 'low')}). "
                        f"Planted as '{info['pattern']}' in scenario '{info['scenario']}', which is not "
                        f"suspicious for this rule."),
    }


def _fn_entry(rule, account, info, held_ids, tx_total):
    if held_ids:
        reason = (f"Its evidence was held back by the merchant guard ({', '.join(held_ids)}), "
                  f"so it was not reported.")
    elif tx_total == 0:
        reason = "It has no completed transactions, so no rule can see it."
    else:
        reason = ("No reported finding flags it. Its activity did not meet this rule's thresholds, "
                  "or its role did not match the shape the rule looks for.")
    return {
        "kind": "false_negative", "rule": rule, "account_id": account,
        "scenario": info["scenario"], "pattern": info["pattern"],
        "score": 0.0, "level": "low", "held_back_finding_ids": held_ids,
        "transaction_count": tx_total,
        "explanation": (f"Planted as '{info['pattern']}' in scenario '{info['scenario']}', "
                        f"but not flagged by {'any rule' if rule == 'overall' else PATTERN_TITLES[rule].lower()}. "
                        + reason),
    }


# ----------------------------------------------------------------------
# Experiments and sweeps (controlled, on copies of the settings)
# ----------------------------------------------------------------------
def _experiments(graph, labels, universe, suspicious, tx_universe):
    rows = []
    for exp in config.EVALUATION["experiments"]:
        det, records = _detect(graph, exp["overrides"])
        rows.append(_experiment_row(exp["name"], exp["overrides"], det, records, labels, universe,
                                    suspicious, tx_universe))
    return rows


def _sweeps(graph, labels, universe, suspicious, tx_universe):
    out = []
    for sweep in config.EVALUATION["sweeps"]:
        rows = []
        for value in sweep["values"]:
            overrides = {sweep["path"]: value}
            det, records = _detect(graph, overrides)
            rows.append(_experiment_row(f"{sweep['path']} = {value}", overrides, det, records,
                                        labels, universe, suspicious, tx_universe))
        out.append({"name": sweep["name"], "path": sweep["path"], "rows": rows})
    return out


def _experiment_row(name, overrides, det, records, labels, universe, suspicious, tx_universe):
    flagged = set(det["flagged_account_ids"])
    findings = det["findings"]
    txn_pred = {t for f in findings for t in f["transaction_ids"]}
    txn_truth = suspicious_transactions(records, suspicious)
    account = classification_metrics(flagged, suspicious, universe)
    txn = classification_metrics(txn_pred, txn_truth, tx_universe)
    per_rule = {}
    for rule in PATTERN_ORDER:
        truth = rule_truth(labels, rule)
        per_rule[rule] = classification_metrics(_rule_accounts(findings, rule), truth, universe)
    return {
        "name": name,
        "overrides": overrides,
        "findings_reported": det["summary"]["findings_reported"],
        "account": _pick(account),
        "transaction": _pick(txn),
        "by_rule": {rule: _pick(m) for rule, m in per_rule.items()},
    }


def _pick(m):
    return {k: m[k] for k in ("tp", "fp", "fn", "tn", "precision", "recall", "f1", "accuracy")}
