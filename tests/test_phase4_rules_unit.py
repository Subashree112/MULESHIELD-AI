"""Phase 4 unit tests: the three rules, merchant guard and networks on hand-built data.

Every transaction here is written by hand, so the expected result is known in advance.
None of these tests uses the generator or the synthetic labels.
"""
import copy
from datetime import datetime, timedelta

import networkx as nx
import pytest

import config
from engine.common import Tx
from engine.detector import run_detection
from engine.merchant_guard import apply_merchant_guard
from engine.networks import build_networks
from engine.rules import detect_circular_flows, detect_funnels, detect_pass_through

T0 = datetime(2026, 1, 10, 9, 0)


def settings():
    return copy.deepcopy(config.DETECTION)


def tx(n, sender, receiver, amount, when, s_bank="BNK01", r_bank="BNK02"):
    return Tx(f"TXN{n:04d}", sender, receiver, float(amount), when, "completed",
              s_bank, r_bank, "NEFT")


def empty_graph():
    return nx.MultiDiGraph()


# ----------------------------------------------------------------------
# Funnel rule
# ----------------------------------------------------------------------
def funnel_records(sources=4, destinations=1, forward_ratio=0.975, lag_hours=7):
    """`sources` senders pay 1000 each into COLL, which forwards most of it on."""
    records = []
    for i in range(sources):
        records.append(tx(i, f"SRC{i}", "COLL", 1000, T0 + timedelta(hours=i)))
    total = sources * 1000 * forward_ratio
    last_in = T0 + timedelta(hours=sources - 1)
    for j in range(destinations):
        share = round(total / destinations, 2)
        records.append(tx(100 + j, "COLL", f"DEST{j}", share,
                          last_in + timedelta(hours=lag_hours)))
    return records


def test_funnel_true_positive_is_reported_with_explanation():
    findings = detect_funnels(funnel_records(), empty_graph(), settings())
    assert len(findings) == 1
    f = findings[0]
    assert f["pattern_type"] == "funnel"
    assert f["primary_account"] == "COLL"
    assert f["flagged_accounts"] == ["COLL"]
    assert set(f["account_ids"]) == {"COLL", "SRC0", "SRC1", "SRC2", "SRC3", "DEST0"}
    assert f["evidence"]["distinct_sources"] == 4
    assert f["evidence"]["destinations"] == 1
    assert "FUNNEL_MANY_SOURCES" in f["reason_codes"]
    assert "FUNNEL_FAST_FORWARD" in f["reason_codes"]
    assert 0 < f["confidence"] <= 0.95
    assert f["uncertainty"]  # every finding says what a person should check


def test_funnel_needs_the_minimum_number_of_sources():
    assert detect_funnels(funnel_records(sources=3), empty_graph(), settings()) == []
    assert len(detect_funnels(funnel_records(sources=4), empty_graph(), settings())) == 1


def test_funnel_rejects_forwarding_to_too_many_accounts():
    records = funnel_records(sources=4, destinations=3)
    assert detect_funnels(records, empty_graph(), settings()) == []


def test_funnel_accepts_exactly_the_maximum_number_of_destinations():
    records = funnel_records(sources=4, destinations=2)
    assert len(detect_funnels(records, empty_graph(), settings())) == 1


def test_funnel_rejects_when_most_money_is_kept():
    records = funnel_records(forward_ratio=0.5)
    assert detect_funnels(records, empty_graph(), settings()) == []


def test_funnel_rejects_when_forwarding_exceeds_inflow_by_much():
    records = funnel_records(forward_ratio=1.5)
    assert detect_funnels(records, empty_graph(), settings()) == []


def test_funnel_rejects_money_held_for_days():
    records = funnel_records(lag_hours=200)
    assert detect_funnels(records, empty_graph(), settings()) == []


def test_funnel_without_any_outflow_is_not_a_funnel():
    records = [tx(i, f"SRC{i}", "COLL", 1000, T0 + timedelta(hours=i)) for i in range(5)]
    assert detect_funnels(records, empty_graph(), settings()) == []


def test_funnel_ignores_self_transfers_when_checking_outflow():
    records = funnel_records(sources=4, destinations=1)
    records.append(tx(900, "COLL", "COLL", 50000, T0 + timedelta(days=1)))
    assert len(detect_funnels(records, empty_graph(), settings())) == 1


