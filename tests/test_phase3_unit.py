"""
Phase 3 unit tests: graph building, statistics, filters, paths and visual data.

These tests use a SMALL hand-made network whose correct answers were worked out
by hand, so every expected value below can be checked with a calculator.

Network used throughout (amounts in INR):
  T1  A -> B  100   BNK01 -> BNK01   completed   (UPI)
  T2  A -> B   50   BNK01 -> BNK01   completed   (UPI)   same pair as T1
  T3  B -> C  120   BNK01 -> BNK02   completed   (NEFT)
  T4  C -> A   30   BNK02 -> BNK01   failed      (IMPS)
  T5  D -> E   10   BNK03 -> BNK03   completed   (CARD)  separate group

Run with:  python -m pytest -v tests/test_phase3_unit.py
"""
import math

import networkx as nx
import pandas as pd
import pytest

import config
from analysis.graph_builder import build_graph, expand_neighbourhood
from analysis.graph_filters import normalize_filters
from analysis.graph_stats import compute_statistics, to_builtin
from analysis.paths import find_paths, simple_view, trace_money
from analysis.visual_data import build_visual_data


def _tx(tid, sender, receiver, s_bank, r_bank, amount, when, channel, status):
    return {
        "transaction_id": tid, "sender_account_id": sender, "receiver_account_id": receiver,
        "sender_bank_id": s_bank, "receiver_bank_id": r_bank, "amount": amount,
        "timestamp": when, "channel": channel, "status": status,
    }


@pytest.fixture
def sample_transactions():
    return pd.DataFrame([
        _tx("T1", "A", "B", "BNK01", "BNK01", 100.0, "2026-01-01T10:00:00", "UPI", "completed"),
        _tx("T2", "A", "B", "BNK01", "BNK01", 50.0, "2026-01-02T10:00:00", "UPI", "completed"),
        _tx("T3", "B", "C", "BNK01", "BNK02", 120.0, "2026-01-03T10:00:00", "NEFT", "completed"),
        _tx("T4", "C", "A", "BNK02", "BNK01", 30.0, "2026-01-04T10:00:00", "IMPS", "failed"),
        _tx("T5", "D", "E", "BNK03", "BNK03", 10.0, "2026-01-05T10:00:00", "CARD", "completed"),
    ])


@pytest.fixture
def sample_accounts():
    rows = [
        ("A", "CUS1", "BNK01", "Northwind Savings Bank", "individual"),
        ("B", "CUS2", "BNK01", "Northwind Savings Bank", "individual"),
        ("C", "CUS3", "BNK02", "Meridian Federal Bank", "business"),
        ("D", "CUS4", "BNK03", "Harbor Trust Co-operative", "merchant"),
        ("E", "CUS5", "BNK03", "Harbor Trust Co-operative", "individual"),
    ]
    return pd.DataFrame(rows, columns=["account_id", "customer_id", "bank_id", "bank_name", "account_type"])


@pytest.fixture
def graph(sample_transactions, sample_accounts):
    return build_graph(sample_transactions, sample_accounts)


# ----------------------------------------------------------------------
# Graph structure and attributes
# ----------------------------------------------------------------------
def test_accounts_are_nodes_and_transactions_are_edges(graph):
    assert set(graph.nodes) == {"A", "B", "C", "D", "E"}
    assert graph.number_of_edges() == 5


def test_parallel_transactions_stay_separate_edges(graph):
    # A -> B has two transactions, so there are two edges with separate keys.
    assert graph.number_of_edges("A", "B") == 2
    assert graph.edges["A", "B", "T1"]["amount"] == 100.0
    assert graph.edges["A", "B", "T2"]["amount"] == 50.0


