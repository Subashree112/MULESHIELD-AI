"""
Phase 6 integration tests: evaluation on generated data, checked against independent
calculations, plus the API, downloads and the Evaluation dashboard.

These tests check that the evaluation is computed correctly. They do not claim that the
detector is accurate in the real world. Results on synthetic data are limited by design.

Run with:  python -m pytest -v tests/test_phase6_integration.py
"""
import copy
import csv
import io
import json
import pathlib
import re
import shutil
import sqlite3

import pytest

import config
from analysis.graph_filters import normalize_filters
from analysis.graph_service import load_graph
from app import create_app
from database.db import init_db
from engine import risk_service
from engine.common import graph_transactions
from engine.detector import run_detection
from evaluation import service as eval_service
from evaluation.evaluate import LIMITATIONS, evaluate
from evaluation.exports import ERROR_COLUMNS, METRIC_COLUMNS, THRESHOLD_COLUMNS
from generator.storage import save_dataset
from generator.synthetic import generate_dataset

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    db = str(tmp_path_factory.mktemp("eval") / "eval.db")
    save_dataset(generate_dataset(target_accounts=300), db)
    return db


@pytest.fixture(scope="module")
def report(dataset):
    return evaluate(dataset)


def _independent_detection(db):
    graph, _ = load_graph(normalize_filters({"statuses": "completed"}), db)
    return run_detection(graph), graph


def _sql(db, query):
    with sqlite3.connect(db) as conn:
        return conn.execute(query).fetchall()


# ----------------------------------------------------------------------
# Ground truth and detection output are reported separately and correctly
# ----------------------------------------------------------------------
def test_report_has_separate_ground_truth_and_detection_sections(report):
    assert "evaluation_labels" in report["ground_truth"]["source"]
    assert "no labels used" in report["detection_output"]["source"]
    assert "never used to train" in report["notice"]


def test_ground_truth_counts_match_independent_sql(dataset, report):
    total = _sql(dataset, "SELECT COUNT(*) FROM evaluation_labels")[0][0]
    suspicious = _sql(dataset, "SELECT COUNT(*) FROM evaluation_labels WHERE is_suspicious = 1")[0][0]
    assert report["ground_truth"]["accounts"] == total
    assert report["ground_truth"]["suspicious_accounts"] == suspicious
    assert report["ground_truth"]["normal_accounts"] == total - suspicious


def test_account_confusion_counts_are_consistent(dataset, report):
    a = report["account_level"]
    suspicious = _sql(dataset, "SELECT COUNT(*) FROM evaluation_labels WHERE is_suspicious = 1")[0][0]
    total = _sql(dataset, "SELECT COUNT(*) FROM evaluation_labels")[0][0]
    detection, _ = _independent_detection(dataset)
    flagged = len(detection["flagged_account_ids"])
    assert a["tp"] + a["fn"] == suspicious
    assert a["tp"] + a["fp"] == flagged
    assert a["tp"] + a["fp"] + a["fn"] + a["tn"] == total


def test_predicted_accounts_match_an_independent_run(dataset, report):
    detection, _ = _independent_detection(dataset)
    labels = {r[0]: r[1] for r in _sql(dataset, "SELECT account_id, is_suspicious FROM evaluation_labels")}
    flagged = set(detection["flagged_account_ids"])
    tp = sum(1 for a in flagged if labels[a] == 1)
    fp = sum(1 for a in flagged if labels[a] == 0)
    assert report["account_level"]["tp"] == tp
    assert report["account_level"]["fp"] == fp


def test_transaction_predictions_match_an_independent_run(dataset, report):
    detection, graph = _independent_detection(dataset)
    predicted = {t for f in detection["findings"] for t in f["transaction_ids"]}
    assert report["transaction_level"]["tp"] + report["transaction_level"]["fp"] == len(predicted)
    records = graph_transactions(graph, config.DETECTION["statuses"])
    assert report["transaction_level"]["total"] == len(records)


