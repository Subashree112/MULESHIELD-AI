"""
Phase 9 validation: edge cases, malformed requests, error responses, persistence
across restarts, schema 1 -> 2 migration, cache invalidation on regeneration, and
a dataset-to-case end-to-end workflow.

Every expected value here is stated from the specification, not copied from the
code's current output, so a regression fails the test.

Run with:  python -m pytest -v tests/test_phase9_validation.py
"""
import json
import sqlite3

import pytest

import config
from app import create_app
from cases import service as case_service
from database.db import get_connection, init_db, read_meta


def _db_path(tmp_path, name):
    return str(tmp_path / name)


@pytest.fixture
def generated(tmp_path):
    db = _db_path(tmp_path, "gen.db")
    app = create_app(db)
    client = app.test_client()
    response = client.post("/api/dataset/generate", json={"accounts": 300})
    assert response.status_code == 200
    return {"db": db, "app": app, "client": client}


# --- empty and degenerate datasets ---------------------------------------

def test_empty_database_pages_and_apis_answer_without_crashing(tmp_path):
    client = create_app(_db_path(tmp_path, "empty.db")).test_client()
    for url in ["/", "/dataset", "/graph", "/detection", "/risk", "/evaluation",
                "/investigation", "/timeline", "/cases"]:
        assert client.get(url).status_code == 200, url
    summary = client.get("/api/dashboard/summary").get_json()
    assert summary["cards"]["total_accounts"] == 0
    assert summary["cards"]["suspicious_accounts"] == 0
    assert client.get("/api/risk/accounts").get_json()["accounts"] == []
    assert client.get("/api/investigation/networks").get_json()["networks"] == []
    assert client.get("/api/cases").get_json()["cases"] == []


def test_zero_transactions_do_not_break_analysis(generated):
    conn = get_connection(generated["db"])
    with conn:
        conn.execute("DELETE FROM transactions")
    conn.close()
    # The test edits the database directly, so drop cached results the way the app does after a change.
    from app import clear_all_caches
    clear_all_caches()
    client = generated["client"]
    assert client.get("/api/dashboard/summary").status_code == 200
    assert client.get("/api/risk/accounts").status_code == 200
    assert client.get("/api/investigation/networks").get_json()["networks"] == []
    assert client.get("/api/graph/data").status_code == 200


def test_account_with_no_transactions_still_has_a_risk_answer(generated):
    client = generated["client"]
    accounts = client.get("/api/dataset/accounts").get_json()
    rows = accounts.get("accounts") or accounts.get("rows") or []
    assert rows, "generated dataset should contain accounts"
    account_id = rows[0]["account_id"]
    response = client.get(f"/api/risk/accounts/{account_id}")
    assert response.status_code in (200, 404)
    if response.status_code == 200:
        body = response.get_json()
        assert 0 <= body["score"] <= 100


def test_huge_amounts_stay_finite_and_serialisable(generated):
    conn = get_connection(generated["db"])
    with conn:
        conn.execute("UPDATE transactions SET amount = 999999999999.99 WHERE rowid % 7 = 0")
    conn.close()
    response = generated["client"].get("/api/dashboard/summary")
    assert response.status_code == 200
    # Rejects NaN and Infinity, which are not valid JSON.
    json.loads(response.data, parse_constant=lambda c: pytest.fail(f"non-finite value {c}"))


# --- invalid identifiers and malformed requests ------------------------

@pytest.mark.parametrize("url", [
    "/api/cases/CASE-19990101-000000",
    "/api/cases/not-a-case",
    "/api/investigation/networks/N-9999",
    "/api/investigation/accounts/ZZ-DOES-NOT-EXIST",
    "/api/risk/accounts/ZZ-DOES-NOT-EXIST",
])
def test_unknown_identifiers_return_json_404(generated, url):
    response = generated["client"].get(url)
    assert response.status_code == 404
    assert response.is_json
    assert "error" in response.get_json()


def test_unknown_api_route_returns_json_404(generated):
    response = generated["client"].get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.is_json


def test_create_case_with_non_json_body_is_400(generated):
    response = generated["client"].post("/api/cases", data="not json", content_type="text/plain")
    assert response.status_code == 400
    assert response.is_json