def test_edge_attributes_are_present(graph):
    edge = graph.edges["B", "C", "T3"]
    assert edge["transaction_id"] == "T3"
    assert edge["amount"] == 120.0
    assert edge["timestamp"] == "2026-01-03T10:00:00"
    assert edge["channel"] == "NEFT"
    assert edge["status"] == "completed"
    assert edge["sender_bank_id"] == "BNK01"
    assert edge["receiver_bank_id"] == "BNK02"


def test_node_attributes_for_account_a(graph):
    node = graph.nodes["A"]
    assert node["account_id"] == "A"
    assert node["bank_id"] == "BNK01"
    assert node["bank_name"] == "Northwind Savings Bank"
    assert node["account_type"] == "individual"
    assert node["transaction_count"] == 3          # T1, T2 sent; T4 received
    assert node["total_sent"] == 150.0             # 100 + 50
    assert node["total_received"] == 30.0          # T4
    assert node["net_flow"] == -120.0              # 30 - 150
    assert node["in_degree"] == 1
    assert node["out_degree"] == 2
    assert node["weighted_in_degree"] == 30.0
    assert node["weighted_out_degree"] == 150.0
    assert node["connection_count"] == 2           # neighbours B and C


def test_node_attributes_for_account_b(graph):
    node = graph.nodes["B"]
    assert node["total_received"] == 150.0         # T1 + T2
    assert node["total_sent"] == 120.0             # T3
    assert node["net_flow"] == 30.0
    assert node["in_degree"] == 2
    assert node["out_degree"] == 1


def test_counterparty_bank_count(graph):
    # A's counterparties are B (BNK01) and C (BNK02): two different banks.
    assert graph.nodes["A"]["counterparty_bank_count"] == 2
    # B's counterparties are A (BNK01) and C (BNK02): two different banks.
    assert graph.nodes["B"]["counterparty_bank_count"] == 2
    # C's counterparties are A and B, both at BNK01: one bank.
    assert graph.nodes["C"]["counterparty_bank_count"] == 1


def test_empty_input_gives_empty_graph(sample_accounts):
    empty = pd.DataFrame(columns=["transaction_id", "sender_account_id", "receiver_account_id",
                                  "sender_bank_id", "receiver_bank_id", "amount", "timestamp",
                                  "channel", "status"])
    graph = build_graph(empty, sample_accounts)
    assert graph.number_of_nodes() == 0
    assert graph.number_of_edges() == 0


# ----------------------------------------------------------------------
# Statistics
# ----------------------------------------------------------------------
def test_basic_counts_and_volume(graph, sample_transactions):
    stats = compute_statistics(graph, sample_transactions)
    assert stats["accounts"] == 5
    assert stats["transactions"] == 5
    assert stats["total_volume"] == 310.0


def test_density_counts_unique_pairs(graph, sample_transactions):
    # Unique directed pairs: A->B, B->C, C->A, D->E = 4.
    # Possible pairs with 5 accounts: 5 * 4 = 20. Density = 4 / 20 = 0.2.
    stats = compute_statistics(graph, sample_transactions)
    assert stats["density"] == pytest.approx(0.2)


def test_average_degree(graph, sample_transactions):
    # 5 transactions, each adds one in-degree and one out-degree: 2 * 5 / 5 = 2.
    stats = compute_statistics(graph, sample_transactions)
    assert stats["average_degree"] == pytest.approx(2.0)


def test_weakly_connected_components(graph, sample_transactions):
    stats = compute_statistics(graph, sample_transactions)
    assert stats["weakly_connected_components"] == 2
    assert stats["largest_component_size"] == 3
    assert stats["component_sizes"] == [3, 2]


def test_strongly_connected_components(graph, sample_transactions):
    # A, B, C form a cycle (A->B->C->A). D and E are each on their own: 1 + 1 + 1 = 3 groups.
    stats = compute_statistics(graph, sample_transactions)
    assert stats["strongly_connected_components"] == 3