def test_funnel_confidence_is_capped_below_certainty():
    records = funnel_records(sources=30, destinations=1, forward_ratio=1.0, lag_hours=1)
    f = detect_funnels(records, empty_graph(), settings())[0]
    assert f["confidence"] == 0.95


# ----------------------------------------------------------------------
# Rapid pass-through rule
# ----------------------------------------------------------------------
def pass_through_records(events=2, delay_minutes=10, amount=5000, ratio=1.0):
    """Account MULE receives `amount` and sends it on after `delay_minutes`, `events` times."""
    records = []
    for i in range(events):
        when = T0 + timedelta(hours=2 * i)
        records.append(tx(i * 2, f"PAYER{i}", "MULE", amount, when))
        records.append(tx(i * 2 + 1, "MULE", f"ONWARD{i}", round(amount * ratio, 2),
                          when + timedelta(minutes=delay_minutes)))
    return records


def test_pass_through_true_positive():
    findings = detect_pass_through(pass_through_records(), empty_graph(), settings())
    assert len(findings) == 1
    f = findings[0]
    assert f["primary_account"] == "MULE"
    assert f["evidence"]["events"] == 2
    assert f["evidence"]["median_delay_minutes"] == 10
    assert "PASS_THROUGH_REPEATED" in f["reason_codes"]
    assert "PASS_THROUGH_FAST_OUTFLOW" in f["reason_codes"]


def test_pass_through_needs_repeated_events():
    records = pass_through_records(events=1)
    assert detect_pass_through(records, empty_graph(), settings()) == []


def test_pass_through_rejects_slow_forwarding():
    records = pass_through_records(delay_minutes=90)
    assert detect_pass_through(records, empty_graph(), settings()) == []


def test_pass_through_ignores_small_payments():
    records = pass_through_records(amount=500)
    assert detect_pass_through(records, empty_graph(), settings()) == []


def test_pass_through_rejects_when_most_is_kept():
    records = pass_through_records(ratio=0.5)
    assert detect_pass_through(records, empty_graph(), settings()) == []


def test_pass_through_accepts_the_exact_minimum_forward_ratio():
    rule = settings()["pass_through"]
    records = pass_through_records(ratio=rule["min_forward_ratio"])
    assert len(detect_pass_through(records, empty_graph(), settings())) == 1


def test_pass_through_does_not_count_money_sent_back_to_the_sender():
    records = []
    for i in range(2):
        when = T0 + timedelta(hours=2 * i)
        records.append(tx(i * 2, "PAYER", "MULE", 5000, when))
        records.append(tx(i * 2 + 1, "MULE", "PAYER", 5000, when + timedelta(minutes=5)))
    assert detect_pass_through(records, empty_graph(), settings()) == []


# ----------------------------------------------------------------------
# Circular flow rule
# ----------------------------------------------------------------------
def loop_records(amount=30000, gap_hours=10, banks=("BNK01", "BNK02", "BNK03")):
    """A -> B -> C -> A, each hop `gap_hours` after the previous one."""
    ring = ["LOOPA", "LOOPB", "LOOPC"]
    records = []
    for hop in range(3):
        sender, receiver = ring[hop], ring[(hop + 1) % 3]
        records.append(tx(hop, sender, receiver, amount,
                          T0 + timedelta(hours=gap_hours * hop),
                          s_bank=banks[hop], r_bank=banks[(hop + 1) % 3]))
    return records


def test_circular_true_positive_across_banks():
    findings = detect_circular_flows(loop_records(), empty_graph(), settings())
    assert len(findings) == 1
    f = findings[0]
    assert f["pattern_type"] == "circular_flow"
    assert set(f["account_ids"]) == {"LOOPA", "LOOPB", "LOOPC"}
    assert f["evidence"]["loop_accounts"] == 3
    assert f["evidence"]["banks_crossed"] == 3
    assert "CIRCULAR_MULTI_BANK" in f["reason_codes"]
    assert len(f["transaction_ids"]) == 3


def test_circular_loop_inside_one_bank_is_not_reported():
    records = loop_records(banks=("BNK01", "BNK01", "BNK01"))
    assert detect_circular_flows(records, empty_graph(), settings()) == []


def test_circular_hops_below_minimum_amount_are_ignored():
    records = loop_records(amount=19999)
    assert detect_circular_flows(records, empty_graph(), settings()) == []