def test_create_case_with_list_body_is_400(generated):
    response = generated["client"].post("/api/cases", json=[1, 2, 3])
    assert response.status_code == 400


def test_invalid_timeline_pattern_is_400(generated):
    response = generated["client"].get("/api/timeline?pattern=made_up")
    assert response.status_code == 400


def test_invalid_timeline_limit_is_rejected_or_clamped(generated):
    response = generated["client"].get("/api/timeline?limit=abc")
    assert response.status_code in (200, 400)
    assert response.is_json


def test_unknown_status_value_is_400(generated):
    client = generated["client"]
    case = _new_case(client, _first_account(client), "Edge")
    response = client.post(f"/api/cases/{case['case_id']}/status", json={"status": "deleted"})
    assert response.status_code == 400


# --- case workflow edge cases -------------------------------------------

def _first_account(client):
    return client.get("/api/risk/accounts").get_json()["accounts"][0]["account_id"]


def _new_case(client, account_id, title="Edge case"):
    response = client.post("/api/cases", json={"title": title, "source_type": "account",
                                              "source_id": account_id})
    assert response.status_code == 201
    return response.get_json()["case"]


def test_invalid_transition_is_409_and_same_status_is_400(generated):
    client = generated["client"]
    case = _new_case(client, _first_account(client))
    cid = case["case_id"]
    assert client.post(f"/api/cases/{cid}/status", json={"status": "closed"}).status_code == 200
    assert client.post(f"/api/cases/{cid}/status", json={"status": "escalated"}).status_code == 409
    assert client.post(f"/api/cases/{cid}/status", json={"status": "closed"}).status_code == 400


def test_reopen_closed_case_is_allowed_and_logged(generated):
    client = generated["client"]
    cid = _new_case(client, _first_account(client))["case_id"]
    client.post(f"/api/cases/{cid}/status", json={"status": "closed"})
    response = client.post(f"/api/cases/{cid}/status", json={"status": "open"})
    assert response.status_code == 200
    events = [e["event_type"] for e in client.get(f"/api/cases/{cid}").get_json()["events"]]
    assert "status_changed" in events


def test_empty_note_is_rejected(generated):
    client = generated["client"]
    cid = _new_case(client, _first_account(client))["case_id"]
    assert client.post(f"/api/cases/{cid}/notes", json={"note": "   "}).status_code == 400
    assert client.post(f"/api/cases/{cid}/notes", json={}).status_code == 400


def test_duplicate_evidence_is_not_added_twice(generated):
    client = generated["client"]
    account = _first_account(client)
    cid = _new_case(client, account)["case_id"]
    body = {"link_type": "account", "ref_id": account}
    client.post(f"/api/cases/{cid}/evidence", json=body)
    client.post(f"/api/cases/{cid}/evidence", json=body)
    detail = client.get(f"/api/cases/{cid}").get_json()
    matches = [l for l in detail["links"] if l["ref_id"] == account and l["link_type"] == "account"]
    assert len(matches) == 1


def test_evidence_that_does_not_exist_is_refused(generated):
    client = generated["client"]
    cid = _new_case(client, _first_account(client))["case_id"]
    response = client.post(f"/api/cases/{cid}/evidence",
                           json={"link_type": "account", "ref_id": "ZZ-FAKE"})
    assert response.status_code == 404


def test_two_cases_from_same_source_get_distinct_ids(generated):
    client = generated["client"]
    account = _first_account(client)
    first = _new_case(client, account, "First")["case_id"]
    second = _new_case(client, account, "Second")["case_id"]
    assert first != second


def test_case_snapshot_survives_regeneration_and_restart(tmp_path):
    db = _db_path(tmp_path, "persist.db")
    app = create_app(db)
    client = app.test_client()
    assert client.post("/api/dataset/generate", json={"accounts": 300}).status_code == 200
    account = _first_account(client)
    cid = _new_case(client, account, "Keep me")["case_id"]
    before = client.get(f"/api/cases/{cid}").get_json()
    snapshot_before = json.dumps(before.get("snapshot"), sort_keys=True)

    # Regenerate the dataset in the same database file.
    assert client.post("/api/dataset/generate", json={"accounts": 400}).status_code == 200

    # Restart: a fresh app on the same file.
    fresh = create_app(db).test_client()
    after = fresh.get(f"/api/cases/{cid}")
    assert after.status_code == 200
    body = after.get_json()
    assert body["case"]["title"] == "Keep me"
    assert json.dumps(body.get("snapshot"), sort_keys=True) == snapshot_before