def test_cross_bank_statistics(graph, sample_transactions):
    # Cross-bank: T3 (BNK01->BNK02) and T4 (BNK02->BNK01). Others stay in one bank.
    stats = compute_statistics(graph, sample_transactions)
    assert stats["cross_bank_transactions"] == 2
    assert stats["cross_bank_share"] == pytest.approx(0.4)
    assert stats["cross_bank_volume"] == pytest.approx(150.0)
    assert stats["banks_involved"] == 3


def test_bank_flow_table(graph, sample_transactions):
    stats = compute_statistics(graph, sample_transactions)
    flows = {(f["from_bank"], f["to_bank"]): f for f in stats["bank_flows"]}
    assert flows[("BNK01", "BNK01")]["transactions"] == 2
    assert flows[("BNK01", "BNK01")]["volume"] == 150.0
    assert flows[("BNK01", "BNK02")]["transactions"] == 1
    assert flows[("BNK03", "BNK03")]["volume"] == 10.0


def test_status_counts(graph, sample_transactions):
    stats = compute_statistics(graph, sample_transactions)
    assert stats["status_counts"] == {"completed": 4, "failed": 1}


def test_top_accounts_ranked_by_total_moved(graph, sample_transactions):
    stats = compute_statistics(graph, sample_transactions)
    order = [a["account_id"] for a in stats["top_accounts"]]
    # Totals moved: B 270, A 180, C 150, D 10, E 10 (D and E tie on volume)
    assert order[:3] == ["B", "A", "C"]


def test_degree_distribution(graph, sample_transactions):
    stats = compute_statistics(graph, sample_transactions)
    distribution = {row["degree"]: row["accounts"] for row in stats["degree_distribution"]}
    # Total degrees: A 3, B 3, C 2, D 1, E 1
    assert distribution == {1: 2, 2: 1, 3: 2}


def test_empty_graph_statistics_do_not_crash(sample_accounts):
    empty = pd.DataFrame(columns=["transaction_id", "sender_account_id", "receiver_account_id",
                                  "sender_bank_id", "receiver_bank_id", "amount", "timestamp",
                                  "channel", "status"])
    graph = build_graph(empty, sample_accounts)
    stats = compute_statistics(graph, empty)
    assert stats["accounts"] == 0
    assert stats["transactions"] == 0
    assert stats["density"] == 0.0
    assert stats["average_degree"] == 0.0
    assert stats["weakly_connected_components"] == 0
    assert stats["cross_bank_share"] == 0.0


def test_single_account_density_is_zero(sample_accounts):
    # One account with a transaction to itself: density needs at least 2 accounts,
    # so it is reported as 0 instead of dividing by zero.
    one = pd.DataFrame([_tx("X1", "A", "A", "BNK01", "BNK01", 5.0,
                            "2026-01-01T00:00:00", "UPI", "completed")])
    stats = compute_statistics(build_graph(one, sample_accounts), one)
    assert stats["density"] == 0.0
    assert math.isfinite(stats["average_degree"])


def test_statistics_are_plain_python_types(graph, sample_transactions):
    stats = compute_statistics(graph, sample_transactions)
    assert type(stats["total_volume"]) is float
    assert type(stats["accounts"]) is int
    assert type(stats["bank_flows"][0]["transactions"]) is int


def test_to_builtin_converts_numpy_values():
    import numpy as np
    converted = to_builtin({"a": np.int64(3), "b": [np.float64(1.5)]})
    assert type(converted["a"]) is int
    assert type(converted["b"][0]) is float


# ----------------------------------------------------------------------
# Filters
# ----------------------------------------------------------------------
def test_normalize_filters_defaults():
    filters = normalize_filters({})
    assert filters["hops"] == 1
    assert filters["bank_id"] is None
    assert filters["account_id"] is None
    assert filters["statuses"] is None


def test_normalize_filters_cleans_values():
    filters = normalize_filters({"account_id": " acc00001 ", "bank_id": "bnk01",
                                 "min_amount": "10.456", "statuses": "Completed, failed"})
    assert filters["account_id"] == "ACC00001"
    assert filters["bank_id"] == "BNK01"
    assert filters["min_amount"] == 10.46
    assert filters["statuses"] == ["completed", "failed"]


