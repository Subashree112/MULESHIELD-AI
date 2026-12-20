"""
Phase 3 integration tests: the graph engine on generated data stored in SQLite,
plus the new API endpoints and the Graph Overview page.

These tests check results against INDEPENDENT calculations made with pandas
straight from the database, so the graph code is not checking itself.

Run with:  python -m pytest -v tests/test_phase3_integration.py
"""
import json
import pathlib
import sqlite3

import pandas as pd
import pytest

import config
from analysis.graph_service import (
    get_graph_data,
    get_paths,
    get_statistics,
    get_trace,
    load_graph,
)
from analysis.graph_filters import normalize_filters
from app import create_app
from database.db import init_db
from generator.storage import save_dataset
from generator.synthetic import generate_dataset

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def stored_dataset(tmp_path_factory):
    """A 250-account dataset saved to a temporary database, built once for speed."""
    db = str(tmp_path_factory.mktemp("graph") / "graph.db")
    save_dataset(generate_dataset(target_accounts=250), db)
    return db


def read_transactions(db):
    conn = sqlite3.connect(db)
    frame = pd.read_sql_query("SELECT * FROM transactions", conn)
    conn.close()
    return frame


def read_accounts(db):
    conn = sqlite3.connect(db)
    frame = pd.read_sql_query("SELECT * FROM accounts", conn)
    conn.close()
    return frame


# ----------------------------------------------------------------------
# Graph correctness against independent pandas calculations
# ----------------------------------------------------------------------
def test_graph_has_one_edge_per_transaction(stored_dataset):
    graph, tx = load_graph(normalize_filters({}), stored_dataset)
    assert graph.number_of_edges() == len(read_transactions(stored_dataset))


def test_graph_nodes_are_exactly_the_accounts_that_transacted(stored_dataset):
    graph, _ = load_graph(normalize_filters({}), stored_dataset)
    tx = read_transactions(stored_dataset)
    used = set(tx["sender_account_id"]) | set(tx["receiver_account_id"])
    assert set(graph.nodes) == used


def test_node_money_totals_match_pandas(stored_dataset):
    graph, _ = load_graph(normalize_filters({}), stored_dataset)
    tx = read_transactions(stored_dataset)
    sent = tx.groupby("sender_account_id")["amount"].sum()
    received = tx.groupby("receiver_account_id")["amount"].sum()
    for account in graph.nodes:
        node = graph.nodes[account]
        assert node["total_sent"] == pytest.approx(round(float(sent.get(account, 0.0)), 2), abs=0.01)
        assert node["total_received"] == pytest.approx(round(float(received.get(account, 0.0)), 2), abs=0.01)
        assert node["net_flow"] == pytest.approx(node["total_received"] - node["total_sent"], abs=0.01)


def test_node_degrees_match_pandas(stored_dataset):
    graph, _ = load_graph(normalize_filters({}), stored_dataset)
    tx = read_transactions(stored_dataset)
    out_counts = tx.groupby("sender_account_id").size()
    in_counts = tx.groupby("receiver_account_id").size()
    for account in graph.nodes:
        node = graph.nodes[account]
        assert node["out_degree"] == int(out_counts.get(account, 0))
        assert node["in_degree"] == int(in_counts.get(account, 0))
        assert node["transaction_count"] == node["in_degree"] + node["out_degree"]


def test_statistics_match_pandas(stored_dataset):
    result = get_statistics({}, stored_dataset)["statistics"]
    tx = read_transactions(stored_dataset)
    assert result["transactions"] == len(tx)
    assert result["total_volume"] == pytest.approx(round(float(tx["amount"].sum()), 2), abs=0.01)
    cross = tx[tx["sender_bank_id"] != tx["receiver_bank_id"]]
    assert result["cross_bank_transactions"] == len(cross)
    assert result["cross_bank_share"] == pytest.approx(len(cross) / len(tx), abs=0.0001)


def test_component_counts_match_networkx(stored_dataset):
    import networkx as nx
    result = get_statistics({}, stored_dataset)["statistics"]
    graph, _ = load_graph(normalize_filters({}), stored_dataset)
    components = list(nx.weakly_connected_components(graph))
    assert result["weakly_connected_components"] == len(components)
    assert sum(len(c) for c in components) == result["accounts"]
    assert result["largest_component_size"] == max(len(c) for c in components)
    assert result["component_sizes"][0] == result["largest_component_size"]


def test_density_and_average_degree_ranges(stored_dataset):
    result = get_statistics({}, stored_dataset)["statistics"]
    assert 0 < result["density"] <= 1
    assert result["average_degree"] == pytest.approx(
        2 * result["transactions"] / result["accounts"], abs=0.001)


def test_statistics_are_repeatable(stored_dataset):
    first = get_statistics({}, stored_dataset)
    second = get_statistics({}, stored_dataset)
    assert first == second