def test_regeneration_refreshes_risk_and_evaluation(tmp_path):
    """Regression: risk and evaluation caches must not serve the previous dataset."""
    db = _db_path(tmp_path, "cache.db")
    client = create_app(db).test_client()
    client.post("/api/dataset/generate", json={"accounts": 300})
    first_risk = client.get("/api/risk/summary").get_json()["summary"]["accounts_scored"]
    first_eval = client.get("/api/evaluation/report.json").get_json()
    client.post("/api/dataset/generate", json={"accounts": 900})
    second_risk = client.get("/api/risk/summary").get_json()["summary"]["accounts_scored"]
    second_eval = client.get("/api/evaluation/report.json").get_json()
    assert second_risk != first_risk
    assert json.dumps(second_eval, sort_keys=True) != json.dumps(first_eval, sort_keys=True)


# --- migration and database errors -------------------------------------

def test_schema_1_database_migrates_without_losing_data(tmp_path):
    db = _db_path(tmp_path, "schema1.db")
    # Build a current dataset, then turn the file into a schema-1 database by
    # removing the case tables and recording version 1.
    create_app(db).test_client().post("/api/dataset/generate", json={"accounts": 300})
    conn = get_connection(db)
    with conn:
        conn.execute("DROP TABLE IF EXISTS case_events")
        conn.execute("DROP TABLE IF EXISTS case_links")
        conn.execute("DROP TABLE IF EXISTS cases")
        conn.execute("UPDATE app_meta SET value = '1' WHERE key = 'schema_version'")
    before = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    conn.close()

    client = create_app(db).test_client()
    assert client.get("/api/dataset/summary").status_code == 200
    conn = get_connection(db)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    after = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    conn.close()
    assert {"cases", "case_links", "case_events"} <= tables
    assert after == before
    assert read_meta("schema_version", db) == config.SCHEMA_VERSION == "3"


def test_init_db_is_idempotent(tmp_path):
    db = _db_path(tmp_path, "idem.db")
    init_db(db)
    init_db(db)
    assert read_meta("schema_version", db) == "3"


def test_unexpected_database_error_returns_json_500(generated, monkeypatch):
    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error (simulated)")
    monkeypatch.setattr(case_service, "list_cases", broken)
    client = generated["client"]
    client.application.testing = False
    response = client.get("/api/cases")
    assert response.status_code == 500
    assert response.is_json
    body = response.get_json()
    assert "error" in body
    assert "Traceback" not in response.get_data(as_text=True)
    client.application.testing = True


# --- export and rendering safety ---------------------------------------

def test_markup_in_notes_is_stored_as_text_and_exported_safely(generated):
    client = generated["client"]
    cid = _new_case(client, _first_account(client))["case_id"]
    payload = "<script>alert('x')</script> & <b>bold</b>"
    assert client.post(f"/api/cases/{cid}/notes", json={"note": payload}).status_code == 201
    detail = client.get(f"/api/cases/{cid}").get_json()
    assert any(payload in json.dumps(n) for n in detail["notes"])
    pdf = client.get(f"/api/cases/{cid}/report.pdf")
    assert pdf.status_code == 200 and pdf.data.startswith(b"%PDF")
    report = client.get(f"/api/cases/{cid}/report.json")
    assert report.status_code == 200
    assert "simulat" in report.get_data(as_text=True).lower()


def test_debug_mode_is_off_in_application_config(generated):
    assert generated["app"].debug is False
    assert generated["app"].config.get("DEBUG") in (False, None)


def test_api_responses_are_not_html_for_errors(generated):
    client = generated["client"]
    for url in ["/api/cases/CASE-19990101-000000", "/api/timeline?pattern=bad"]:
        response = client.get(url)
        assert response.status_code >= 400
        assert response.is_json
