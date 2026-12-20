"""
Upgrade tests (schema 3): database upgrade, first-run data, CSV import, stored
detection runs, dashboard figures from stored records, analyst review, and
repeatable evaluation runs.

Expected values come from the algorithms and from the rules in the brief, so a
regression fails here rather than being copied into the expectation.
"""
import csv
import io
import json
import os

import pytest

import config
from app import create_app
from database.db import get_connection, init_db, read_meta
from engine import detection_service, risk_service, runs
from evaluation import store as evaluation_store
from generator.csv_import import ImportRefused, import_csv
from generator.seed import ensure_first_run_data, seed_standard_dataset
from generator.storage import save_dataset
from generator.synthetic import generate_dataset

TX_COLUMNS = ["transaction_id", "sender_account_id", "receiver_account_id", "sender_bank_id",
              "receiver_bank_id", "amount", "currency", "timestamp", "status", "channel"]


def _count(db, table):
    conn = get_connection(db)
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()


def _csv_bytes(rows, header=TX_COLUMNS):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    for row in rows:
        writer.writerow(row)
    return buf.getvalue().encode("utf-8")


def _tx_rows(dataset):
    return [[t[c] for c in TX_COLUMNS] for t in dataset["transactions"]]


@pytest.fixture(autouse=True)
def auto_seed_on(monkeypatch):
    """conftest turns AUTO_SEED off for the other tests. These tests exercise first-run loading."""
    monkeypatch.setattr(config, "AUTO_SEED", True)


@pytest.fixture(scope="module")
def sample():
    """A standard-size synthetic dataset, generated once for the module."""
    return generate_dataset(seed=42, target_accounts=120)


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "upgrade.db")
    init_db(path)
    return path


# --- database upgrade and persistence ----------------------------------

def test_schema_three_tables_exist_after_init(db):
    conn = get_connection(db)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()
    for name in ("dataset_imports", "detection_runs", "detection_alerts", "detection_accounts",
                 "detection_risk_factors", "detection_networks", "analyst_reviews", "evaluation_runs"):
        assert name in tables, name
    assert read_meta("schema_version", db) == "3" == config.SCHEMA_VERSION


def test_upgrade_from_schema_two_keeps_existing_rows(tmp_path, sample):
    db = str(tmp_path / "v2.db")
    save_dataset(sample | {"metadata": sample["metadata"]}, db)
    conn = get_connection(db)
    with conn:
        for table in ("dataset_imports", "detection_runs", "detection_alerts", "detection_accounts",
                      "detection_risk_factors", "detection_networks", "analyst_reviews", "evaluation_runs"):
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.execute("UPDATE app_meta SET value = '2' WHERE key = 'schema_version'")
    before_accounts = _count(db, "accounts")
    before_txn = _count(db, "transactions")
    conn.close()
    init_db(db)
    assert _count(db, "accounts") == before_accounts
    assert _count(db, "transactions") == before_txn
    assert read_meta("schema_version", db) == "3"


def test_data_survives_restart(tmp_path):
    db = str(tmp_path / "restart.db")
    ensure_first_run_data(db)
    before = (_count(db, "transactions"), _count(db, "detection_alerts"))
    create_app(db)  # a new app object on the same file is a restart
    assert (_count(db, "transactions"), _count(db, "detection_alerts")) == before


# --- first-run data --------------------------------------------------

def test_first_run_loads_data_and_stores_detection(tmp_path):
    db = str(tmp_path / "first.db")
    assert ensure_first_run_data(db) == "seeded"
    assert _count(db, "accounts") > 0
    assert _count(db, "transactions") > 0
    assert _count(db, "detection_runs") == 1
    assert _count(db, "detection_alerts") > 0
    assert _count(db, "evaluation_runs") == 1


def test_first_run_never_overwrites_existing_data(tmp_path, sample):
    db = str(tmp_path / "existing.db")
    save_dataset(sample, db)
    before = _count(db, "transactions")
    assert ensure_first_run_data(db) == "existing"
    assert _count(db, "transactions") == before
    assert _count(db, "detection_runs") == 0  # nothing was seeded


def test_first_run_respects_auto_seed_off(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "AUTO_SEED", False)
    db = str(tmp_path / "off.db")
    assert ensure_first_run_data(db) == "empty"
    assert _count(db, "transactions") == 0