@pytest.mark.parametrize("raw, message", [
    ({"hops": "0"}, "hops must be between"),
    ({"hops": "9"}, "hops must be between"),
    ({"hops": "two"}, "hops must be a whole number"),
    ({"min_amount": "-1"}, "min_amount must be 0 or more"),
    ({"max_amount": "abc"}, "max_amount must be a number"),
    ({"min_amount": "50", "max_amount": "10"}, "cannot be greater than max_amount"),
    ({"start_date": "31/01/2026"}, "start_date must look like"),
    ({"start_date": "2026-02-01", "end_date": "2026-01-01"}, "cannot be after end_date"),
    ({"statuses": "completed,lost"}, "unknown status: lost"),
])
def test_normalize_filters_rejects_bad_values(raw, message):
    with pytest.raises(ValueError, match=message):
        normalize_filters(raw)


def test_neighbourhood_one_hop_keeps_only_edges_touching_account(sample_transactions):
    kept = expand_neighbourhood(sample_transactions, "A", 1)
    assert set(kept["transaction_id"]) == {"T1", "T2", "T4"}


def test_neighbourhood_two_hops_reaches_counterparties(sample_transactions):
    kept = expand_neighbourhood(sample_transactions, "A", 2)
    # B and C are neighbours of A, so T3 (B->C) is now included. D-E stays out.
    assert set(kept["transaction_id"]) == {"T1", "T2", "T3", "T4"}


def test_neighbourhood_of_unknown_account_is_empty(sample_transactions):
    assert expand_neighbourhood(sample_transactions, "ZZZ", 2).empty


# ----------------------------------------------------------------------
# Money tracing and paths
# ----------------------------------------------------------------------
def test_simple_view_adds_up_parallel_transactions(graph):
    view = simple_view(graph)
    assert view.number_of_edges() == 4
    assert view["A"]["B"]["total_amount"] == 150.0
    assert view["A"]["B"]["transaction_count"] == 2
    assert view["A"]["B"]["transaction_ids"] == ["T1", "T2"]


def test_trace_outflow_follows_money_forward(graph):
    result = trace_money(graph, "A", direction="out", max_hops=3)
    reached = {r["account_id"]: r for r in result["reached"]}
    assert set(reached) == {"B", "C"}           # A itself is never reported
    assert reached["B"]["hops"] == 1
    assert reached["C"]["hops"] == 2
    assert reached["C"]["path"] == ["A", "B", "C"]
    # Smallest hop on the route A->B->C: min(150, 120) = 120
    assert reached["C"]["limiting_amount"] == 120.0


def test_trace_inflow_follows_money_backward(graph):
    result = trace_money(graph, "A", direction="in", max_hops=3)
    reached = {r["account_id"]: r for r in result["reached"]}
    assert reached["C"]["hops"] == 1            # C pays A directly (T4)
    assert reached["C"]["limiting_amount"] == 30.0
    assert reached["B"]["hops"] == 2            # B pays C, which pays A
    assert reached["B"]["limiting_amount"] == 30.0


def test_trace_respects_max_hops(graph):
    result = trace_money(graph, "A", direction="out", max_hops=1)
    assert [r["account_id"] for r in result["reached"]] == ["B"]


def test_trace_minimum_amount_filter(graph):
    # Hop B->C carries 120, which is below 130, so C is not reached.
    result = trace_money(graph, "A", direction="out", max_hops=3, min_amount=130)
    assert [r["account_id"] for r in result["reached"]] == ["B"]


def test_trace_hop_details_list_transactions(graph):
    result = trace_money(graph, "A", direction="out", max_hops=1)
    hop = result["reached"][0]["hop_details"][0]
    assert hop["from_account"] == "A" and hop["to_account"] == "B"
    assert hop["amount"] == 150.0
    assert hop["transaction_ids"] == ["T1", "T2"]


