"""Phase 5 unit tests: risk score on hand-built findings with known answers.

No generator, no database and no synthetic labels are used here. Each test states
the arithmetic it expects.
"""
import copy
from datetime import datetime, timedelta

import networkx as nx
import pytest

import config
from engine.common import Tx
from engine.risk_scoring import (
    level_for,
    score_accounts,
    unscored_profile,
    validate_risk_settings,
)

T0 = datetime(2026, 1, 10, 9, 0)
APPROX = 0.05  # tolerance: points are rounded to 2 decimals, scores to 1 decimal


def near(value):
    return pytest.approx(value, abs=APPROX)


def tx(n, sender, receiver, amount, when=T0):
    return Tx(f"T{n:04d}", sender, receiver, float(amount), when, "completed",
              "BNK01", "BNK02", "NEFT")


def finding(fid, pattern, flagged, txns, conf, uncertainty="Check the transactions."):
    return {"finding_id": fid, "pattern_type": pattern, "confidence": conf,
            "flagged_accounts": list(flagged), "account_ids": list(flagged),
            "primary_account": flagged[0], "transaction_ids": list(txns),
            "bank_ids": ["BNK01"], "evidence": {}, "reason_codes": [], "summary": "",
            "uncertainty": uncertainty, "confidence_level": "high",
            "suppressed": False, "suppression_reason": None}


def network(nid, flagged):
    return {"network_id": nid, "involved_accounts": sorted(flagged), "flagged_accounts": sorted(flagged),
            "finding_ids": [], "transaction_ids": [], "bank_ids": ["BNK01"], "patterns": [],
            "total_volume": 0.0, "confidence": 0.5, "reason_codes": [], "summary": ""}


def result(findings=(), held=(), networks=(), flagged=None):
    accounts = flagged
    if accounts is None:
        accounts = sorted({a for f in findings for a in f["flagged_accounts"]})
    return {"findings": list(findings), "held_back": list(held), "networks": list(networks),
            "flagged_account_ids": list(accounts), "parameters": copy.deepcopy(config.DETECTION)}


def graph_with(types):
    g = nx.MultiDiGraph()
    for account, kind in types.items():
        g.add_node(account, account_type=kind)
    return g


def component(profile, key):
    return next(c for c in profile["components"] if c["key"] == key)


def profile_for(profiles, account):
    return next(p for p in profiles["profiles"] if p["account_id"] == account)


# ----------------------------------------------------------------------
# Settings and level boundaries
# ----------------------------------------------------------------------
def test_default_weights_add_up_to_100():
    validate_risk_settings(config.RISK)
    assert sum(config.RISK["weights"].values()) == 100


def test_weights_that_do_not_add_up_are_rejected():
    cfg = copy.deepcopy(config.RISK)
    cfg["weights"]["funnel"] = 30
    with pytest.raises(ValueError, match="add up to 100"):
        validate_risk_settings(cfg)


def test_missing_weight_is_rejected():
    cfg = copy.deepcopy(config.RISK)
    del cfg["weights"]["repetition"]
    cfg["weights"]["funnel"] += 10
    with pytest.raises(ValueError, match="missing"):
        validate_risk_settings(cfg)


def test_level_boundaries_are_exact():
    minimums = config.RISK["level_minimums"]
    assert level_for(0, minimums) == "low"
    assert level_for(24.9, minimums) == "low"
    assert level_for(25, minimums) == "medium"
    assert level_for(49.9, minimums) == "medium"
    assert level_for(50, minimums) == "high"
    assert level_for(74.9, minimums) == "high"
    assert level_for(75, minimums) == "critical"
    assert level_for(100, minimums) == "critical"


def test_level_thresholds_must_increase():
    cfg = copy.deepcopy(config.RISK)
    cfg["level_minimums"]["high"] = 20
    with pytest.raises(ValueError, match="increase"):
        validate_risk_settings(cfg)


# ----------------------------------------------------------------------
# Points and explanation
# ----------------------------------------------------------------------
def test_single_funnel_scores_exactly_as_worked_out():
    # A receives 1000 in one transaction. That is all of its money, so the money-flow share is 1.
    # Funnel: 20 * 0.95 / 0.95 = 20. Money flow: 10. Volume: 5 * log10(1001) / log10(1000001) = 2.50.
    records = [tx(1, "SRC", "A", 1000)]
    f = finding("F-0001", "funnel", ["A"], ["T0001"], 0.95)
    out = score_accounts(result([f]), records, graph_with({"A": "individual", "SRC": "individual"}))
    p = profile_for(out, "A")
    assert component(p, "funnel")["points"] == near(20.0)
    assert component(p, "money_flow")["points"] == near(10.0)
    assert component(p, "volume")["points"] == near(2.50)
    assert p["score"] == near(32.5)
    assert p["level"] == "medium"