# ----------------------------------------------------------------------
# Filters applied to the database
# ----------------------------------------------------------------------
def test_bank_filter_keeps_only_transactions_touching_bank(stored_dataset):
    tx = read_transactions(stored_dataset)
    bank = "BNK02"
    expected = int(((tx["sender_bank_id"] == bank) | (tx["receiver_bank_id"] == bank)).sum())
    graph, frame = load_graph(normalize_filters({"bank_id": bank}), stored_dataset)
    assert len(frame) == expected
    assert all(bank in (d["sender_bank_id"], d["receiver_bank_id"])
               for _, _, d in graph.edges(data=True))


def test_amount_filter(stored_dataset):
    tx = read_transactions(stored_dataset)
    expected = int(((tx["amount"] >= 1000) & (tx["amount"] <= 50000)).sum())
    _, frame = load_graph(normalize_filters({"min_amount": "1000", "max_amount": "50000"}),
                          stored_dataset)
    assert len(frame) == expected
    assert frame["amount"].between(1000, 50000).all()


def test_date_filter(stored_dataset):
    graph, frame = load_graph(normalize_filters({"start_date": "2026-01-10",
                                                 "end_date": "2026-01-20"}), stored_dataset)
    assert not frame.empty
    days = pd.to_datetime(frame["timestamp"]).dt.date
    assert days.min() >= pd.Timestamp("2026-01-10").date()
    assert days.max() <= pd.Timestamp("2026-01-20").date()


def test_status_filter(stored_dataset):
    _, frame = load_graph(normalize_filters({"statuses": "failed"}), stored_dataset)
    tx = read_transactions(stored_dataset)
    assert len(frame) == int((tx["status"] == "failed").sum())
    assert set(frame["status"]) <= {"failed"}


def test_account_neighbourhood_contains_the_account(stored_dataset):
    tx = read_transactions(stored_dataset)
    account = tx["sender_account_id"].iloc[0]
    _, one_hop = load_graph(normalize_filters({"account_id": account, "hops": "1"}), stored_dataset)
    _, two_hops = load_graph(normalize_filters({"account_id": account, "hops": "2"}), stored_dataset)
    assert ((one_hop["sender_account_id"] == account) | (one_hop["receiver_account_id"] == account)).all()
    assert set(one_hop["transaction_id"]) <= set(two_hops["transaction_id"])
    assert len(two_hops) >= len(one_hop)


def test_combined_filters_are_a_subset_of_bank_filter(stored_dataset):
    _, bank_only = load_graph(normalize_filters({"bank_id": "BNK01"}), stored_dataset)
    _, combined = load_graph(normalize_filters({"bank_id": "BNK01", "min_amount": "5000"}),
                             stored_dataset)
    assert set(combined["transaction_id"]) <= set(bank_only["transaction_id"])


# ----------------------------------------------------------------------
# Money tracing and paths on generated data
# ----------------------------------------------------------------------
def _busiest_sender(stored_dataset):
    tx = read_transactions(stored_dataset)
    return tx["sender_account_id"].value_counts().index[0]


def test_trace_outflow_routes_are_real_transfers(stored_dataset):
    account = _busiest_sender(stored_dataset)
    graph, _ = load_graph(normalize_filters({}), stored_dataset)
    result = get_trace({}, account, "out", 3, 0, stored_dataset)
    assert result["reached_count"] > 0
    for item in result["reached"]:
        path = item["path"]
        assert path[0] == account and path[-1] == item["account_id"]
        assert len(path) - 1 == item["hops"] <= 3
        for a, b in zip(path, path[1:]):
            assert graph.has_edge(a, b), f"route uses a transfer {a}->{b} that does not exist"


def test_trace_inflow_routes_are_real_transfers(stored_dataset):
    account = _busiest_sender(stored_dataset)
    graph, _ = load_graph(normalize_filters({}), stored_dataset)
    result = get_trace({}, account, "in", 2, 0, stored_dataset)
    for item in result["reached"]:
        for a, b in zip(item["path"], item["path"][1:]):
            assert graph.has_edge(b, a)


def test_trace_limiting_amount_never_exceeds_any_hop(stored_dataset):
    account = _busiest_sender(stored_dataset)
    result = get_trace({}, account, "out", 3, 0, stored_dataset)
    for item in result["reached"]:
        assert item["limiting_amount"] <= min(h["amount"] for h in item["hop_details"]) + 0.001


def test_paths_between_connected_accounts(stored_dataset):
    account = _busiest_sender(stored_dataset)
    result = get_trace({}, account, "out", 2, 0, stored_dataset)
    if not result["reached"]:
        pytest.skip("busiest account reaches nobody in this dataset")
    target = result["reached"][-1]["account_id"]
    found = get_paths({}, account, target, 4, 20, stored_dataset)
    assert found["route_count"] >= 1
    for route in found["routes"]:
        assert route["path"][0] == account and route["path"][-1] == target


def test_trace_unknown_account_raises(stored_dataset):
    from analysis.graph_service import AccountNotFound
    with pytest.raises(AccountNotFound):
        get_trace({}, "ACC99999", "out", 2, 0, stored_dataset)


def test_visual_payload_is_json_serialisable(stored_dataset):
    payload = get_graph_data({}, 200, stored_dataset)
    text = json.dumps(payload)          # raises if any value is not plain JSON
    assert len(text) > 1000
    assert payload["graph"]["shown_nodes"] <= 200