def test_planted_roles_add_up_to_the_label_table(dataset, report):
    planted = sum(r["planted"] for r in report["by_role"].values())
    assert planted == _sql(dataset, "SELECT COUNT(*) FROM evaluation_labels")[0][0]
    flagged = sum(r["flagged"] for r in report["by_role"].values())
    assert flagged == report["account_level"]["tp"] + report["account_level"]["fp"]


def test_each_rule_block_is_consistent(report):
    for rule, block in report["by_rule"].items():
        a = block["account_level"]
        assert a["tp"] + a["fp"] == block["predicted_accounts"], rule
        assert a["tp"] + a["fn"] == block["truth_accounts"], rule


def test_recall_on_observable_is_never_lower_than_recall(report):
    a = report["account_level"]
    if a["recall_on_observable"] is not None and a["recall"] is not None:
        assert a["recall_on_observable"] >= a["recall"]


def test_unobservable_planted_accounts_have_no_transactions(dataset, report):
    no_tx = _sql(dataset, """
        SELECT COUNT(*) FROM evaluation_labels l
        WHERE l.is_suspicious = 1
        AND l.account_id NOT IN (SELECT sender_account_id FROM transactions
                                 UNION SELECT receiver_account_id FROM transactions)""")[0][0]
    assert report["account_level"]["unobservable_positive"] == no_tx


# ----------------------------------------------------------------------
# Errors and explanations
# ----------------------------------------------------------------------
def test_error_lists_match_the_confusion_counts(report):
    errors = report["errors"]
    assert errors["account_false_positive_count"] == report["account_level"]["fp"]
    assert errors["account_false_negative_count"] == report["account_level"]["fn"]
    assert errors["transaction_false_positive_count"] == report["transaction_level"]["fp"]
    assert errors["transaction_false_negative_count"] == report["transaction_level"]["fn"]


def test_per_rule_error_counts_match_the_rule_blocks(report):
    for rule, counts in report["errors"]["per_rule_counts"].items():
        block = report["by_rule"][rule]["account_level"]
        assert counts["false_positive"] == block["fp"], rule
        assert counts["false_negative"] == block["fn"], rule


def test_every_error_has_an_explanation(report):
    for item in report["errors"]["account"] + report["errors"]["transaction"]:
        assert item["explanation"].strip(), item


def test_false_positive_accounts_are_flagged_and_planted_normal(dataset, report):
    detection, _ = _independent_detection(dataset)
    flagged = set(detection["flagged_account_ids"])
    labels = {r[0]: r[1] for r in _sql(dataset, "SELECT account_id, is_suspicious FROM evaluation_labels")}
    for item in report["errors"]["account"]:
        if item["kind"] == "false_positive":
            assert item["account_id"] in flagged
            assert labels[item["account_id"]] == 0


def test_false_negative_accounts_are_planted_and_not_flagged(dataset, report):
    detection, _ = _independent_detection(dataset)
    flagged = set(detection["flagged_account_ids"])
    labels = {r[0]: r[1] for r in _sql(dataset, "SELECT account_id, is_suspicious FROM evaluation_labels")}
    for item in report["errors"]["account"]:
        if item["kind"] == "false_negative" and item["rule"] == "overall":
            assert item["account_id"] not in flagged
            assert labels[item["account_id"]] == 1


def test_risk_cutoff_predictions_never_increase_with_the_cutoff(report):
    counts = [row["predicted_positive"] for row in report["risk"]["cutoff_curve"]]
    assert counts == sorted(counts, reverse=True)


# ----------------------------------------------------------------------
# Experiments, sweeps and the rule that evaluation never changes detection
# ----------------------------------------------------------------------
def test_baseline_experiment_matches_the_main_report(report):
    baseline = report["experiments"][0]
    assert baseline["overrides"] == {}
    assert baseline["account"]["tp"] == report["account_level"]["tp"]
    assert baseline["account"]["fp"] == report["account_level"]["fp"]
    assert baseline["account"]["fn"] == report["account_level"]["fn"]
    assert baseline["transaction"]["tp"] == report["transaction_level"]["tp"]


