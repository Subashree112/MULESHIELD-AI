"""
Phase 8 tests: investigation cases, evidence traceability, status workflow, notes,
the case dashboard, and JSON/PDF reports.

Evidence is checked against detector output recalculated here, so a case that copied
the wrong thing, or invented an item, fails the tests.

Run with:  python -m pytest -v tests/test_phase8_cases.py
"""
import json
import pathlib
import re
import sqlite3

import pytest

import config
from app import create_app
from cases import service as case_service
from cases.report import report_dict
from database.db import get_connection, init_db
from engine import detection_service, investigation_service

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
CASE_ID_PATTERN = re.compile(r"^CASE-\d{8}-[0-9A-F]{6}$")


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    db = str(tmp_path_factory.mktemp("phase8") / "p8.db")
    app = create_app(db)
    client = app.test_client()
    assert client.post("/api/dataset/generate", json={"accounts": 300}).status_code == 200
    return {"db": db, "app": app, "client": client}


@pytest.fixture(scope="module")
def network_id(env):
    return env["client"].get("/api/investigation/networks").get_json()["networks"][0]["network_id"]


@pytest.fixture(scope="module")
def network_case(env, network_id):
    response = env["client"].post("/api/cases", json={"source_type": "network", "source_id": network_id})
    assert response.status_code == 201
    return response.get_json()


@pytest.fixture
def client(env):
    return env["client"]


def _scalar(db, sql, params=()):
    conn = get_connection(db)
    try:
        return conn.execute(sql, params).fetchone()[0]
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Schema, persistence and migration
# ----------------------------------------------------------------------
def test_case_tables_exist_and_version_is_two(env):
    conn = get_connection(env["db"])
    try:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()
    assert {"cases", "case_links", "case_events"} <= names
    assert config.SCHEMA_VERSION == "3"


def test_init_db_twice_keeps_existing_cases(env, network_case):
    init_db(env["db"])
    init_db(env["db"])
    detail = case_service.get_case(network_case["case"]["case_id"], env["db"])
    assert detail["case"]["case_id"] == network_case["case"]["case_id"]


def test_cases_survive_a_restart_of_the_app(env, network_case):
    fresh = create_app(env["db"]).test_client()
    body = fresh.get(f"/api/cases/{network_case['case']['case_id']}").get_json()
    assert body["case"]["title"] == network_case["case"]["title"]


def test_phase_one_to_seven_tables_are_untouched(env):
    assert _scalar(env["db"], "SELECT COUNT(*) FROM transactions") > 0
    assert _scalar(env["db"], "SELECT COUNT(*) FROM evaluation_labels") > 0


# ----------------------------------------------------------------------
# Case IDs
# ----------------------------------------------------------------------
def test_case_id_format(network_case):
    assert CASE_ID_PATTERN.match(network_case["case"]["case_id"])


def test_database_refuses_a_duplicate_case_id(env, network_case):
    cid = network_case["case"]["case_id"]
    conn = get_connection(env["db"])
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO cases (case_id, title, severity, status, source_type, source_id, "
                         "created_at, updated_at, snapshot) VALUES (?, 'dup', 'low', 'open', 'account', 'ACC1', "
                         "'2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', '{}')", (cid,))
    finally:
        conn.close()


def test_id_collision_is_retried(env, monkeypatch):
    """If the first random suffix is already taken for today, the next one is used."""
    from datetime import datetime, timezone
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    taken = f"CASE-{stamp}-AAAAAA"
    free = f"CASE-{stamp}-BBBBBB"
    conn = get_connection(env["db"])
    try:
        conn.execute("INSERT OR IGNORE INTO cases (case_id, title, severity, status, source_type, source_id, "
                     "created_at, updated_at, snapshot) VALUES (?, 'taken', 'low', 'open', 'account', 'ACC1', "
                     "'2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', '{}')", (taken,))
        conn.commit()
        values = iter(["AAAAAA", "BBBBBB"])
        monkeypatch.setattr(case_service.secrets, "token_hex", lambda n: next(values))
        assert case_service._new_case_id(conn) == free
    finally:
        conn.close()


