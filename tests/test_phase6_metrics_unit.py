"""Phase 6 unit tests: metric functions, ground-truth helpers, overrides and exports.

All inputs are hand-built, so the expected values can be checked by hand.
No database and no generator are used here.
"""
import copy
from datetime import datetime

import pytest

import config
from engine.common import Tx
from evaluation import exports
from evaluation.evaluate import _fn_entry, _fp_entry, apply_overrides
from evaluation.ground_truth import (
    rule_truth,
    suspicious_accounts,
    suspicious_transactions,
    transactions_within,
    truth_networks,
)
from evaluation.metrics import classification_metrics, histogram, score_cutoff_curve
from evaluation.service import filter_errors

T0 = datetime(2026, 1, 10, 9, 0)


def tx(n, sender, receiver, amount=1000.0):
    return Tx(f"T{n:04d}", sender, receiver, float(amount), T0, "completed", "BNK01", "BNK02", "NEFT")


# ----------------------------------------------------------------------
# Classification metrics
# ----------------------------------------------------------------------
def test_perfect_detection_scores_1_everywhere():
    m = classification_metrics({"a", "b"}, {"a", "b"}, {"a", "b", "c"})
    assert (m["tp"], m["fp"], m["fn"], m["tn"]) == (2, 0, 0, 1)
    assert m["precision"] == m["recall"] == m["f1"] == 1.0
    assert m["accuracy"] == 1.0
    assert m["undefined"] == {}


def test_counts_add_up_to_the_universe():
    universe = set("abcdefghij")
    m = classification_metrics({"a", "b", "c"}, {"b", "c", "d", "e"}, universe)
    assert m["tp"] + m["fp"] + m["fn"] + m["tn"] == m["total"] == 10
    assert (m["tp"], m["fp"], m["fn"], m["tn"]) == (2, 1, 2, 5)


def test_precision_recall_f1_and_accuracy_match_hand_calculation():
    # TP=2, FP=1, FN=2, TN=5
    m = classification_metrics({"a", "b", "c"}, {"b", "c", "d", "e"}, set("abcdefghij"))
    assert m["precision"] == pytest.approx(2 / 3, abs=1e-4)
    assert m["recall"] == pytest.approx(2 / 4, abs=1e-4)
    p, r = 2 / 3, 1 / 2
    assert m["f1"] == pytest.approx(2 * p * r / (p + r), abs=1e-4)
    assert m["accuracy"] == pytest.approx(7 / 10, abs=1e-4)
    assert m["specificity"] == pytest.approx(5 / 6, abs=1e-4)


def test_nothing_predicted_leaves_precision_undefined_not_zero():
    m = classification_metrics(set(), {"a"}, {"a", "b"})
    assert m["precision"] is None
    assert "precision" in m["undefined"]
    assert m["recall"] == 0.0
    assert m["f1"] is None
    assert "f1" in m["undefined"]


def test_no_true_positives_leaves_recall_undefined():
    m = classification_metrics({"a"}, set(), {"a", "b"})
    assert m["recall"] is None
    assert "recall" in m["undefined"]
    assert m["precision"] == 0.0


def test_precision_and_recall_both_zero_gives_f1_zero_not_undefined():
    m = classification_metrics({"a"}, {"b"}, {"a", "b"})
    assert m["precision"] == 0.0
    assert m["recall"] == 0.0
    assert m["f1"] == 0.0


def test_empty_universe_leaves_accuracy_undefined():
    m = classification_metrics(set(), set(), set())
    assert m["accuracy"] is None
    assert "accuracy" in m["undefined"]
    assert m["total"] == 0


def test_predicting_an_item_outside_the_universe_is_an_error():
    with pytest.raises(ValueError, match="outside the evaluated universe"):
        classification_metrics({"zzz"}, set(), {"a"})