def test_circular_accepts_hop_gaps_within_the_limit():
    records = loop_records(gap_hours=40)  # each gap 40h (limit 72h); span 80h (limit 14 days)
    assert len(detect_circular_flows(records, empty_graph(), settings())) == 1


def test_circular_loop_is_found_when_the_search_starts_at_a_later_hop():
    """Regression: the loop used to be missed when the cycle listed its later hop first."""
    from collections import defaultdict
    from engine.rules import _find_loop_chain
    pairs = defaultdict(list)
    for t in _ordered_records():
        pairs[(t.sender, t.receiver)].append(t)
    rule = settings()["circular"]
    assert _find_loop_chain(["LOOPB", "LOOPC", "LOOPA"], pairs, rule) is not None
    assert _find_loop_chain(["LOOPC", "LOOPA", "LOOPB"], pairs, rule) is not None


def _ordered_records():
    from engine.rules import _ordered
    return _ordered(loop_records())


def test_circular_rejects_a_hop_gap_over_the_limit():
    records = loop_records(gap_hours=80)
    assert detect_circular_flows(records, empty_graph(), settings()) == []


def test_circular_rejects_a_loop_that_takes_too_long():
    records = loop_records(gap_hours=70)  # each gap 70h (allowed), span 140h (~5.8 days)
    records[-1] = tx(9, "LOOPC", "LOOPA", 30000, T0 + timedelta(days=20),
                     s_bank="BNK03", r_bank="BNK01")
    assert detect_circular_flows(records, empty_graph(), settings()) == []


def test_circular_rejects_a_loop_that_loses_too_much_money():
    records = loop_records()
    records[1] = tx(1, "LOOPB", "LOOPC", 15000, T0 + timedelta(hours=10),
                    s_bank="BNK02", r_bank="BNK03")
    # The smallest hop is 15000, below min_cycle_amount, so the loop is ignored.
    assert detect_circular_flows(records, empty_graph(), settings()) == []


def test_circular_two_account_back_and_forth_is_not_a_loop():
    records = [
        tx(1, "AAA", "BBB", 50000, T0, s_bank="BNK01", r_bank="BNK02"),
        tx(2, "BBB", "AAA", 50000, T0 + timedelta(hours=5), s_bank="BNK02", r_bank="BNK01"),
    ]
    assert detect_circular_flows(records, empty_graph(), settings()) == []


# ----------------------------------------------------------------------
# Edge cases and configuration
# ----------------------------------------------------------------------
def test_empty_input_gives_no_findings_from_any_rule():
    cfg = settings()
    assert detect_funnels([], empty_graph(), cfg) == []
    assert detect_pass_through([], empty_graph(), cfg) == []
    assert detect_circular_flows([], empty_graph(), cfg) == []


def test_empty_graph_run_returns_an_empty_but_complete_result():
    result = run_detection(empty_graph(), settings())
    assert result["findings"] == []
    assert result["held_back"] == []
    assert result["networks"] == []
    assert result["summary"]["findings_total"] == 0
    assert result["summary"]["accounts_analysed"] == 0


def test_changing_a_threshold_changes_the_result():
    cfg = settings()
    cfg["funnel"]["min_sources"] = 6
    assert detect_funnels(funnel_records(sources=4), empty_graph(), cfg) == []
    assert len(detect_funnels(funnel_records(sources=6), empty_graph(), cfg)) == 1


def test_rules_are_deterministic_for_the_same_input():
    records = funnel_records() + pass_through_records() + loop_records()
    first = detect_funnels(records, empty_graph(), settings())
    second = detect_funnels(list(reversed(records)), empty_graph(), settings())
    assert first == second


# ----------------------------------------------------------------------
# Merchant guard
# ----------------------------------------------------------------------
def guard_graph(account, account_type, counterparties, active_days):
    graph = nx.MultiDiGraph()
    graph.add_node(account, account_type=account_type)
    activity = {account: {"active_days": active_days, "counterparties": counterparties}}
    return graph, activity


def fake_finding(pattern, account, confidence):
    return {"pattern_type": pattern, "pattern_title": pattern, "primary_account": account,
            "confidence": confidence, "reason_codes": [], "suppressed": False,
            "suppression_reason": None}


