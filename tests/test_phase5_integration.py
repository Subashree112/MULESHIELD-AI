"""
Phase 5 integration tests: risk scores on generated data, the API and the Risk Overview page.

Risk scores must never use the generator's ground-truth labels. The tests check this
by scanning the code, and by confirming that scores do not change when the label
table is deleted from a copy of the database.

These tests check how scores are built and explained. They do not measure accuracy
against the labels; that is Phase 6 work.

Run with:  python -m pytest -v tests/test_phase5_integration.py
"""
import pathlib
import re
import shutil
import sqlite3

import pytest

import config
from analysis.graph_filters import normalize_filters
from analysis.graph_service import load_graph
from app import create_app
from engine import risk_service
from engine.common import graph_transactions
from engine.detector import run_detection
from engine.risk_scoring import score_accounts
from generator.storage import save_dataset
from generator.synthetic import generate_dataset

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
FORBIDDEN = ("evaluation_labels", "is_suspicious")


def _score(db_path):
    graph, _ = load_graph(normalize_filters({"statuses": "completed"}), db_path)
    detection = run_detection(graph)
    records = graph_transactions(graph, config.DETECTION["statuses"])
    return score_accounts(detection, records, graph)


def _scenario_db(tmp_path_factory, name, mix, accounts=300):
    db = str(tmp_path_factory.mktemp(name) / f"{name}.db")
    save_dataset(generate_dataset(target_accounts=accounts, scenario_mix=mix), db)
    return db


@pytest.fixture(scope="module")
def default_db(tmp_path_factory):
    return _scenario_db(tmp_path_factory, "default", None)


@pytest.fixture(scope="module")
def normal_db(tmp_path_factory):
    return _scenario_db(tmp_path_factory, "normal", {"normal_banking": 1.0})


@pytest.fixture(scope="module")
def merchant_db(tmp_path_factory):
    return _scenario_db(tmp_path_factory, "merchant", {"legitimate_merchant": 1.0})


@pytest.fixture(scope="module")
def circular_db(tmp_path_factory):
    return _scenario_db(tmp_path_factory, "circular", {"circular_network": 1.0})


# ----------------------------------------------------------------------
# Scores on generated data
# ----------------------------------------------------------------------
def test_every_score_is_within_0_and_100(default_db):
    for p in _score(default_db)["profiles"]:
        assert 0 <= p["score"] <= 100


def test_every_explanation_adds_up(default_db):
    for p in _score(default_db)["profiles"]:
        assert sum(c["points"] for c in p["components"]) == pytest.approx(p["raw_score"], abs=0.05)
        assert p["explanation"][-1].startswith("Total before adjustments")
        assert f"Final score: {p['score']:.1f}" in p["explanation"][-1]
        for c in p["components"]:
            assert 0 <= c["points"] <= c["max_points"]


def test_every_score_names_its_evidence(default_db):
    for p in _score(default_db)["profiles"]:
        assert p["explanation"], p["account_id"]
        for c in p["counted_findings"]:
            assert c["finding_id"] in p["finding_ids"]
        for transaction in p["flagged_transaction_ids"]:
            assert transaction.startswith("TXN")


def test_no_account_is_critical_without_two_separate_findings(default_db):
    for p in _score(default_db)["profiles"]:
        if p["level"] == "critical":
            assert len(p["counted_findings"]) >= config.RISK["critical_min_findings"]


def test_ranking_matches_scores(default_db):
    profiles = _score(default_db)["profiles"]
    scores = [p["score"] for p in profiles]
    assert scores == sorted(scores, reverse=True)
    assert [p["rank"] for p in profiles] == list(range(1, len(profiles) + 1))


def test_ordinary_customers_are_not_scored_high(normal_db):
    profiles = _score(normal_db)["profiles"]
    assert all(p["level"] in ("low", "medium") for p in profiles)


def test_merchant_scenario_never_gives_a_merchant_high_or_critical(merchant_db):
    for p in _score(merchant_db)["profiles"]:
        if p["is_merchant_profile"]:
            assert p["level"] in ("low", "medium")
            assert p["score"] <= config.RISK["merchant_score_cap"]


def test_scores_are_repeatable(default_db):
    first = _score(default_db)["profiles"]
    second = _score(default_db)["profiles"]
    assert first == second


def test_circular_scenario_produces_scored_accounts(circular_db):
    out = _score(circular_db)
    assert out["summary"]["accounts_scored"] > 0
    assert any(p["rule_breakdown"]["circular_flow"]["points"] > 0 for p in out["profiles"])


# ----------------------------------------------------------------------
# Label independence
# ----------------------------------------------------------------------
def test_risk_code_never_mentions_the_ground_truth_labels():
    for path in (PROJECT_ROOT / "engine").glob("risk*.py"):
        text = path.read_text(encoding="utf-8")
        for word in FORBIDDEN:
            assert word not in text, f"{path.name} must not use {word}"