def test_seeding_twice_with_same_settings_gives_same_stored_results(tmp_path):
    db = str(tmp_path / "repeat.db")
    seed_standard_dataset(db, seed=7, target_accounts=150)
    first = _alert_keys(db)
    seed_standard_dataset(db, seed=7, target_accounts=150)
    assert _alert_keys(db) == first


def _alert_keys(db):
    conn = get_connection(db)
    try:
        latest = conn.execute("SELECT MAX(run_id) FROM detection_runs").fetchone()[0]
        return sorted((r["finding_id"], r["account_id"]) for r in conn.execute(
            "SELECT finding_id, account_id FROM detection_alerts WHERE run_id = ?", (latest,)))
    finally:
        conn.close()


# --- CSV import ------------------------------------------------------

def test_valid_csv_import_populates_tables_and_history(db, sample):
    result = import_csv(_csv_bytes(_tx_rows(sample)), "bank_export.csv", db)
    assert result["transactions"] == len(sample["transactions"])
    assert result["rejected"] == 0
    assert _count(db, "transactions") == len(sample["transactions"])
    conn = get_connection(db)
    row = conn.execute("SELECT source, file_name, is_active FROM dataset_imports "
                       "WHERE import_id = ?", (result["import_id"],)).fetchone()
    conn.close()
    assert (row["source"], row["file_name"], row["is_active"]) == ("csv", "bank_export.csv", 1)


def test_identical_file_is_refused_as_duplicate(db, sample):
    raw = _csv_bytes(_tx_rows(sample))
    import_csv(raw, "a.csv", db)
    before = _count(db, "transactions")
    with pytest.raises(ImportRefused) as info:
        import_csv(raw, "a.csv", db)
    assert info.value.status == 409
    assert "already the active dataset" in str(info.value)
    assert _count(db, "transactions") == before


def test_missing_required_column_refuses_whole_file(db, sample):
    header = [c for c in TX_COLUMNS if c != "amount"]
    rows = [[t[c] for c in header] for t in sample["transactions"][:5]]
    with pytest.raises(ImportRefused) as info:
        import_csv(_csv_bytes(rows, header=header), "missing.csv", db)
    assert "amount" in str(info.value)
    assert info.value.status == 400


def test_bad_rows_are_rejected_one_by_one_and_good_rows_kept(db, sample):
    good = _tx_rows(sample)[:20]
    bad = [
        ["TX-NEG", "ACC1", "ACC2", "BNK01", "BNK02", "-5", "INR", "2026-01-02T10:00:00", "completed", "UPI"],
        ["TX-DATE", "ACC1", "ACC2", "BNK01", "BNK02", "10", "INR", "not a date", "completed", "UPI"],
        ["TX-STATUS", "ACC1", "ACC2", "BNK01", "BNK02", "10", "INR", "2026-01-02T10:00:00", "weird", "UPI"],
        ["TX-SELF", "ACC1", "ACC1", "BNK01", "BNK01", "10", "INR", "2026-01-02T10:00:00", "completed", "UPI"],
        ["TX-CUR", "ACC1", "ACC2", "BNK01", "BNK02", "10", "RUPEES", "2026-01-02T10:00:00", "completed", "UPI"],
        [good[0][0], "ACC1", "ACC2", "BNK01", "BNK02", "10", "INR", "2026-01-02T10:00:00", "completed", "UPI"],
    ]
    result = import_csv(_csv_bytes(good + bad), "mixed.csv", db)
    assert result["transactions"] == 20
    assert result["rejected"] == 6
    reasons = {item["reason"] for item in result["rejected_examples"]}
    assert "amount must be a positive number" in reasons
    assert any("timestamp must look like" in r for r in reasons)
    assert any("status must be one of" in r for r in reasons)
    assert "sender and receiver are the same account" in reasons
    assert any("more than once" in r for r in reasons)
    lines = [item["line"] for item in result["rejected_examples"]]
    assert lines == sorted(lines) and lines[0] == 22  # header is line 1; the first bad row is line 22


def test_file_with_no_valid_rows_is_refused_with_reasons(db):
    rows = [["TX1", "A", "A", "B1", "B1", "-1", "INR", "2026-01-02T10:00:00", "completed", "UPI"]]
    with pytest.raises(ImportRefused) as info:
        import_csv(_csv_bytes(rows), "none.csv", db)
    assert info.value.rejected and info.value.rejected[0]["line"] == 2