# ----------------------------------------------------------------------
# Creation and evidence integrity
# ----------------------------------------------------------------------
def test_network_case_defaults_and_links(network_case, env, network_id):
    case = network_case["case"]
    assert case["status"] == "open"
    assert case["severity"] in case_service.SEVERITIES
    assert case["source_type"] == "network" and case["source_id"] == network_id
    detection = detection_service.get_detection({}, env["db"])
    net = next(n for n in detection["networks"] if n["network_id"] == network_id)
    link_types = {(l["link_type"], l["ref_id"]) for l in network_case["links"]}
    assert ("network", network_id) in link_types
    for fid in net["finding_ids"]:
        assert ("finding", fid) in link_types
    for account in net["involved_accounts"]:
        assert ("account", account) in link_types


def test_evidence_is_an_exact_copy_of_detector_output(env, network_case):
    detection = detection_service.get_detection({}, env["db"])
    by_id = {f["finding_id"]: f for f in detection["findings"]}
    for link in network_case["links"]:
        if link["link_type"] == "finding":
            assert link["data"] == by_id[link["ref_id"]]
            assert link["source"].startswith("detection")


def test_transaction_evidence_matches_database_row(env, network_case):
    for link in network_case["links"]:
        if link["link_type"] == "transaction":
            row = _row(env["db"], "SELECT * FROM transactions WHERE transaction_id = ?", link["ref_id"])
            assert link["data"]["amount"] == row["amount"]
            assert link["data"]["timestamp"] == row["timestamp"]


def test_every_link_records_capture_time_and_explanation(network_case):
    for link in network_case["links"]:
        assert link["captured_at"]
        assert link["explanation"]


def test_account_case_warns_about_existing_open_case(env, client):
    account = client.get("/api/risk/accounts?limit=1").get_json()["accounts"][0]["account_id"]
    first = client.post("/api/cases", json={"source_type": "account", "source_id": account})
    assert first.status_code == 201
    second = client.post("/api/cases", json={"source_type": "account", "source_id": account})
    assert second.status_code == 201
    assert second.get_json()["warnings"], "second open case for the same account should warn"


def test_create_case_rejects_bad_input(client):
    assert client.post("/api/cases", json={"source_type": "bank", "source_id": "X"}).status_code == 400
    assert client.post("/api/cases", json={"source_type": "account", "source_id": "bad id!"}).status_code == 400
    assert client.post("/api/cases", json={"source_type": "account", "source_id": "ACC99999"}).status_code == 400
    assert client.post("/api/cases", json={"source_type": "network", "source_id": "N-9999"}).status_code == 400
    assert client.post("/api/cases", data="not json", content_type="text/plain").status_code == 400
    response = client.post("/api/cases", json={"source_type": "network", "source_id": "N-0001", "title": "ab"})
    assert response.status_code == 400
    response = client.post("/api/cases", json={"source_type": "network", "source_id": "N-0001",
                                               "severity": "extreme"})
    assert response.status_code == 400


def test_title_with_markup_is_stored_as_text(client, network_id):
    title = "Review <b>&amp; check</b>"
    response = client.post("/api/cases", json={"source_type": "network", "source_id": network_id, "title": title})
    assert response.status_code == 201
    assert response.get_json()["case"]["title"] == title


# ----------------------------------------------------------------------
# Status workflow
# ----------------------------------------------------------------------
def _new_open(client, network_id):
    return client.post("/api/cases", json={"source_type": "network", "source_id": network_id}).get_json()["case"]["case_id"]


def test_status_transitions(client, network_id):
    cid = _new_open(client, network_id)
    assert client.post(f"/api/cases/{cid}/status", json={"status": "under_investigation"}).status_code == 200
    assert client.post(f"/api/cases/{cid}/status", json={"status": "escalated"}).status_code == 200
    assert client.post(f"/api/cases/{cid}/status", json={"status": "closed"}).status_code == 200
    closed = client.get(f"/api/cases/{cid}").get_json()["case"]
    assert closed["status"] == "closed" and closed["closed_at"]