def test_only_flagged_accounts_are_scored():
    records = [tx(1, "SRC", "A", 1000)]
    f = finding("F-0001", "funnel", ["A"], ["T0001"], 0.95)
    out = score_accounts(result([f]), records, graph_with({"A": "individual", "SRC": "individual"}))
    assert [p["account_id"] for p in out["profiles"]] == ["A"]


def test_strongest_finding_of_a_type_is_the_only_one_that_scores():
    # Two funnel findings with different transactions. Only the stronger one earns funnel points.
    records = [tx(1, "S1", "A", 1000), tx(2, "S2", "A", 1000)]
    f1 = finding("F-0001", "funnel", ["A"], ["T0001"], 0.90)
    f2 = finding("F-0002", "funnel", ["A"], ["T0002"], 0.50)
    out = score_accounts(result([f1, f2]), records, graph_with({"A": "individual"}))
    p = profile_for(out, "A")
    assert component(p, "funnel")["points"] == near(20 * 0.90 / 0.95)
    # The second finding adds one repeat: 10 * 1 / 3.
    assert component(p, "repetition")["points"] == near(10 / 3)
    assert p["rule_breakdown"]["funnel"]["best_effective_confidence"] == near(0.9)


def test_finding_that_repeats_known_transactions_adds_no_points():
    records = [tx(1, "S1", "A", 1000), tx(2, "S2", "A", 1000)]
    f1 = finding("F-0001", "funnel", ["A"], ["T0001", "T0002"], 0.90)
    f2 = finding("F-0002", "pass_through", ["A"], ["T0001", "T0002"], 0.80)
    out = score_accounts(result([f1, f2]), records, graph_with({"A": "individual"}))
    p = profile_for(out, "A")
    assert p["repeated_finding_ids"] == ["F-0002"]
    assert component(p, "pass_through")["points"] == near(0.0)
    assert component(p, "repetition")["points"] == near(0.0)


def test_partly_repeated_finding_is_scaled_by_its_new_share():
    records = [tx(1, "S1", "A", 1000), tx(2, "S2", "A", 1000)]
    f1 = finding("F-0001", "funnel", ["A"], ["T0001"], 0.90)
    f2 = finding("F-0002", "pass_through", ["A"], ["T0001", "T0002"], 0.80)
    out = score_accounts(result([f1, f2]), records, graph_with({"A": "individual"}))
    p = profile_for(out, "A")
    counted = {c["finding_id"]: c for c in p["counted_findings"]}
    assert counted["F-0002"]["new_transaction_ids"] == ["T0002"]
    assert counted["F-0002"]["overlap_transaction_ids"] == ["T0001"]
    # 0.80 * 1 of 2 new transactions = 0.40, which is below the pass-through cap of 0.95, so it scores 20 * 0.40 / 0.95.
    assert component(p, "pass_through")["points"] == near(20 * 0.40 / 0.95)


def test_held_back_findings_are_listed_but_never_scored():
    records = [tx(1, "S1", "A", 1000), tx(2, "S2", "A", 1000)]
    reported = finding("F-0001", "pass_through", ["A"], ["T0001"], 0.90)
    held = finding("F-0002", "funnel", ["A"], ["T0002"], 0.95)
    out = score_accounts(result([reported], held=[held]), records, graph_with({"A": "individual"}))
    p = profile_for(out, "A")
    assert component(p, "funnel")["points"] == near(0.0)
    assert p["held_back_finding_ids"] == ["F-0002"]
    assert any(line.startswith("Not counted") for line in p["explanation"])
    assert p["flagged_volume"] == near(1000)


def test_network_points_scale_with_other_flagged_accounts():
    records = [tx(1, "SRC", "A", 1000)]
    f = finding("F-0001", "funnel", ["A"], ["T0001"], 0.95)
    two = score_accounts(result([f], networks=[network("N-0001", ["A", "B", "C"])]),
                         records, graph_with({"A": "individual"}))
    assert component(profile_for(two, "A"), "network")["points"] == near(4.0)
    five = score_accounts(
        result([f], networks=[network("N-0001", ["A", "B", "C", "D", "E", "F"])]),
        records, graph_with({"A": "individual"}))
    assert component(profile_for(five, "A"), "network")["points"] == near(10.0)


def test_money_share_never_exceeds_the_account_total():
    # Circular loop: A is party to 2 of the 3 loop transactions. T0002 (B to C) does not involve A.
    records = [tx(1, "A", "B", 1000), tx(2, "B", "C", 1000), tx(3, "C", "A", 1000)]
    f = finding("F-0001", "circular_flow", ["A", "B", "C"], ["T0001", "T0002", "T0003"], 0.9)
    out = score_accounts(result([f]), records, graph_with({"A": "individual", "B": "individual", "C": "individual"}))
    p = profile_for(out, "A")
    assert p["flagged_volume"] == near(2000)
    assert p["total_volume"] == near(2000)
    assert component(p, "money_flow")["points"] <= component(p, "money_flow")["max_points"]
    assert component(p, "money_flow")["points"] == near(10.0)