@pytest.mark.parametrize("raw,label", [
    (b"", "empty"),
    (b"\xff\xfe\x00bad", "utf-8"),
    (b"just,a,header\n", "missing required"),
])
def test_unreadable_files_are_refused(db, raw, label):
    with pytest.raises(ImportRefused) as info:
        import_csv(raw, "x.csv", db)
    assert label in str(info.value).lower()


def test_accounts_file_with_bad_type_is_refused(db, sample):
    accounts = b"account_id,bank_id,account_type\nACC00001,BNK01,bank\n"
    with pytest.raises(ImportRefused) as info:
        import_csv(_csv_bytes(_tx_rows(sample)), "t.csv", db, accounts_bytes=accounts)
    assert "account_type must be one of" in str(info.value)


def test_imported_file_has_no_labels_and_evaluation_says_so(db, sample):
    import_csv(_csv_bytes(_tx_rows(sample)), "nolabels.csv", db)
    run = runs.run_detection(db)
    evaluation_store.record_evaluation(db, detection_run_id=run["run_id"])
    latest = evaluation_store.latest_evaluation(db)
    assert latest["labels_available"] == 0
    assert "no ground-truth labels" in latest["metrics"]["reason"]


def test_import_replaces_dataset_but_keeps_cases(tmp_path, sample):
    db = str(tmp_path / "keep.db")
    app = create_app(db, csrf_enabled=False)
    client = app.test_client()
    seed_standard_dataset(db, seed=42, target_accounts=120)
    account = client.get("/api/risk/accounts").get_json()["accounts"][0]["account_id"]
    case = client.post("/api/cases", json={"title": "Keep this case", "source_type": "account",
                                          "source_id": account}).get_json()["case"]
    import_csv(_csv_bytes(_tx_rows(sample)), "newer.csv", db)
    kept = client.get(f"/api/cases/{case['case_id']}")
    assert kept.status_code == 200
    assert kept.get_json()["case"]["title"] == "Keep this case"


def test_import_history_shows_replaced_and_active(db, sample):
    first = import_csv(_csv_bytes(_tx_rows(sample)), "one.csv", db)
    other = generate_dataset(seed=9, target_accounts=60)
    import_csv(_csv_bytes(_tx_rows(other)), "two.csv", db)
    conn = get_connection(db)
    rows = {r["import_id"]: r["is_active"] for r in conn.execute("SELECT import_id, is_active FROM dataset_imports")}
    conn.close()
    assert rows[first["import_id"]] == 0
    assert sum(rows.values()) == 1


# --- stored detection and dashboard ----------------------------------

def test_stored_run_matches_live_detection(tmp_path):
    db = str(tmp_path / "match.db")
    ensure_first_run_data(db)
    live = detection_service.get_detection({}, db)
    latest = runs.latest_run(db)
    assert latest["flagged_accounts"] == live["summary"]["flagged_accounts"]
    assert latest["network_count"] == live["summary"]["networks"]
    assert latest["finding_count"] == live["summary"]["findings_total"]


def test_every_stored_account_has_seven_risk_factors(tmp_path):
    db = str(tmp_path / "factors.db")
    ensure_first_run_data(db)
    run = runs.latest_run(db)
    conn = get_connection(db)
    try:
        accounts = conn.execute("SELECT COUNT(*) FROM detection_accounts WHERE run_id = ?",
                                (run["run_id"],)).fetchone()[0]
        factors = conn.execute("SELECT COUNT(*) FROM detection_risk_factors WHERE run_id = ?",
                               (run["run_id"],)).fetchone()[0]
        bad = conn.execute("SELECT COUNT(*) FROM detection_risk_factors WHERE points > max_points "
                           "OR points < 0").fetchone()[0]
    finally:
        conn.close()
    assert accounts == run["flagged_accounts"]
    assert factors == accounts * len(config.RISK["weights"])
    assert bad == 0


def test_risk_scores_stored_match_live_scores(tmp_path):
    db = str(tmp_path / "scores.db")
    ensure_first_run_data(db)
    risk_service.clear_cache()
    live = {p["account_id"]: p["score"] for p in risk_service.get_risk({}, db)["profiles"]}
    run = runs.latest_run(db)
    conn = get_connection(db)
    stored = {r["account_id"]: r["risk_score"] for r in conn.execute(
        "SELECT account_id, risk_score FROM detection_accounts WHERE run_id = ?", (run["run_id"],))}
    conn.close()
    assert stored == pytest.approx(live)