def test_sweep_rows_record_the_value_they_changed(report):
    for sweep in report["sweeps"]:
        for row in sweep["rows"]:
            assert set(row["overrides"]) == {sweep["path"]}


def test_stricter_setting_never_increases_flagged_accounts(report):
    rows = next(s["rows"] for s in report["sweeps"] if s["path"] == "funnel.min_sources")
    flagged_counts = [row["account"]["tp"] + row["account"]["fp"] for row in rows]
    assert flagged_counts == sorted(flagged_counts, reverse=True)


def test_experiments_do_not_change_the_detector_settings(dataset):
    before = copy.deepcopy(config.DETECTION)
    evaluate(dataset)
    assert config.DETECTION == before


def test_evaluation_does_not_change_detection_output(dataset):
    first, _ = _independent_detection(dataset)
    evaluate(dataset)
    second, _ = _independent_detection(dataset)
    assert first["findings"] == second["findings"]
    assert first["held_back"] == second["held_back"]
    assert first["networks"] == second["networks"]


def test_evaluation_is_repeatable(dataset):
    assert evaluate(dataset) == evaluate(dataset)


def test_experiments_can_be_skipped(dataset):
    report = evaluate(dataset, include_experiments=False)
    assert "experiments" not in report and "sweeps" not in report


def test_limitations_state_the_synthetic_nature_of_the_results(report):
    text = " ".join(report["limitations"])
    assert "synthetic" in text
    assert "not show real-world accuracy" in text
    assert report["limitations"] == LIMITATIONS


# ----------------------------------------------------------------------
# Label isolation: detection must not depend on the labels
# ----------------------------------------------------------------------
def test_engine_and_analysis_never_read_the_labels_or_the_evaluation_package():
    for folder in ("engine", "analysis"):
        for path in (PROJECT_ROOT / folder).glob("*.py"):
            text = path.read_text(encoding="utf-8")
            assert "evaluation_labels" not in text, path.name
            assert "is_suspicious" not in text, path.name
            assert not re.search(r"^\s*(from|import)\s+evaluation", text, re.M), path.name


def test_detection_is_identical_when_the_labels_are_removed(dataset, tmp_path):
    copy_path = str(tmp_path / "no_labels.db")
    shutil.copy(dataset, copy_path)
    with sqlite3.connect(copy_path) as conn:
        conn.execute("DELETE FROM evaluation_labels")
    original, _ = _independent_detection(dataset)
    without, _ = _independent_detection(copy_path)
    assert original["findings"] == without["findings"]
    assert original["networks"] == without["networks"]


def test_evaluation_refuses_a_dataset_without_labels(dataset, tmp_path):
    copy_path = str(tmp_path / "empty_labels.db")
    shutil.copy(dataset, copy_path)
    with sqlite3.connect(copy_path) as conn:
        conn.execute("DELETE FROM evaluation_labels")
    with pytest.raises(ValueError, match="no ground-truth labels"):
        evaluate(copy_path)


def test_evaluation_refuses_an_empty_database(tmp_path):
    db = str(tmp_path / "fresh.db")
    init_db(db)
    with pytest.raises(ValueError, match="no ground-truth labels"):
        evaluate(db)


# ----------------------------------------------------------------------
# API, downloads and the dashboard
# ----------------------------------------------------------------------
@pytest.fixture()
def client(tmp_path):
    app = create_app(str(tmp_path / "api.db"))
    client = app.test_client()
    assert client.post("/api/dataset/generate", json={"accounts": 200}).status_code == 200
    eval_service.clear_cache()
    return client


def test_evaluation_page_separates_truth_from_output(client):
    response = client.get("/evaluation")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Ground truth (labels)" in html
    assert "Detection output" in html
    assert "data-source" in html
    assert "SIMULATION AND RISK-ANALYSIS PROTOTYPE" not in html  # banner removed
    assert 'href="/evaluation"' in html


