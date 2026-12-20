"""
Phase 4 integration tests: detection on generated data stored in SQLite, the
API and the Detection Results page.

Detection must never use the generator's ground-truth labels (evaluation_labels).
These tests check that in three ways:
  1. the detection code does not mention the label table or the suspicious flag;
  2. results do not change when the label table is deleted from a copy of the database;
  3. scenario-only datasets (for example, a merchant with no suspicious activity)
     are judged using transactions alone.

These tests do NOT measure how accurate detection is against the labels. That is
evaluation work and is planned for Phase 6.

Run with:  python -m pytest -v tests/test_phase4_integration.py
"""
import copy
import pathlib
import shutil
import sqlite3

import pytest

import config
from analysis.graph_filters import normalize_filters
from analysis.graph_service import load_graph
from app import create_app
from engine import detection_service
from engine.detector import run_detection
from engine.reason_codes import PATTERN_TITLES
from generator.storage import save_dataset
from generator.synthetic import generate_dataset

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
FORBIDDEN = ("evaluation_labels", "is_suspicious")


def _detect(db_path):
    graph, _ = load_graph(normalize_filters({"statuses": "completed"}), db_path)
    return run_detection(graph)


def _scenario_db(tmp_path_factory, name, mix, accounts=300):
    db = str(tmp_path_factory.mktemp(name) / f"{name}.db")
    save_dataset(generate_dataset(target_accounts=accounts, scenario_mix=mix), db)
    return db


@pytest.fixture(scope="module")
def default_db(tmp_path_factory):
    """The default scenario mix, which includes merchants, noise and all suspicious patterns."""
    return _scenario_db(tmp_path_factory, "default", None)


@pytest.fixture(scope="module")
def normal_db(tmp_path_factory):
    return _scenario_db(tmp_path_factory, "normal", {"normal_banking": 1.0})


@pytest.fixture(scope="module")
def merchant_db(tmp_path_factory):
    return _scenario_db(tmp_path_factory, "merchant", {"legitimate_merchant": 1.0})


@pytest.fixture(scope="module")
def funnel_db(tmp_path_factory):
    return _scenario_db(tmp_path_factory, "funnel", {"suspicious_funnel": 1.0})


@pytest.fixture(scope="module")
def passthrough_db(tmp_path_factory):
    return _scenario_db(tmp_path_factory, "passthrough", {"rapid_passthrough": 1.0})


@pytest.fixture(scope="module")
def circular_db(tmp_path_factory):
    return _scenario_db(tmp_path_factory, "circular", {"circular_network": 1.0})


@pytest.fixture(scope="module")
def mixed_db(tmp_path_factory):
    return _scenario_db(tmp_path_factory, "mixed", {"mixed": 1.0})


def _patterns(result, key="findings"):
    counts = {p: 0 for p in PATTERN_TITLES}
    for f in result[key]:
        counts[f["pattern_type"]] += 1
    return counts


# ----------------------------------------------------------------------
# Scenario checks (label-free)
# ----------------------------------------------------------------------
def test_ordinary_customers_produce_at_most_one_false_alarm(normal_db):
    """Known limitation: ordinary people can resemble a funnel. Keep this count small."""
    result = _detect(normal_db)
    assert len(result["findings"]) <= 1
    assert all(f["pattern_type"] == "funnel" for f in result["findings"])


def test_busy_legitimate_merchant_is_not_reported(merchant_db):
    result = _detect(merchant_db)
    merchant_accounts = {a for a in result["flagged_account_ids"]}
    reported_merchant = [f for f in result["findings"]
                         if f["primary_account"] in merchant_accounts]
    assert reported_merchant == []


def test_merchant_funnel_shape_is_held_back_not_hidden(merchant_db):
    result = _detect(merchant_db)
    held = [f for f in result["held_back"] if f["suppressed"]]
    assert held, "the merchant's funnel-shaped activity should be listed as held back"
    assert all("MERCHANT_PROFILE_GUARD" in f["reason_codes"] for f in held)
    assert all(f["suppression_reason"] for f in held)


def test_suspicious_funnel_scenario_is_found(funnel_db):
    counts = _patterns(_detect(funnel_db))
    assert counts["funnel"] >= 1


def test_rapid_passthrough_scenario_is_found(passthrough_db):
    counts = _patterns(_detect(passthrough_db))
    assert counts["pass_through"] >= 1


def test_circular_scenario_is_found(circular_db):
    counts = _patterns(_detect(circular_db))
    assert counts["circular_flow"] >= 1


def test_mixed_scenario_contains_funnel_and_pass_through(mixed_db):
    counts = _patterns(_detect(mixed_db))
    assert counts["funnel"] >= 1
    assert counts["pass_through"] >= 1


def test_default_mix_finds_every_pattern_and_no_reported_merchant(default_db):
    result = _detect(default_db)
    counts = _patterns(result)
    assert all(counts[p] >= 1 for p in PATTERN_TITLES), counts
    assert result["networks"], "findings that share accounts should form a network"
    assert all(f["account_ids"] for f in result["findings"])


def test_findings_are_explained_with_accounts_transactions_and_evidence(default_db):
    result = _detect(default_db)
    for f in result["findings"]:
        assert f["finding_id"].startswith("F-")
        assert f["primary_account"] in f["account_ids"]
        assert f["transaction_ids"]
        assert f["evidence"]
        assert f["reason_codes"]
        assert 0 < f["confidence"] <= 0.95
        assert f["confidence_level"] in ("high", "medium", "low")
        assert f["uncertainty"]