def test_run_stores_the_configuration_it_used(tmp_path):
    db = str(tmp_path / "config.db")
    ensure_first_run_data(db)
    stored = json.loads(runs.latest_run(db)["config_json"])
    assert stored["detection"]["funnel"]["min_sources"] == config.DETECTION["funnel"]["min_sources"]
    assert stored["risk"]["weights"] == config.RISK["weights"]


def test_dashboard_cards_come_from_the_stored_run(tmp_path):
    from reports.dashboard_summary import dashboard_summary
    db = str(tmp_path / "dash.db")
    ensure_first_run_data(db)
    run = runs.latest_run(db)
    summary = dashboard_summary(db)
    assert summary["cards"]["suspicious_accounts"] == run["flagged_accounts"]
    assert summary["cards"]["suspicious_networks"] == run["network_count"]
    assert summary["cards"]["flagged_transactions"] == run["flagged_transactions"]
    assert summary["run"]["run_id"] == run["run_id"]
    assert sum(summary["risk_distribution"].values()) == run["flagged_accounts"]


def test_dashboard_trend_sums_to_the_stored_findings(tmp_path):
    from reports.dashboard_summary import dashboard_summary
    db = str(tmp_path / "trend.db")
    ensure_first_run_data(db)
    summary = dashboard_summary(db)
    dated = sum(day["findings"] for day in summary["trend"])
    conn = get_connection(db)
    total = conn.execute("SELECT COUNT(DISTINCT finding_id) FROM detection_alerts WHERE occurred_on IS NOT NULL"
                         ).fetchone()[0]
    conn.close()
    assert dated == total


def test_dashboard_open_cases_and_critical_alerts_update(tmp_path):
    from reports.dashboard_summary import dashboard_summary
    db = str(tmp_path / "cases_dash.db")
    ensure_first_run_data(db)
    app = create_app(db, csrf_enabled=False)
    client = app.test_client()
    account = client.get("/api/risk/accounts").get_json()["accounts"][0]["account_id"]
    assert dashboard_summary(db)["cards"]["open_cases"] == 0
    client.post("/api/cases", json={"title": "Open one", "source_type": "account", "source_id": account})
    assert dashboard_summary(db)["cards"]["open_cases"] == 1


def test_no_labels_means_no_invented_precision(tmp_path):
    from reports.dashboard_summary import dashboard_summary
    db = str(tmp_path / "nolabel_dash.db")
    ensure_first_run_data(db)
    conn = get_connection(db)
    with conn:
        conn.execute("DELETE FROM evaluation_labels")
    conn.close()
    detection_service.clear_cache()
    risk_service.clear_cache()
    runs.run_detection(db)
    evaluation_store.record_evaluation(db)
    summary = dashboard_summary(db)
    assert summary["evaluation"]["available"] is False
    assert summary["evaluation"]["precision"] is None


# --- analyst review ---------------------------------------------------

@pytest.fixture
def client(tmp_path):
    db = str(tmp_path / "review.db")
    ensure_first_run_data(db)
    app = create_app(db, csrf_enabled=False)
    return app.test_client()


def test_review_defaults_to_new_and_saves(client):
    account = client.get("/api/risk/accounts").get_json()["accounts"][0]["account_id"]
    assert client.get(f"/api/risk/accounts/{account}/review").get_json()["status"] == "new"
    saved = client.post(f"/api/risk/accounts/{account}/review",
                        json={"status": "under_review", "note": "Checking with the bank"})
    assert saved.status_code == 200
    body = client.get(f"/api/risk/accounts/{account}/review").get_json()
    assert body["status"] == "under_review"
    assert body["note"] == "Checking with the bank"


def test_review_survives_detection_rerun(client):
    account = client.get("/api/risk/accounts").get_json()["accounts"][0]["account_id"]
    client.post(f"/api/risk/accounts/{account}/review", json={"status": "escalated"})
    assert client.post("/api/detection/runs").status_code == 201
    assert client.get(f"/api/risk/accounts/{account}/review").get_json()["status"] == "escalated"