def test_trace_rejects_bad_input(graph):
    with pytest.raises(ValueError):
        trace_money(graph, "A", direction="sideways")
    with pytest.raises(ValueError):
        trace_money(graph, "NOPE")


def test_trace_limits_results(graph):
    result = trace_money(graph, "A", direction="out", max_hops=3, max_results=1)
    assert result["reached_count"] == 1


def test_find_paths_between_accounts(graph):
    result = find_paths(graph, "A", "C", max_hops=2)
    routes = [r["path"] for r in result["routes"]]
    assert routes == [["A", "B", "C"]]
    assert result["routes"][0]["hops"] == 2
    assert result["routes"][0]["limiting_amount"] == 120.0


def test_find_paths_no_route_returns_empty(graph):
    result = find_paths(graph, "A", "E", max_hops=4)
    assert result["route_count"] == 0
    assert result["routes"] == []


def test_find_paths_respects_hop_limit(graph):
    # A -> B -> C needs 2 hops, so a 1-hop search finds nothing.
    assert find_paths(graph, "A", "C", max_hops=1)["route_count"] == 0


def test_find_paths_rejects_same_account_and_unknown(graph):
    with pytest.raises(ValueError):
        find_paths(graph, "A", "A")
    with pytest.raises(ValueError):
        find_paths(graph, "A", "ZZZ")


# ----------------------------------------------------------------------
# Visual data for Plotly
# ----------------------------------------------------------------------
def test_visual_data_counts(graph):
    visual = build_visual_data(graph, max_nodes=50)
    assert len(visual["nodes"]) == 5
    assert len(visual["edges"]) == 4            # one drawn edge per account pair
    assert visual["truncated"] is False


def test_visual_plotly_arrays_have_matching_lengths(graph):
    plotly = build_visual_data(graph)["plotly"]
    assert len(plotly["nodes"]["x"]) == len(plotly["nodes"]["y"]) == 5
    assert len(plotly["nodes"]["text"]) == len(plotly["nodes"]["color"]) == 5
    assert len(plotly["edge"]["x"]) == len(plotly["edge"]["y"]) == 3 * 4
    assert len(plotly["edge_midpoints"]["x"]) == 4


def test_visual_edge_separators_are_none(graph):
    x = build_visual_data(graph)["plotly"]["edge"]["x"]
    assert x[2] is None and x[5] is None


def test_visual_colours_show_type_not_risk(graph):
    nodes = {n["account_id"]: n for n in build_visual_data(graph)["nodes"]}
    assert nodes["D"]["colour"] == "#E2E8E2"   # D is a merchant in the fixture
    assert nodes["A"]["colour"] == "#75A77C"   # A is an individual


def test_visual_truncates_to_most_active_accounts(graph):
    visual = build_visual_data(graph, max_nodes=2)
    shown = {n["account_id"] for n in visual["nodes"]}
    assert visual["truncated"] is True
    assert shown == {"B", "A"}                  # B moved 270, A moved 180
    assert visual["total_nodes"] == 5


def test_visual_data_is_deterministic(graph):
    first = build_visual_data(graph)["plotly"]["nodes"]["x"]
    second = build_visual_data(graph)["plotly"]["nodes"]["x"]
    assert first == second


def test_visual_empty_graph(sample_accounts):
    empty = pd.DataFrame(columns=["transaction_id", "sender_account_id", "receiver_account_id",
                                  "sender_bank_id", "receiver_bank_id", "amount", "timestamp",
                                  "channel", "status"])
    visual = build_visual_data(build_graph(empty, sample_accounts))
    assert visual["nodes"] == [] and visual["edges"] == []
    assert visual["plotly"]["nodes"]["x"] == []


def test_networkx_multidigraph_is_used(graph):
    assert isinstance(graph, nx.MultiDiGraph)