def test_truth_outside_the_universe_is_an_error():
    with pytest.raises(ValueError, match="outside the evaluated universe"):
        classification_metrics(set(), {"zzz"}, {"a"})


def test_metrics_are_rounded_to_four_places():
    m = classification_metrics({"a", "b", "c"}, {"a"}, set("abcdefg"))
    assert m["precision"] == round(1 / 3, 4)


def test_inputs_are_not_modified():
    predicted, actual = {"a"}, {"a", "b"}
    classification_metrics(predicted, actual, {"a", "b", "c"})
    assert predicted == {"a"} and actual == {"a", "b"}


# ----------------------------------------------------------------------
# Score cut-offs and histograms
# ----------------------------------------------------------------------
def test_cutoff_zero_predicts_every_account_positive():
    universe = {"a", "b", "c"}
    curve = score_cutoff_curve({}, {"a"}, universe, [0])
    assert curve[0]["predicted_positive"] == 3


def test_higher_cutoffs_never_predict_more_accounts():
    universe = {"a", "b", "c", "d"}
    scores = {"a": 90, "b": 60, "c": 30, "d": 0}
    curve = score_cutoff_curve(scores, {"a", "b"}, universe, [0, 25, 50, 75, 100])
    predicted = [row["predicted_positive"] for row in curve]
    assert predicted == sorted(predicted, reverse=True)
    assert [row["cutoff"] for row in curve] == [0, 25, 50, 75, 100]


def test_missing_scores_count_as_zero():
    curve = score_cutoff_curve({"a": 50}, {"a"}, {"a", "b"}, [10])
    assert curve[0]["predicted_positive"] == 1


def test_cutoff_is_inclusive():
    curve = score_cutoff_curve({"a": 25}, {"a"}, {"a"}, [25])
    assert curve[0]["tp"] == 1


def test_histogram_bins_and_last_bin_includes_its_upper_edge():
    assert histogram([0, 9.9, 10, 50, 100], [0, 10, 50, 100]) == [2, 1, 2]


def test_histogram_ignores_values_outside_the_edges():
    assert histogram([-1, 150], [0, 10, 100]) == [0, 0]


def test_histogram_of_nothing_is_all_zero():
    assert histogram([], [0, 10, 20]) == [0, 0]


# ----------------------------------------------------------------------
# Ground-truth helpers
# ----------------------------------------------------------------------
LABELS = {
    "C1": {"scenario": "s", "pattern": "funnel_collector", "is_suspicious": True},
    "M1": {"scenario": "s", "pattern": "funnel_mule", "is_suspicious": True},
    "X1": {"scenario": "s", "pattern": "passthrough_mule", "is_suspicious": True},
    "N1": {"scenario": "n", "pattern": "normal_individual", "is_suspicious": False},
    "N2": {"scenario": "n", "pattern": "legitimate_merchant", "is_suspicious": False},
}


def test_suspicious_accounts_come_from_the_flag_only():
    assert suspicious_accounts(LABELS) == {"C1", "M1", "X1"}


def test_rule_truth_follows_the_configured_mapping(monkeypatch):
    assert rule_truth(LABELS, "funnel") == {"C1", "M1"}
    assert rule_truth(LABELS, "pass_through") == {"X1"}
    assert rule_truth(LABELS, "circular_flow") == set()
    changed = copy.deepcopy(config.EVALUATION)
    changed["truth_map"]["funnel"] = ["funnel_collector"]
    monkeypatch.setattr(config, "EVALUATION", changed)
    assert rule_truth(LABELS, "funnel") == {"C1"}


def test_suspicious_transactions_need_both_parties_suspicious():
    records = [tx(1, "C1", "M1"), tx(2, "N1", "M1"), tx(3, "X1", "N2"), tx(4, "C1", "C1")]
    assert suspicious_transactions(records, {"C1", "M1", "X1"}) == {"T0001"}