@pytest.mark.parametrize("body,code", [
    ({"status": "guilty"}, 400),
    ({"status": "cleared", "note": "x" * 1001}, 400),
    ([1, 2], 400),
])
def test_invalid_review_is_refused(client, body, code):
    account = client.get("/api/risk/accounts").get_json()["accounts"][0]["account_id"]
    assert client.post(f"/api/risk/accounts/{account}/review", json=body).status_code == code


def test_review_of_unknown_account_is_404(client):
    response = client.post("/api/risk/accounts/ZZ-NOPE/review", json={"status": "cleared"})
    assert response.status_code == 404
    assert response.is_json


# --- repeatable evaluation -------------------------------------------

def test_evaluation_runs_are_stored_and_repeatable(client):
    first = client.post("/api/evaluation/runs").get_json()
    second = client.post("/api/evaluation/runs").get_json()
    assert second["evaluation_run_id"] == first["evaluation_run_id"] + 1
    assert first["evaluation"]["metrics"] == second["evaluation"]["metrics"]
    listing = client.get("/api/evaluation/runs").get_json()["runs"]
    assert len(listing) >= 2


def test_evaluation_metrics_are_real_confusion_counts(client):
    metrics = client.post("/api/evaluation/runs").get_json()["evaluation"]["metrics"]
    assert metrics["tp"] + metrics["fn"] == metrics["actual_positive"]
    assert metrics["tp"] + metrics["fp"] == metrics["predicted_positive"]
    assert metrics["tp"] + metrics["fp"] + metrics["fn"] + metrics["tn"] == metrics["total"]


# --- CSV import through the API -----------------------------------------

def test_import_endpoint_accepts_csv_and_reports_result(tmp_path, sample):
    db = str(tmp_path / "api_import.db")
    init_db(db)
    client = create_app(db, csrf_enabled=False).test_client()
    data = io.BytesIO(_csv_bytes(_tx_rows(sample)))
    response = client.post("/api/dataset/import",
                           data={"transactions": (data, "export.csv")}, content_type="multipart/form-data")
    assert response.status_code == 201
    body = response.get_json()
    assert body["import"]["transactions"] == len(sample["transactions"])
    assert body["run"]["run_id"] >= 1


def test_import_endpoint_rejects_non_csv_and_missing_file(tmp_path):
    db = str(tmp_path / "bad_ext.db")
    init_db(db)
    client = create_app(db, csrf_enabled=False).test_client()
    none = client.post("/api/dataset/import", data={}, content_type="multipart/form-data")
    assert none.status_code == 400 and none.is_json
    wrong = client.post("/api/dataset/import", data={"transactions": (io.BytesIO(b"x"), "evil.exe")},
                        content_type="multipart/form-data")
    assert wrong.status_code == 400


def test_upload_file_name_is_sanitised_and_nothing_is_written_outside(tmp_path, sample):
    db = str(tmp_path / "traversal.db")
    init_db(db)
    client = create_app(db, csrf_enabled=False).test_client()
    data = io.BytesIO(_csv_bytes(_tx_rows(sample)))
    response = client.post("/api/dataset/import",
                           data={"transactions": (data, "../../escape.csv")},
                           content_type="multipart/form-data")
    assert response.status_code == 201
    assert response.get_json()["import"]["file_name"] == "escape.csv"
    assert not os.path.exists(tmp_path.parent / "escape.csv")


def test_oversized_upload_is_refused_with_json(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 1)
    db = str(tmp_path / "big.db")
    init_db(db)
    client = create_app(db, csrf_enabled=False).test_client()
    big = io.BytesIO(b"a" * (2 * 1024 * 1024))
    response = client.post("/api/dataset/import", data={"transactions": (big, "big.csv")},
                           content_type="multipart/form-data")
    assert response.status_code == 413
    assert response.is_json


def test_evaluation_status_says_when_labels_are_missing(tmp_path, sample):
    db = str(tmp_path / "status.db")
    init_db(db)
    client = create_app(db, csrf_enabled=False).test_client()
    assert client.get("/api/evaluation/status").get_json()["labels_available"] is False
    import_csv(_csv_bytes(_tx_rows(sample)), "status.csv", db)
    body = client.get("/api/evaluation/status").get_json()
    assert body["labels_available"] is False
    assert "no ground-truth labels" in body["message"]
    seed_standard_dataset(db, seed=42, target_accounts=120)
    assert client.get("/api/evaluation/status").get_json()["labels_available"] is True