def test_evaluation_script_uses_textcontent_and_plotly_only():
    text = (PROJECT_ROOT / "static" / "js" / "evaluation.js").read_text(encoding="utf-8")
    assert re.search(r"\.innerHTML\s*=", text) is None
    assert "textContent" in text
    assert "Plotly.newPlot" in text


def test_config_endpoint_lists_the_truth_mapping_and_limitations(client):
    body = client.get("/api/evaluation/config").get_json()
    assert body["settings"]["truth_map"]["funnel"] == config.EVALUATION["truth_map"]["funnel"]
    assert body["limitations"]
    assert "never changed by evaluation" in body["detection_settings_source"]


def test_report_endpoint_and_experiments_switch(client):
    full = client.get("/api/evaluation/report").get_json()
    light = client.get("/api/evaluation/report?experiments=false").get_json()
    assert "experiments" in full and "sweeps" in full
    assert "experiments" not in light
    assert full["account_level"] == light["account_level"]


def test_json_download_is_an_attachment(client):
    response = client.get("/api/evaluation/report.json")
    assert response.status_code == 200
    assert response.headers["Content-Disposition"] == "attachment; filename=muleshield_evaluation_report.json"
    assert json.loads(response.get_data(as_text=True))["account_level"]


def test_metrics_csv_download_has_the_expected_columns(client):
    response = client.get("/api/evaluation/report.csv")
    assert "muleshield_evaluation_metrics.csv" in response.headers["Content-Disposition"]
    rows = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
    assert rows[0] == METRIC_COLUMNS
    assert rows[1][0] == "account, overall"
    assert len(rows) > 5


def test_errors_endpoint_pages_and_filters(client):
    body = client.get("/api/evaluation/errors?limit=5&offset=0").get_json()
    assert len(body["errors"]) == min(5, body["count"])
    fn = client.get("/api/evaluation/errors?type=false_negative&limit=500").get_json()
    assert all(e["kind"] == "false_negative" for e in fn["errors"])
    funnel = client.get("/api/evaluation/errors?rule=funnel&limit=500").get_json()
    assert all(e.get("rule") == "funnel" for e in funnel["errors"])
    accounts = client.get("/api/evaluation/errors?kind=account&limit=500").get_json()
    assert all("account_id" in e for e in accounts["errors"])


def test_errors_endpoint_rejects_bad_input(client):
    assert client.get("/api/evaluation/errors?kind=bogus").status_code == 400
    assert client.get("/api/evaluation/errors?type=bogus").status_code == 400
    assert client.get("/api/evaluation/errors?rule=bogus").status_code == 400
    assert client.get("/api/evaluation/errors?limit=0").status_code == 400
    assert client.get("/api/evaluation/errors?offset=-1").status_code == 400


def test_errors_csv_download_has_the_expected_columns(client):
    response = client.get("/api/evaluation/errors.csv")
    rows = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
    assert rows[0] == ERROR_COLUMNS


def test_thresholds_endpoint_and_csv(client):
    body = client.get("/api/evaluation/thresholds").get_json()
    assert body["experiments"] and body["sweeps"]
    response = client.get("/api/evaluation/thresholds.csv")
    rows = list(csv.reader(io.StringIO(response.get_data(as_text=True))))
    assert rows[0] == THRESHOLD_COLUMNS
    assert len(rows) == 1 + len(body["experiments"]) + sum(len(s["rows"]) for s in body["sweeps"])


def test_regenerating_the_dataset_clears_the_evaluation_cache(client):
    client.get("/api/evaluation/report")
    assert len(eval_service._CACHE) > 0
    client.post("/api/dataset/generate", json={"accounts": 150})
    assert len(eval_service._CACHE) == 0


def test_evaluation_without_a_dataset_returns_a_clear_error(tmp_path):
    app = create_app(str(tmp_path / "empty.db"))
    response = app.test_client().get("/api/evaluation/report")
    assert response.status_code == 400
    assert "no ground-truth labels" in response.get_json()["error"]