def test_forbidden_transition_is_rejected_with_409(client, network_id):
    cid = _new_open(client, network_id)
    client.post(f"/api/cases/{cid}/status", json={"status": "closed"})
    response = client.post(f"/api/cases/{cid}/status", json={"status": "escalated"})
    assert response.status_code == 409
    assert "closed" in response.get_json()["error"]


def test_same_status_and_unknown_status_are_400(client, network_id):
    cid = _new_open(client, network_id)
    assert client.post(f"/api/cases/{cid}/status", json={"status": "open"}).status_code == 400
    assert client.post(f"/api/cases/{cid}/status", json={"status": "archived"}).status_code == 400


def test_reopen_closed_case_and_log_it(client, network_id):
    cid = _new_open(client, network_id)
    client.post(f"/api/cases/{cid}/status", json={"status": "closed"})
    response = client.post(f"/api/cases/{cid}/status", json={"status": "open"})
    assert response.status_code == 200
    kinds = [e["event_type"] for e in response.get_json()["events"]]
    assert kinds[-1] == "reopened"
    assert kinds.count("status_changed") >= 1


def test_status_change_is_logged_with_timestamp(client, network_id):
    cid = _new_open(client, network_id)
    client.post(f"/api/cases/{cid}/status", json={"status": "escalated"})
    events = client.get(f"/api/cases/{cid}").get_json()["events"]
    last = events[-1]
    assert last["event_type"] == "status_changed"
    assert last["created_at"].endswith("Z")
    assert last["message"] == "Status changed from open to escalated."


# ----------------------------------------------------------------------
# Notes and edits
# ----------------------------------------------------------------------
def test_notes_are_stored_in_order(client, network_id):
    cid = _new_open(client, network_id)
    client.post(f"/api/cases/{cid}/notes", json={"note": "First note"})
    client.post(f"/api/cases/{cid}/notes", json={"note": "Second note"})
    notes = client.get(f"/api/cases/{cid}").get_json()["notes"]
    assert [n["message"] for n in notes] == ["First note", "Second note"]


def test_note_validation(client, network_id):
    cid = _new_open(client, network_id)
    assert client.post(f"/api/cases/{cid}/notes", json={"note": "   "}).status_code == 400
    assert client.post(f"/api/cases/{cid}/notes", json={"note": "x" * 1001}).status_code == 400
    assert client.post(f"/api/cases/{cid}/notes", json={}).status_code == 400
    assert client.post("/api/cases/CASE-19000101-000000/notes", json={"note": "hi"}).status_code == 404


def test_patch_updates_fields_and_logs_changes(client, network_id):
    cid = _new_open(client, network_id)
    body = client.patch(f"/api/cases/{cid}", json={"title": "Renamed review", "severity": "high"}).get_json()
    assert body["case"]["title"] == "Renamed review"
    assert body["case"]["severity"] == "high"
    messages = [e["message"] for e in body["events"] if e["event_type"] == "updated"]
    assert any("title" in m for m in messages) and any("severity" in m for m in messages)


def test_patch_without_changes_is_400(client, network_id):
    cid = _new_open(client, network_id)
    assert client.patch(f"/api/cases/{cid}", json={}).status_code == 400
    assert client.patch(f"/api/cases/{cid}", json={"status": "closed"}).status_code == 400


# ----------------------------------------------------------------------
# Evidence attached later
# ----------------------------------------------------------------------
def test_fabricated_evidence_is_refused(client, network_id):
    cid = _new_open(client, network_id)
    assert client.post(f"/api/cases/{cid}/evidence", json={"link_type": "finding", "ref_id": "F-9999"}).status_code == 404
    assert client.post(f"/api/cases/{cid}/evidence",
                       json={"link_type": "transaction", "ref_id": "TXN99999999"}).status_code == 404
    assert client.post(f"/api/cases/{cid}/evidence", json={"link_type": "network", "ref_id": "N-9999"}).status_code == 404
    assert client.post(f"/api/cases/{cid}/evidence", json={"link_type": "account", "ref_id": "ACC99999"}).status_code == 404
    assert client.post(f"/api/cases/{cid}/evidence", json={"link_type": "email", "ref_id": "x"}).status_code == 400