def test_visual_payload_truncates_large_networks(stored_dataset):
    payload = get_graph_data({}, 25, stored_dataset)["graph"]
    assert payload["truncated"] is True
    assert len(payload["nodes"]) == 25
    assert payload["total_nodes"] > 25


def test_empty_database_gives_empty_graph(tmp_path):
    db = str(tmp_path / "empty.db")
    init_db(db)
    result = get_statistics({}, db)["statistics"]
    assert result["accounts"] == 0 and result["transactions"] == 0
    assert get_graph_data({}, 50, db)["graph"]["nodes"] == []


# ----------------------------------------------------------------------
# Safety rule: the graph engine must never read the suspicious labels
# ----------------------------------------------------------------------
def test_graph_code_never_reads_evaluation_labels():
    forbidden = ("evaluation_labels", "is_suspicious")
    for path in (PROJECT_ROOT / "analysis").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        for word in forbidden:
            assert word not in text, f"{path.name} must not use {word}"


# ----------------------------------------------------------------------
# API endpoints and the Graph Overview page
# ----------------------------------------------------------------------
@pytest.fixture
def client(tmp_path):
    app = create_app(str(tmp_path / "api.db"))
    app.config["TESTING"] = True
    with app.test_client() as test_client:
        test_client.post("/api/dataset/generate", json={"size": "small"})
        yield test_client


def test_graph_page_loads(client):
    response = client.get("/graph")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Graph Overview" in html
    assert "vendor/plotly.min.js" in html
    assert "Colours show account type only" in html


def test_bundled_plotly_is_served_offline(client):
    response = client.get("/static/js/vendor/plotly.min.js")
    assert response.status_code == 200
    assert b"plotly.js" in response.get_data()[:400]


def test_api_stats_returns_statistics(client):
    body = client.get("/api/graph/stats").get_json()
    stats = body["statistics"]
    assert stats["accounts"] > 0
    assert stats["transactions"] > 0
    assert "density" in stats and "average_degree" in stats
    assert body["notice"] == config.SIMULATION_NOTICE


def test_api_stats_with_filters(client):
    body = client.get("/api/graph/stats?bank_id=BNK01&statuses=completed").get_json()
    assert body["filters"]["bank_id"] == "BNK01"
    assert body["filters"]["statuses"] == ["completed"]


def test_api_rejects_bad_filters(client):
    response = client.get("/api/graph/stats?hops=9")
    assert response.status_code == 400
    assert "hops" in response.get_json()["error"]


def test_api_data_returns_plotly_arrays(client):
    body = client.get("/api/graph/data?max_nodes=40").get_json()
    graph = body["graph"]
    assert len(graph["nodes"]) <= 40
    assert len(graph["plotly"]["nodes"]["x"]) == len(graph["nodes"])
    assert "edge" in graph["plotly"]


def test_api_data_rejects_bad_max_nodes(client):
    assert client.get("/api/graph/data?max_nodes=abc").status_code == 400


def test_api_trace_unknown_account_is_404(client):
    response = client.get("/api/graph/trace?account_id=ACC99999")
    assert response.status_code == 404


def test_api_trace_requires_account(client):
    assert client.get("/api/graph/trace").status_code == 400


def test_api_trace_returns_reached_accounts(client):
    account = client.get("/api/graph/data?max_nodes=5").get_json()["graph"]["nodes"][0]["account_id"]
    body = client.get(f"/api/graph/trace?account_id={account}&direction=out&max_hops=2").get_json()
    assert body["start_account"] == account
    assert body["max_hops"] == 2


def test_api_trace_rejects_bad_direction(client):
    account = client.get("/api/graph/data?max_nodes=5").get_json()["graph"]["nodes"][0]["account_id"]
    response = client.get(f"/api/graph/trace?account_id={account}&direction=sideways")
    assert response.status_code == 400


def test_api_paths_requires_both_accounts(client):
    assert client.get("/api/graph/paths?source=ACC00001").status_code == 400


def test_api_paths_unknown_account_is_404(client):
    response = client.get("/api/graph/paths?source=ACC99991&target=ACC99992")
    assert response.status_code == 404


def test_api_paths_returns_routes(client):
    graph = client.get("/api/graph/data?max_nodes=30").get_json()["graph"]
    edge = graph["edges"][0]  # one transfer that definitely exists
    response = client.get(f"/api/graph/paths?source={edge['source']}&target={edge['target']}")
    assert response.status_code == 200
    body = response.get_json()
    assert body["route_count"] >= 1
    assert body["routes"][0]["path"][:2] == [edge["source"], edge["target"]]


def test_api_empty_database_returns_zero_stats(tmp_path):
    app = create_app(str(tmp_path / "fresh.db"))
    app.config["TESTING"] = True
    with app.test_client() as fresh:
        body = fresh.get("/api/graph/stats").get_json()
        assert body["statistics"]["accounts"] == 0
        assert fresh.get("/api/graph/data").get_json()["graph"]["nodes"] == []