def test_transactions_within_requires_both_parties_in_the_group():
    records = [tx(1, "C1", "M1"), tx(2, "M1", "N1")]
    assert transactions_within(records, {"C1", "M1"}) == {"T0001"}


def test_truth_networks_group_linked_suspicious_accounts():
    records = [tx(1, "A", "B"), tx(2, "B", "C"), tx(3, "X", "Y")]
    suspicious = {"A", "B", "C", "X", "Y"}
    assert truth_networks(records, suspicious, 3) == [["A", "B", "C"]]


def test_a_pair_is_not_a_network_when_three_are_required():
    records = [tx(1, "A", "B")]
    assert truth_networks(records, {"A", "B"}, 3) == []
    assert truth_networks(records, {"A", "B"}, 2) == [["A", "B"]]


def test_normal_accounts_do_not_join_a_truth_network():
    # The normal account N bridges the two suspicious accounts, so they are not linked.
    records = [tx(1, "A", "N"), tx(2, "N", "B"), tx(3, "A", "C"), tx(4, "C", "B")]
    groups = truth_networks(records, {"A", "B", "C"}, 2)
    assert groups == [["A", "B", "C"]]  # linked through C, not through N
    assert truth_networks([tx(1, "A", "N"), tx(2, "N", "B")], {"A", "B"}, 2) == []


def test_no_suspicious_accounts_means_no_truth_networks():
    assert truth_networks([tx(1, "A", "B")], set(), 2) == []


def test_truth_networks_are_sorted_and_stable():
    records = [tx(1, "Z1", "Z2"), tx(2, "Z2", "Z3"), tx(3, "A1", "A2"), tx(4, "A2", "A3")]
    suspicious = {"Z1", "Z2", "Z3", "A1", "A2", "A3"}
    assert truth_networks(records, suspicious, 3) == [["A1", "A2", "A3"], ["Z1", "Z2", "Z3"]]


# ----------------------------------------------------------------------
# Overrides for controlled experiments
# ----------------------------------------------------------------------
def test_override_sets_a_nested_value_on_the_copy_only():
    original = copy.deepcopy(config.DETECTION)
    cfg = copy.deepcopy(config.DETECTION)
    apply_overrides(cfg, {"funnel.min_sources": 9})
    assert cfg["funnel"]["min_sources"] == 9
    assert config.DETECTION == original


def test_unknown_override_path_is_rejected():
    cfg = copy.deepcopy(config.DETECTION)
    with pytest.raises(ValueError, match="unknown setting"):
        apply_overrides(cfg, {"funnel.not_a_setting": 1})
    with pytest.raises(ValueError, match="unknown setting"):
        apply_overrides(cfg, {"nothing.here": 1})


def test_no_overrides_changes_nothing():
    cfg = copy.deepcopy(config.DETECTION)
    assert apply_overrides(cfg, {}) == config.DETECTION


# ----------------------------------------------------------------------
# Error explanations and filters
# ----------------------------------------------------------------------
def test_false_positive_explanation_names_rule_planted_pattern_and_score():
    info = {"scenario": "normal_banking", "pattern": "legitimate_business", "is_suspicious": False}
    entry = _fp_entry("funnel", "ACC9", info, {"ACC9": {"score": 33.3, "level": "medium"}}, ["F-0007"])
    assert entry["kind"] == "false_positive"
    assert "F-0007" in entry["explanation"]
    assert "legitimate_business" in entry["explanation"]
    assert "33.3" in entry["explanation"]


def test_false_negative_explanation_for_held_back_evidence():
    info = {"scenario": "legitimate_merchant", "pattern": "funnel_mule", "is_suspicious": True}
    entry = _fn_entry("funnel", "ACC9", info, ["F-0002"], 5)
    assert "held back by the merchant guard" in entry["explanation"]
    assert entry["held_back_finding_ids"] == ["F-0002"]