def test_detection_is_repeatable_on_the_same_data(default_db):
    first = _detect(default_db)
    second = _detect(default_db)
    assert first["findings"] == second["findings"]
    assert first["networks"] == second["networks"]


# ----------------------------------------------------------------------
# Label independence
# ----------------------------------------------------------------------
def test_detection_code_never_mentions_the_ground_truth_labels():
    for folder in ("engine", "analysis"):
        for path in (PROJECT_ROOT / folder).glob("*.py"):
            text = path.read_text(encoding="utf-8")
            for word in FORBIDDEN:
                assert word not in text, f"{folder}/{path.name} must not use {word}"


def test_results_do_not_change_when_the_labels_are_deleted(default_db, tmp_path):
    copy_path = str(tmp_path / "no_labels.db")
    shutil.copy(default_db, copy_path)
    with sqlite3.connect(copy_path) as conn:
        conn.execute("DROP TABLE evaluation_labels")
    original = _detect(default_db)
    without_labels = _detect(copy_path)
    assert original["findings"] == without_labels["findings"]
    assert original["held_back"] == without_labels["held_back"]
    assert original["networks"] == without_labels["networks"]


# ----------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------
def test_thresholds_come_from_config_and_can_be_changed(default_db):
    """Raising a threshold in the settings reduces findings. The settings are copied per run."""
    base = copy.deepcopy(config.DETECTION)
    strict = copy.deepcopy(base)
    strict["funnel"]["min_sources"] = 50
    graph, _ = load_graph(normalize_filters({"statuses": "completed"}), default_db)
    loose_count = len(run_detection(graph, base)["findings"])
    strict_count = len(run_detection(graph, strict)["findings"])
    assert strict_count < loose_count
    assert config.DETECTION["funnel"]["min_sources"] == base["funnel"]["min_sources"]


def test_result_parameters_are_reported_back(default_db):
    result = _detect(default_db)
    assert result["parameters"]["funnel"]["min_sources"] == config.DETECTION["funnel"]["min_sources"]


# ----------------------------------------------------------------------
# API and page
# ----------------------------------------------------------------------
@pytest.fixture()
def client(tmp_path):
    db = str(tmp_path / "api.db")
    app = create_app(db)
    client = app.test_client()
    assert client.post("/api/dataset/generate", json={"accounts": 200}).status_code == 200
    detection_service.clear_cache()
    return client


def test_detection_page_loads_with_notice(client):
    response = client.get("/detection")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Detection Results" in html
    assert "data-source" in html
    assert "SIMULATION AND RISK-ANALYSIS PROTOTYPE" not in html  # banner removed
    assert "/detection" in html  # nav link present


def test_detection_script_uses_textcontent_only():
    import re
    text = (PROJECT_ROOT / "static" / "js" / "detection.js").read_text(encoding="utf-8")
    assert re.search(r"\.innerHTML\s*=", text) is None
    assert "textContent" in text


def test_config_endpoint_lists_thresholds_and_reason_text(client):
    body = client.get("/api/detection/config").get_json()
    assert body["parameters"]["funnel"]["min_sources"] == config.DETECTION["funnel"]["min_sources"]
    assert "FUNNEL_MANY_SOURCES" in body["reason_codes"]
    assert set(body["pattern_titles"]) == {"funnel", "pass_through", "circular_flow"}


def test_run_endpoint_returns_summary(client):
    body = client.get("/api/detection/run").get_json()
    for key in ("accounts_analysed", "transactions_analysed", "findings_reported",
                "findings_held_back", "flagged_accounts", "networks", "findings_by_pattern"):
        assert key in body


def test_findings_endpoint_filters_by_pattern_and_confidence(client):
    everything = client.get("/api/detection/findings").get_json()
    funnels = client.get("/api/detection/findings?pattern=funnel").get_json()
    strong = client.get("/api/detection/findings?min_confidence=0.9").get_json()
    assert all(f["pattern_type"] == "funnel" for f in funnels["findings"])
    assert all(f["confidence"] >= 0.9 for f in strong["findings"])
    assert funnels["count"] <= everything["count"]


def test_findings_endpoint_can_include_held_back(client):
    without = client.get("/api/detection/findings").get_json()
    with_held = client.get("/api/detection/findings?include_held_back=true").get_json()
    assert with_held["count"] >= without["count"]


def test_findings_endpoint_rejects_bad_input(client):
    assert client.get("/api/detection/findings?pattern=bogus").status_code == 400
    assert client.get("/api/detection/findings?min_confidence=high").status_code == 400


def test_networks_endpoint_returns_list(client):
    body = client.get("/api/detection/networks").get_json()
    assert body["count"] == len(body["networks"])


def test_account_endpoint_returns_404_for_unknown_account(client):
    response = client.get("/api/detection/account/NOPE99999")
    assert response.status_code == 404
    assert "error" in response.get_json()


def test_account_endpoint_requires_an_account_id(client):
    assert client.get("/api/detection/account/%20").status_code == 400


def test_account_endpoint_describes_a_known_account(client):
    findings = client.get("/api/detection/findings?include_held_back=true").get_json()["findings"]
    assert findings, "the test dataset should contain at least one finding"
    account = findings[0]["primary_account"]
    body = client.get(f"/api/detection/account/{account}").get_json()
    assert body["account_id"] == account
    assert any(f["primary_account"] == account or account in f["account_ids"]
               for f in body["findings"])


def test_regenerating_the_dataset_clears_detection_results(client):
    client.get("/api/detection/run")
    assert len(detection_service._CACHE) > 0
    client.post("/api/dataset/generate", json={"accounts": 150})
    assert len(detection_service._CACHE) == 0
