"""
Phase 7 tests: dashboard numbers, interactive graph risk filter, network and account
investigation, timeline, and the pages that show them.

Every expected value here is recalculated from the database or from the engine output,
not copied from the dashboard code, so the tests can catch a wrong number.

Run with:  python -m pytest -v tests/test_phase7_dashboard.py
"""
import pathlib
import sqlite3

import pytest

import config
from app import create_app
from database.db import get_connection
from evaluation import service as eval_service
from engine import detection_service

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
LEVEL_ORDER = {"none": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    db = str(tmp_path_factory.mktemp("phase7") / "p7.db")
    app = create_app(db)
    client = app.test_client()
    response = client.post("/api/dataset/generate", json={"accounts": 300})
    assert response.status_code == 200
    return {"db": db, "app": app, "client": client}


@pytest.fixture
def client(env):
    return env["client"]


def _db_scalar(db, sql, params=()):
    conn = get_connection(db)
    try:
        return conn.execute(sql, params).fetchone()[0]
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Dashboard
# ----------------------------------------------------------------------
def test_dashboard_counts_match_database(env, client):
    body = client.get("/api/dashboard/summary").get_json()
    assert body["generated"] is True
    cards = body["cards"]
    assert cards["total_accounts"] == _db_scalar(env["db"], "SELECT COUNT(*) FROM accounts")
    assert cards["total_transactions"] == _db_scalar(env["db"], "SELECT COUNT(*) FROM transactions")
    assert cards["total_volume"] == pytest.approx(
        _db_scalar(env["db"], "SELECT COALESCE(SUM(amount), 0) FROM transactions"), abs=0.01)


def test_dashboard_detection_and_risk_cards_match_engine(env, client):
    body = client.get("/api/dashboard/summary").get_json()
    detection = detection_service.get_detection({}, env["db"])
    assert body["cards"]["suspicious_accounts"] == detection["summary"]["flagged_accounts"]
    assert body["cards"]["suspicious_networks"] == len(detection["networks"])


def test_dashboard_flagged_volume_is_distinct_transactions(env, client):
    body = client.get("/api/dashboard/summary").get_json()
    detection = detection_service.get_detection({}, env["db"])
    ids = {t for f in detection["findings"] for t in f["transaction_ids"]}
    conn = get_connection(env["db"])
    try:
        total = 0.0
        for tid in ids:
            total += conn.execute("SELECT amount FROM transactions WHERE transaction_id = ?", (tid,)).fetchone()[0]
    finally:
        conn.close()
    assert body["cards"]["flagged_transactions"] == len(ids)
    assert body["cards"]["flagged_volume"] == pytest.approx(total, abs=0.02)


def test_dashboard_evaluation_matches_evaluation_service(env, client):
    body = client.get("/api/dashboard/summary").get_json()
    report = eval_service.get_report(env["db"], include_experiments=False)
    assert body["evaluation"]["available"] is True
    assert body["evaluation"]["precision"] == report["account_level"]["precision"]
    assert body["evaluation"]["recall"] == report["account_level"]["recall"]
    assert body["evaluation"]["f1"] == report["account_level"]["f1"]
    assert "never used to flag accounts" in body["evaluation"]["note"]


def test_dashboard_risk_distribution_sums_to_scored_accounts(client):
    body = client.get("/api/dashboard/summary").get_json()
    assert set(body["risk_distribution"]) == {"low", "medium", "high", "critical"}
    assert sum(body["risk_distribution"].values()) == body["cards"]["suspicious_accounts"]


def test_dashboard_empty_state_without_dataset(tmp_path):
    app = create_app(str(tmp_path / "empty.db"))
    body = app.test_client().get("/api/dashboard/summary").get_json()
    assert body["generated"] is False
    assert body["message"]
    assert all(v == 0 for v in body["cards"].values())
    assert body["evaluation"]["available"] is False


# ----------------------------------------------------------------------
# Graph with risk filter
# ----------------------------------------------------------------------
def test_graph_nodes_carry_risk_levels(client):
    body = client.get("/api/graph/data?max_nodes=500").get_json()
    plotly = body["graph"]["plotly"]["nodes"]
    assert len(plotly["risk_level"]) == len(plotly["x"])
    assert set(plotly["risk_level"]) <= set(LEVEL_ORDER)
    assert len(plotly["symbol"]) == len(plotly["x"]) == len(plotly["line_width"])


@pytest.mark.parametrize("minimum", ["low", "medium"])
def test_graph_min_risk_keeps_only_accounts_at_or_above(client, minimum):
    body = client.get(f"/api/graph/data?min_risk={minimum}&max_nodes=500").get_json()
    levels = body["graph"]["plotly"]["nodes"]["risk_level"]
    assert body["min_risk"] == minimum
    assert all(LEVEL_ORDER[lv] >= LEVEL_ORDER[minimum] for lv in levels)


def test_graph_min_risk_rejects_unknown_value(client):
    response = client.get("/api/graph/data?min_risk=extreme")
    assert response.status_code == 400
    assert "min_risk" in response.get_json()["error"]


def test_graph_keeps_original_response_keys(client):
    body = client.get("/api/graph/data").get_json()
    for key in ("filters", "statistics", "graph"):
        assert key in body
    assert body["statistics"]["accounts"] > 0


# ----------------------------------------------------------------------
# Ranked risk table fields
# ----------------------------------------------------------------------
def test_risk_rows_include_bank_and_transaction_count(env, client):
    rows = client.get("/api/risk/accounts?limit=5").get_json()["accounts"]
    assert rows
    for row in rows:
        assert row["bank_name"]
        assert row["transaction_count"] == _db_scalar(
            env["db"],
            "SELECT COUNT(*) FROM transactions WHERE sender_account_id = ? OR receiver_account_id = ?",
            (row["account_id"], row["account_id"]))


# ----------------------------------------------------------------------
# Network investigation
# ----------------------------------------------------------------------
def test_network_list_matches_detection(env, client):
    body = client.get("/api/investigation/networks").get_json()
    detection = detection_service.get_detection({}, env["db"])
    assert body["count"] == len(detection["networks"])
    for item in body["networks"]:
        assert item["highest_level"] in LEVEL_ORDER


def test_network_detail_only_contains_detected_items(env, client):
    networks = client.get("/api/investigation/networks").get_json()["networks"]
    assert networks, "generated dataset should contain at least one network"
    detection = detection_service.get_detection({}, env["db"])
    for item in networks:
        net = next(n for n in detection["networks"] if n["network_id"] == item["network_id"])
        detail = client.get(f"/api/investigation/networks/{item['network_id']}").get_json()
        assert {a["account_id"] for a in detail["accounts"]} == set(net["involved_accounts"])
        assert {f["finding_id"] for f in detail["evidence"]} <= set(net["finding_ids"])
        assert {t["transaction_id"] for t in detail["money_flow"]} <= set(net["transaction_ids"])
        flow_times = [t["timestamp"] for t in detail["money_flow"]]
        assert flow_times == sorted(flow_times)
        assert detail["caveats"], "every network explains its limits"


def test_network_detail_unknown_is_404(client):
    assert client.get("/api/investigation/networks/N-9999").status_code == 404


def test_account_investigation_reports_findings_and_transactions(env, client):
    account = client.get("/api/risk/accounts?limit=1").get_json()["accounts"][0]["account_id"]
    body = client.get(f"/api/investigation/accounts/{account}").get_json()
    assert body["account"]["account_id"] == account
    assert body["transactions_total"] == _db_scalar(
        env["db"],
        "SELECT COUNT(*) FROM transactions WHERE sender_account_id = ? OR receiver_account_id = ?",
        (account, account))
    assert set(f["finding_id"] for f in body["findings"]) >= set(body["profile"]["finding_ids"])


def test_account_investigation_unknown_is_404_and_bad_input_is_400(client):
    assert client.get("/api/investigation/accounts/ACC99999").status_code == 404
    assert client.get("/api/investigation/accounts/%20").status_code in (400, 404)


# ----------------------------------------------------------------------
# Timeline
# ----------------------------------------------------------------------
def test_timeline_is_chronological_and_evidence_backed(client):
    body = client.get("/api/timeline?limit=500").get_json()
    stamps = [(t["timestamp"], t["transaction_id"]) for t in body["items"]]
    assert stamps == sorted(stamps)
    for item in body["items"]:
        assert item["patterns"], "every timeline row must be backed by a reported pattern"
        assert item["finding_ids"]
        assert set(item["highlights"]) <= {"rapid_pass_through", "circular_flow", "funnel"}


def test_timeline_pattern_filter(client):
    everything = client.get("/api/timeline?limit=500").get_json()
    only = client.get("/api/timeline?pattern=circular_flow&limit=500").get_json()
    assert only["count"] <= everything["count"]
    assert all("circular_flow" in item["patterns"] for item in only["items"])


def test_timeline_network_filter_matches_network_members(env, client):
    network = client.get("/api/investigation/networks").get_json()["networks"][0]["network_id"]
    body = client.get(f"/api/timeline?network_id={network}&limit=500").get_json()
    detection = detection_service.get_detection({}, env["db"])
    members = set(next(n for n in detection["networks"] if n["network_id"] == network)["transaction_ids"])
    assert {t["transaction_id"] for t in body["items"]} <= members


def test_timeline_min_risk_and_pagination(client):
    everything = client.get("/api/timeline?limit=500").get_json()
    page1 = client.get("/api/timeline?limit=2&offset=0").get_json()
    assert page1["count"] == everything["count"]
    assert page1["items"] == everything["items"][:2]
    if everything["count"] > 2:
        page2 = client.get("/api/timeline?limit=2&offset=2").get_json()
        assert page2["items"] == everything["items"][2:4]
    high = client.get("/api/timeline?min_risk=high&limit=500").get_json()
    assert all(LEVEL_ORDER[t["risk_level"]] >= LEVEL_ORDER["high"] for t in high["items"])


def test_timeline_rejects_bad_parameters(client):
    assert client.get("/api/timeline?pattern=burst").status_code == 400
    assert client.get("/api/timeline?min_risk=zzz").status_code == 400
    assert client.get("/api/timeline?network_id=N-9999").status_code == 404
    assert client.get("/api/timeline?limit=abc").status_code == 400


# ----------------------------------------------------------------------
# Pages and navigation
# ----------------------------------------------------------------------
NAV_LINKS = ["/", "/dataset", "/graph", "/detection", "/risk", "/evaluation", "/investigation",
             "/timeline", "/cases"]


@pytest.mark.parametrize("path", ["/", "/dataset", "/graph", "/detection", "/risk", "/evaluation",
                                  "/investigation", "/timeline", "/cases"])
def test_every_page_renders_with_nav_and_simulation_notice(client, path):
    response = client.get(path)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    for link in NAV_LINKS:
        assert f'href="{link}"' in html, f"{path} is missing nav link {link}"
    assert "data-source" in html
    assert "SIMULATION AND RISK-ANALYSIS PROTOTYPE" not in html  # banner removed
    assert "Simulation" not in html  # badge removed from the sidebar


def test_dashboard_page_has_summary_cards_and_no_stale_phase_text(client):
    html = client.get("/").get_data(as_text=True)
    for element_id in ("c-accounts", "c-transactions", "c-suspicious", "c-networks", "c-flagged-volume"):
        assert f'id="{element_id}"' in html
    assert "Phases 1 and 2" not in html


def test_phase7_scripts_are_served(client):
    for path in ["/static/js/ui.js", "/static/js/dashboard.js", "/static/js/investigation.js",
                 "/static/js/timeline.js", "/static/css/phase7.css", "/static/js/vendor/plotly.min.js"]:
        assert client.get(path).status_code == 200, path


def test_phase7_code_has_no_inline_html_injection_points():
    for name in ("dashboard.js", "investigation.js", "timeline.js", "ui.js"):
        source = (PROJECT_ROOT / "static" / "js" / name).read_text(encoding="utf-8")
        assert "innerHTML" not in source, f"{name} should set text with textContent"


def test_investigation_layer_does_not_use_evaluation_labels():
    text = (PROJECT_ROOT / "engine" / "investigation_service.py").read_text(encoding="utf-8")
    assert "evaluation" not in text.lower()
    assert "evaluation_labels" not in text