def test_scores_do_not_change_when_the_labels_are_deleted(default_db, tmp_path):
    copy_path = str(tmp_path / "no_labels.db")
    shutil.copy(default_db, copy_path)
    with sqlite3.connect(copy_path) as conn:
        conn.execute("DROP TABLE evaluation_labels")
    assert _score(default_db)["profiles"] == _score(copy_path)["profiles"]


# ----------------------------------------------------------------------
# API and page
# ----------------------------------------------------------------------
@pytest.fixture()
def client(tmp_path):
    app = create_app(str(tmp_path / "api.db"))
    client = app.test_client()
    assert client.post("/api/dataset/generate", json={"accounts": 200}).status_code == 200
    risk_service.clear_cache()
    return client


def test_risk_page_loads_with_notice_and_nav_link(client):
    response = client.get("/risk")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Risk Overview" in html
    assert "data-source" in html
    assert "SIMULATION AND RISK-ANALYSIS PROTOTYPE" not in html  # banner removed
    assert 'href="/risk"' in html


def test_risk_script_uses_textcontent_only():
    text = (PROJECT_ROOT / "static" / "js" / "risk.js").read_text(encoding="utf-8")
    assert re.search(r"\.innerHTML\s*=", text) is None
    assert "textContent" in text


def test_config_endpoint_exposes_weights_and_thresholds(client):
    body = client.get("/api/risk/config").get_json()
    assert sum(body["parameters"]["weights"].values()) == 100
    assert body["parameters"]["level_minimums"]["critical"] == 75
    assert body["levels"] == ["low", "medium", "high", "critical"]
    assert "not a probability" in body["notice"]


def test_summary_endpoint(client):
    body = client.get("/api/risk/summary").get_json()
    levels = body["summary"]["levels"]
    assert set(levels) == {"low", "medium", "high", "critical"}
    assert body["summary"]["accounts_scored"] == sum(levels.values())


def test_accounts_endpoint_paginates_and_filters(client):
    everything = client.get("/api/risk/accounts?limit=500").get_json()
    page = client.get("/api/risk/accounts?limit=2&offset=0").get_json()
    assert page["count"] == everything["count"]
    assert len(page["accounts"]) <= 2
    if everything["count"] > 2:
        assert [a["rank"] for a in page["accounts"]] == [1, 2]
    medium = client.get("/api/risk/accounts?level=medium&limit=500").get_json()
    assert all(a["level"] == "medium" for a in medium["accounts"])
    high_min = client.get("/api/risk/accounts?min_score=100&limit=500").get_json()
    assert high_min["count"] == 0


def test_accounts_endpoint_rejects_bad_input(client):
    assert client.get("/api/risk/accounts?level=bogus").status_code == 400
    assert client.get("/api/risk/accounts?pattern=bogus").status_code == 400
    assert client.get("/api/risk/accounts?min_score=abc").status_code == 400
    assert client.get("/api/risk/accounts?min_score=101").status_code == 400
    assert client.get("/api/risk/accounts?limit=0").status_code == 400
    assert client.get("/api/risk/accounts?offset=-1").status_code == 400


def test_profile_endpoint_returns_explanation(client):
    listing = client.get("/api/risk/accounts?limit=1").get_json()
    if not listing["accounts"]:
        pytest.fail("the test dataset should contain at least one scored account")
    account = listing["accounts"][0]["account_id"]
    profile = client.get(f"/api/risk/accounts/{account}").get_json()
    assert profile["account_id"] == account
    assert profile["explanation"]
    assert len(profile["components"]) == 7  # 3 rule components + 4 context components
    assert "rule_breakdown" in profile and "counted_findings" in profile


def test_profile_endpoint_gives_zero_for_an_unflagged_account(client):
    everything = client.get("/api/risk/accounts?limit=500").get_json()
    scored = {a["account_id"] for a in everything["accounts"]}
    graph_accounts = client.get("/api/graph/stats").get_json()  # confirms the graph is loaded
    assert graph_accounts
    unflagged = next(f"ACC{n:05d}" for n in range(1, 200) if f"ACC{n:05d}" not in scored)
    body = client.get(f"/api/risk/accounts/{unflagged}").get_json()
    assert body["account_id"] == unflagged
    assert body["score"] == 0.0
    assert body["level"] == "low"
    assert body["components"] == []


def test_profile_endpoint_returns_404_for_unknown_account(client):
    response = client.get("/api/risk/accounts/NOPE99999")
    assert response.status_code == 404
    assert "error" in response.get_json()


def test_regenerating_the_dataset_clears_risk_results(client):
    client.get("/api/risk/summary")
    assert len(risk_service._CACHE) > 0
    client.post("/api/dataset/generate", json={"accounts": 150})
    assert len(risk_service._CACHE) == 0