def test_volume_points_saturate_at_the_configured_amount():
    records = [tx(1, "SRC", "A", 1000)]
    f = finding("F-0001", "funnel", ["A"], ["T0001"], 0.95)
    cfg = copy.deepcopy(config.RISK)
    cfg["volume_saturation_inr"] = 1000
    out = score_accounts(result([f]), records, graph_with({"A": "individual"}), cfg)
    assert component(profile_for(out, "A"), "volume")["points"] == near(5.0)


def test_components_add_up_to_the_raw_score_and_explanation_matches():
    records = [tx(1, "S1", "A", 1000), tx(2, "S2", "A", 1000)]
    f1 = finding("F-0001", "funnel", ["A"], ["T0001"], 0.90)
    f2 = finding("F-0002", "pass_through", ["A"], ["T0002"], 0.80)
    out = score_accounts(result([f1, f2]), records, graph_with({"A": "individual"}))
    p = profile_for(out, "A")
    assert sum(c["points"] for c in p["components"]) == near(p["raw_score"])
    assert p["score"] == near(p["raw_score"])
    assert p["explanation"][-1].startswith(f"Total before adjustments: {p['raw_score']:.1f}")
    assert f"Final score: {p['score']:.1f}" in p["explanation"][-1]
    assert len(p["explanation"]) == len(p["components"]) + 1


def test_every_component_is_within_its_maximum():
    records = [tx(1, "S1", "A", 50000), tx(2, "S2", "A", 50000)]
    f1 = finding("F-0001", "funnel", ["A"], ["T0001"], 0.95)
    f2 = finding("F-0002", "pass_through", ["A"], ["T0002"], 0.95)
    out = score_accounts(result([f1, f2], networks=[network("N-0001", ["A", "B", "C", "D", "E", "F"])]),
                         records, graph_with({"A": "individual"}))
    for c in profile_for(out, "A")["components"]:
        assert 0 <= c["points"] <= c["max_points"]
    assert profile_for(out, "A")["score"] <= 100


# ----------------------------------------------------------------------
# Merchant cap and Critical corroboration
# ----------------------------------------------------------------------
def merchant_records(amount_flagged=10000):
    """21 customers pay merchant M on 21 different days. Four of the payments are large."""
    records = []
    for i in range(21):
        amount = amount_flagged if i < 4 else 100
        records.append(tx(i + 1, f"C{i:02d}", "M", amount, T0 + timedelta(days=i)))
    return records


def merchant_findings(pattern_first="funnel", conf=0.95):
    flagged = ["M"]
    return [finding("F-0001", pattern_first, flagged, ["T0001"], conf),
            finding("F-0002", "funnel", flagged, ["T0002"], 0.95),
            finding("F-0003", "funnel", flagged, ["T0003"], 0.95),
            finding("F-0004", "funnel", flagged, ["T0004"], 0.95)]


def merchant_network():
    return network("N-0001", ["M", "X1", "X2", "X3", "X4", "X5"])


def test_busy_merchant_with_funnel_only_is_capped_below_high():
    out = score_accounts(result(merchant_findings(), networks=[merchant_network()]),
                         merchant_records(), graph_with({"M": "merchant"}))
    p = profile_for(out, "M")
    assert p["is_merchant_profile"] is True
    assert p["adjustments"][0]["type"] == "merchant_cap"
    assert p["score"] == config.RISK["merchant_score_cap"]
    assert p["level"] == "medium"
    assert p["raw_score"] > config.RISK["merchant_score_cap"]


def test_same_activity_on_an_individual_is_not_capped():
    out = score_accounts(result(merchant_findings(), networks=[merchant_network()]),
                         merchant_records(), graph_with({"M": "individual"}))
    p = profile_for(out, "M")
    assert p["is_merchant_profile"] is False
    assert p["adjustments"] == []
    assert p["score"] == near(p["raw_score"])
    assert p["level"] == "high"


def test_merchant_with_strong_pass_through_evidence_is_not_capped():
    findings = merchant_findings()
    findings[0] = finding("F-0001", "pass_through", ["M"], ["T0001"], 0.90)
    out = score_accounts(result(findings, networks=[merchant_network()]),
                         merchant_records(), graph_with({"M": "merchant"}))
    p = profile_for(out, "M")
    assert p["adjustments"] == []
    assert p["score"] > config.RISK["merchant_score_cap"]