def test_guard_holds_back_a_busy_merchant_funnel_even_when_strong():
    graph, activity = guard_graph("MERCH", "merchant", counterparties=40, active_days=60)
    reported, held = apply_merchant_guard([fake_finding("funnel", "MERCH", 0.95)],
                                          graph, activity, settings())
    assert reported == []
    assert len(held) == 1
    assert held[0]["suppressed"] is True
    assert "MERCHANT_PROFILE_GUARD" in held[0]["reason_codes"]
    assert "40 counterparties" in held[0]["suppression_reason"]


def test_guard_lets_strong_rapid_pass_through_on_a_merchant_through():
    graph, activity = guard_graph("MERCH", "merchant", counterparties=40, active_days=60)
    reported, held = apply_merchant_guard([fake_finding("pass_through", "MERCH", 0.9)],
                                          graph, activity, settings())
    assert len(reported) == 1 and held == []


def test_guard_holds_back_a_weak_merchant_finding_of_any_pattern():
    graph, activity = guard_graph("MERCH", "merchant", counterparties=40, active_days=60)
    reported, held = apply_merchant_guard([fake_finding("pass_through", "MERCH", 0.7)],
                                          graph, activity, settings())
    assert reported == [] and len(held) == 1


def test_guard_does_not_apply_to_individuals():
    graph, activity = guard_graph("PERSON", "individual", counterparties=40, active_days=60)
    reported, held = apply_merchant_guard([fake_finding("funnel", "PERSON", 0.9)],
                                          graph, activity, settings())
    assert len(reported) == 1 and held == []


def test_guard_needs_the_full_business_profile():
    graph, activity = guard_graph("MERCH", "merchant", counterparties=10, active_days=60)
    reported, held = apply_merchant_guard([fake_finding("funnel", "MERCH", 0.9)],
                                          graph, activity, settings())
    assert len(reported) == 1 and held == []  # too few counterparties to count as busy


def test_guard_thresholds_can_be_lowered_for_a_test():
    graph, activity = guard_graph("MERCH", "merchant", counterparties=10, active_days=60)
    cfg = settings()
    cfg["merchant_guard"]["min_counterparties"] = 5
    reported, held = apply_merchant_guard([fake_finding("funnel", "MERCH", 0.9)],
                                          graph, activity, cfg)
    assert reported == [] and len(held) == 1


def test_guard_ignores_accounts_missing_from_the_graph():
    graph = nx.MultiDiGraph()
    reported, held = apply_merchant_guard([fake_finding("funnel", "GHOST", 0.9)],
                                          graph, {}, settings())
    assert len(reported) == 1 and held == []


# ----------------------------------------------------------------------
# Networks
# ----------------------------------------------------------------------
def finding_for(accounts, txns, pattern="funnel", confidence=0.8):
    return {"finding_id": "F-" + "".join(accounts)[:6], "pattern_type": pattern,
            "primary_account": accounts[0],
            "flagged_accounts": [accounts[0]], "account_ids": list(accounts),
            "bank_ids": ["BNK01"], "transaction_ids": list(txns),
            "evidence": {}, "reason_codes": ["FUNNEL_MANY_SOURCES"],
            "confidence": confidence, "summary": "", "uncertainty": "",
            "suppressed": False, "suppression_reason": None}


def test_findings_that_share_an_account_form_one_network():
    f1 = finding_for(["A", "B", "C", "D"], ["T1", "T2"], confidence=0.6)
    f2 = finding_for(["D", "E", "F", "G"], ["T3", "T4"], confidence=0.9)
    networks = build_networks([f1, f2], [], settings())
    assert len(networks) == 1
    n = networks[0]
    assert n["involved_accounts"] == ["A", "B", "C", "D", "E", "F", "G"]
    assert n["confidence"] == 0.9
    assert "NETWORK_LINKED" in n["reason_codes"]
    assert n["network_id"] == "N-0001"


def test_unrelated_findings_form_separate_networks():
    f1 = finding_for(["A", "B", "C"], ["T1"])
    f2 = finding_for(["X", "Y", "Z"], ["T2"])
    networks = build_networks([f1, f2], [], settings())
    assert len(networks) == 2
    assert all("NETWORK_LINKED" not in n["reason_codes"] for n in networks)


def test_a_pair_of_accounts_is_too_small_to_be_a_network():
    f1 = finding_for(["A", "B"], ["T1"])
    assert build_networks([f1], [], settings()) == []


def test_networks_with_no_findings_are_not_invented():
    assert build_networks([], [], settings()) == []