def test_transaction_outside_any_finding_is_refused(env, client, network_id):
    cid = _new_open(client, network_id)
    detection = detection_service.get_detection({}, env["db"])
    flagged = {t for f in detection["findings"] for t in f["transaction_ids"]}
    outside = _row(env["db"], "SELECT transaction_id FROM transactions WHERE transaction_id NOT IN "
                   "(" + ",".join("?" * len(flagged)) + ") LIMIT 1", *sorted(flagged)) if flagged else None
    assert outside is not None
    response = client.post(f"/api/cases/{cid}/evidence",
                           json={"link_type": "transaction", "ref_id": outside["transaction_id"]})
    assert response.status_code == 404


def test_attaching_a_real_finding_adds_it_once(env, client, network_id):
    cid = _new_open(client, network_id)
    detection = detection_service.get_detection({}, env["db"])
    fid = detection["findings"][0]["finding_id"]
    first = client.post(f"/api/cases/{cid}/evidence", json={"link_type": "finding", "ref_id": fid})
    second = client.post(f"/api/cases/{cid}/evidence", json={"link_type": "finding", "ref_id": fid})
    assert first.status_code == 201 and second.status_code == 201
    links = [l for l in second.get_json()["links"] if l["ref_id"] == fid and l["link_type"] == "finding"]
    assert len(links) == 1
    events = [e for e in second.get_json()["events"] if e["event_type"] == "evidence_added"]
    assert len(events) == 1


def test_attached_transaction_is_flagged_transaction(env, client, network_id):
    cid = _new_open(client, network_id)
    detection = detection_service.get_detection({}, env["db"])
    tid = detection["findings"][0]["transaction_ids"][0]
    response = client.post(f"/api/cases/{cid}/evidence", json={"link_type": "transaction", "ref_id": tid})
    assert response.status_code == 201
    assert any(l["ref_id"] == tid for l in response.get_json()["links"])


# ----------------------------------------------------------------------
# Listing, filtering and the case dashboard
# ----------------------------------------------------------------------
def test_list_filters(client, network_id):
    cid = _new_open(client, network_id)
    client.patch(f"/api/cases/{cid}", json={"severity": "critical"})
    crit = client.get("/api/cases?severity=critical").get_json()
    assert any(c["case_id"] == cid for c in crit["cases"])
    assert all(c["severity"] == "critical" for c in crit["cases"])
    by_text = client.get(f"/api/cases?q={cid[-6:]}").get_json()
    assert any(c["case_id"] == cid for c in by_text["cases"])
    today = client.get("/api/cases?date_from=2000-01-01&date_to=2999-12-31").get_json()
    assert today["count"] == client.get("/api/cases").get_json()["count"]


def test_list_rejects_bad_filters(client):
    assert client.get("/api/cases?status=bogus").status_code == 400
    assert client.get("/api/cases?date_from=yesterday").status_code == 400
    assert client.get("/api/cases?limit=many").status_code == 400
    assert client.get("/api/cases?q=" + "x" * 81).status_code == 400


def test_pagination_and_stable_count(client):
    total = client.get("/api/cases").get_json()["count"]
    page = client.get("/api/cases?limit=1&offset=0").get_json()
    assert page["count"] == total and len(page["cases"]) == min(1, total)


def test_case_summary_matches_database(env, client):
    summary = client.get("/api/cases/summary").get_json()
    assert summary["total"] == _scalar(env["db"], "SELECT COUNT(*) FROM cases")
    assert summary["open"] == _scalar(env["db"],
                                      "SELECT COUNT(*) FROM cases WHERE status IN ('open','under_investigation')")
    assert summary["closed"] == _scalar(env["db"], "SELECT COUNT(*) FROM cases WHERE status='closed'")
    assert summary["critical_open"] == _scalar(
        env["db"], "SELECT COUNT(*) FROM cases WHERE severity='critical' AND status!='closed'")
    assert len(summary["recent_activity"]) <= 10