def test_critical_needs_two_separate_findings():
    cfg = copy.deepcopy(config.RISK)
    cfg["level_minimums"] = {"low": 0, "medium": 10, "high": 20, "critical": 30}
    records = [tx(1, "S1", "A", 1000), tx(2, "S2", "A", 1000)]
    single = finding("F-0001", "funnel", ["A"], ["T0001"], 0.95)
    out = score_accounts(result([single]), records, graph_with({"A": "individual"}), cfg)
    p = profile_for(out, "A")
    assert p["raw_score"] >= 30
    assert p["score"] == near(29.9)
    assert p["level"] == "high"
    assert p["adjustments"][0]["type"] == "critical_needs_corroboration"

    pair = [finding("F-0001", "funnel", ["A"], ["T0001"], 0.95),
            finding("F-0002", "pass_through", ["A"], ["T0002"], 0.90)]
    out2 = score_accounts(result(pair), records, graph_with({"A": "individual"}), cfg)
    p2 = profile_for(out2, "A")
    assert p2["adjustments"] == []
    assert p2["level"] == "critical"


def test_critical_is_not_reachable_with_default_weights_from_one_rule():
    # With the default weights, one rule can give at most 25 points, plus context.
    # That cannot reach the Critical level on its own.
    records = [tx(1, "S1", "A", 10000000)]
    f = finding("F-0001", "circular_flow", ["A"], ["T0001"], 0.95)
    out = score_accounts(result([f], networks=[network("N-0001", ["A", "B", "C", "D", "E", "F"])]),
                         records, graph_with({"A": "individual"}))
    p = profile_for(out, "A")
    assert p["level"] != "critical"
    assert p["score"] < config.RISK["level_minimums"]["critical"]


# ----------------------------------------------------------------------
# Ranking, determinism, edge cases
# ----------------------------------------------------------------------
def test_ranking_is_highest_first_with_account_id_as_tie_break():
    records = [tx(1, "S1", "B", 1000), tx(2, "S2", "A", 1000)]
    f_b = finding("F-0001", "funnel", ["B"], ["T0001"], 0.95)
    f_a = finding("F-0002", "funnel", ["A"], ["T0002"], 0.95)
    out = score_accounts(result([f_b, f_a]), records, graph_with({"A": "individual", "B": "individual"}))
    assert [p["account_id"] for p in out["profiles"]] == ["A", "B"]
    assert [p["rank"] for p in out["profiles"]] == [1, 2]


def test_scores_are_deterministic_and_independent_of_finding_order():
    records = [tx(1, "S1", "A", 1000), tx(2, "S2", "A", 1000)]
    f1 = finding("F-0001", "funnel", ["A"], ["T0001"], 0.90)
    f2 = finding("F-0002", "pass_through", ["A"], ["T0002"], 0.80)
    g = graph_with({"A": "individual"})
    first = score_accounts(result([f1, f2]), records, g)
    second = score_accounts(result([f2, f1]), records, g)
    again = score_accounts(result([f1, f2]), records, g)
    assert first["profiles"] == second["profiles"] == again["profiles"]


def test_empty_detection_gives_an_empty_risk_result():
    out = score_accounts(result(), [], graph_with({}))
    assert out["profiles"] == []
    assert out["summary"]["accounts_scored"] == 0
    assert out["summary"]["levels"] == {"low": 0, "medium": 0, "high": 0, "critical": 0}
    assert out["summary"]["highest_score"] == 0.0


def test_changing_a_weight_changes_the_score_and_the_breakdown():
    records = [tx(1, "SRC", "A", 1000)]
    f = finding("F-0001", "funnel", ["A"], ["T0001"], 0.95)
    cfg = copy.deepcopy(config.RISK)
    cfg["weights"]["funnel"] = 40
    cfg["weights"]["circular_flow"] = 5
    out = score_accounts(result([f]), records, graph_with({"A": "individual"}), cfg)
    assert component(profile_for(out, "A"), "funnel")["points"] == near(40.0)
    assert out["parameters"]["weights"]["funnel"] == 40
    assert config.RISK["weights"]["funnel"] == 20  # the project setting is not changed


def test_unflagged_account_gets_a_zero_profile():
    p = unscored_profile("NOBODY", graph_with({"NOBODY": "individual"}))
    assert p["score"] == 0.0
    assert p["level"] == "low"
    assert p["components"] == []
    assert "No reported detection evidence" in p["explanation"][0]


def test_caveats_come_from_the_findings_without_duplicates():
    records = [tx(1, "S1", "A", 1000), tx(2, "S2", "A", 1000)]
    f1 = finding("F-0001", "funnel", ["A"], ["T0001"], 0.90, uncertainty="Check the funnel.")
    f2 = finding("F-0002", "pass_through", ["A"], ["T0002"], 0.80, uncertainty="Check the funnel.")
    out = score_accounts(result([f1, f2]), records, graph_with({"A": "individual"}))
    assert profile_for(out, "A")["caveats"] == ["Check the funnel."]