def test_false_negative_explanation_for_an_account_with_no_transactions():
    info = {"scenario": "suspicious_funnel", "pattern": "funnel_mule", "is_suspicious": True}
    entry = _fn_entry("funnel", "ACC9", info, [], 0)
    assert "no completed transactions" in entry["explanation"]


def test_false_negative_explanation_for_activity_below_thresholds():
    info = {"scenario": "suspicious_funnel", "pattern": "funnel_cashout", "is_suspicious": True}
    entry = _fn_entry("overall", "ACC9", info, [], 3)
    assert "did not meet this rule's thresholds" in entry["explanation"]
    assert "not flagged by any rule" in entry["explanation"]


def _sample_report():
    return {"errors": {
        "account": [
            {"kind": "false_positive", "rule": "funnel", "account_id": "A"},
            {"kind": "false_negative", "rule": "funnel", "account_id": "B"},
            {"kind": "false_negative", "rule": "circular_flow", "account_id": "C"},
        ],
        "transaction": [{"kind": "false_positive", "rule": "overall", "transaction_id": "T1"}],
    }}


def test_filter_errors_by_scope_type_and_rule():
    report = _sample_report()
    assert len(filter_errors(report)) == 4
    assert len(filter_errors(report, kind="account")) == 3
    assert len(filter_errors(report, kind="transaction")) == 1
    assert len(filter_errors(report, error_type="false_negative")) == 2
    assert len(filter_errors(report, error_type="false_negative", rule="funnel")) == 1
    assert filter_errors(report, rule="pass_through") == []


# ----------------------------------------------------------------------
# CSV exports
# ----------------------------------------------------------------------
def test_to_csv_writes_blanks_for_none_and_keeps_column_order():
    rows = [{"a": 1, "b": None, "c": "x"}]
    text = exports.to_csv(rows, ["c", "b", "a"])
    assert text.splitlines() == ["c,b,a", "x,,1"]


def test_to_csv_ignores_unknown_keys():
    text = exports.to_csv([{"a": 1, "extra": 9}], ["a"])
    assert text.splitlines() == ["a", "1"]


def test_to_csv_with_no_rows_writes_only_the_header():
    assert exports.to_csv([], ["a", "b"]).splitlines() == ["a,b"]


def test_metric_rows_use_the_metric_columns():
    report = {
        "account_level": {"tp": 1, "fp": 0, "fn": 1, "tn": 2, "precision": 1.0, "recall": 0.5,
                          "f1": 0.6667, "accuracy": 0.75, "recall_on_observable": 0.5},
        "transaction_level": {"tp": 0, "fp": 0, "fn": 0, "tn": 0, "precision": None, "recall": None,
                              "f1": None, "accuracy": None},
        "by_rule": {"funnel": {"account_level": {"tp": 0, "fp": 0, "fn": 0, "tn": 0, "precision": None,
                                                  "recall": None, "f1": None, "accuracy": None},
                               "transaction_level": {"tp": 0, "fp": 0, "fn": 0, "tn": 0,
                                                     "precision": None, "recall": None, "f1": None,
                                                     "accuracy": None}}},
        "networks": {"account_level": {"tp": 0, "fp": 0, "fn": 0, "tn": 0, "precision": None,
                                       "recall": None, "f1": None, "accuracy": None}},
        "risk": {"cutoff_curve": [{"cutoff": 25, "tp": 1, "fp": 0, "fn": 1, "tn": 2, "precision": 1.0,
                                   "recall": 0.5, "f1": 0.6667, "accuracy": 0.75}]},
    }
    rows = exports.metric_rows(report)
    assert rows[0]["section"] == "account, overall"
    assert rows[0]["recall_on_observable"] == 0.5
    assert any(r["section"] == "risk cut-off" and r["name"] == ">= 25" for r in rows)
    text = exports.to_csv(rows, exports.METRIC_COLUMNS)
    assert text.splitlines()[0] == ",".join(exports.METRIC_COLUMNS)