def test_unknown_case_is_404(client):
    assert client.get("/api/cases/CASE-19000101-000000").status_code == 404
    assert client.patch("/api/cases/CASE-19000101-000000", json={"title": "abc"}).status_code == 404


# ----------------------------------------------------------------------
# Reports
# ----------------------------------------------------------------------
def test_json_report_structure(env, client, network_case):
    cid = network_case["case"]["case_id"]
    response = client.get(f"/api/cases/{cid}/report.json")
    assert response.status_code == 200
    assert response.mimetype == "application/json"
    assert f'filename="{cid}-report.json"' in response.headers["Content-Disposition"]
    body = json.loads(response.data)
    for key in ("disclaimer", "simulation_notice", "case", "summary", "detected_patterns", "linked_accounts",
                "transaction_flow", "timeline", "evidence", "investigator_notes", "activity_log",
                "limitations", "conclusions"):
        assert key in body
    assert "SIMULATION" in body["disclaimer"]
    assert "does not conclude" in body["disclaimer"]
    assert body["detected_patterns"]["note"].startswith("Output of the transparent rules")


def test_json_report_reflects_stored_notes_and_evidence(client, network_id):
    cid = _new_open(client, network_id)
    client.post(f"/api/cases/{cid}/notes", json={"note": "Reported note"})
    report = report_dict(cid, client.application.config.get("DB_PATH") or None) if False else None
    body = json.loads(client.get(f"/api/cases/{cid}/report.json").data)
    assert [n["note"] for n in body["investigator_notes"]] == ["Reported note"]
    assert body["evidence"], "a network case carries evidence"
    assert body["conclusions"]["system"].startswith("The system does not draw conclusions")


def test_timeline_in_report_is_chronological(client, network_case):
    body = json.loads(client.get(f"/api/cases/{network_case['case']['case_id']}/report.json").data)
    stamps = [t["timestamp"] for t in body["timeline"]]
    assert stamps == sorted(stamps)


def test_pdf_report_is_valid_pdf(client, network_case):
    cid = network_case["case"]["case_id"]
    response = client.get(f"/api/cases/{cid}/report.pdf")
    assert response.status_code == 200
    assert response.mimetype == "application/pdf"
    assert response.data.startswith(b"%PDF-")
    assert response.data.rstrip().endswith(b"%%EOF")
    assert len(response.data) > 2000
    assert f'filename="{cid}-report.pdf"' in response.headers["Content-Disposition"]


def test_pdf_handles_markup_characters_and_empty_case(client, network_id):
    cid = _new_open(client, network_id)
    client.patch(f"/api/cases/{cid}", json={"title": "A <tag> & \"quotes\" test", "description": "x & <y>"})
    response = client.get(f"/api/cases/{cid}/report.pdf")
    assert response.status_code == 200 and response.data.startswith(b"%PDF-")


def test_report_404_for_unknown_case(client):
    assert client.get("/api/cases/CASE-19000101-000000/report.pdf").status_code == 404
    assert client.get("/api/cases/CASE-19000101-000000/report.json").status_code == 404


# ----------------------------------------------------------------------
# Pages and guards
# ----------------------------------------------------------------------
def test_case_pages_render(client, network_case):
    cid = network_case["case"]["case_id"]
    assert client.get("/cases").status_code == 200
    page = client.get(f"/cases/{cid}")
    assert page.status_code == 200
    assert cid in page.get_data(as_text=True)


def test_case_scripts_are_served(client):
    for path in ["/static/js/cases.js", "/static/js/case.js", "/static/css/cases.css"]:
        assert client.get(path).status_code == 200, path


def test_case_js_uses_text_not_html():
    for name in ("cases.js", "case.js"):
        source = (PROJECT_ROOT / "static" / "js" / name).read_text(encoding="utf-8")
        assert "innerHTML" not in source


def test_case_code_does_not_use_evaluation_labels():
    for path in (PROJECT_ROOT / "cases").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "evaluation_labels" not in text, path.name
        assert "evaluation" not in text.lower(), path.name


def _row(db, sql, *params):
    conn = get_connection(db)
    try:
        return conn.execute(sql, params).fetchone()
    finally:
        conn.close()
