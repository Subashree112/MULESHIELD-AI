"""
Security tests for the upgrade: CSRF checks, security headers, session secret,
hostile input, and the safety rules of the command-line tool.

CSRF is switched on for these tests with create_app(..., csrf_enabled=True).
"""
import os
import sqlite3
import subprocess
import sys

import pytest

import config
import security
from app import create_app
from generator.seed import ensure_first_run_data


@pytest.fixture
def secured(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "AUTO_SEED", True)  # conftest turns it off; these tests need sample data
    db = str(tmp_path / "secure.db")
    ensure_first_run_data(db)
    app = create_app(db, csrf_enabled=True)
    return app, app.test_client(), db


def _token(client):
    """Loading a page creates the session token, the same as a browser does."""
    client.get("/")
    with client.session_transaction() as session:
        return session["csrf_token"]


def test_changing_request_without_token_is_refused(secured):
    _, client, _ = secured
    response = client.post("/api/cases", json={"title": "No token", "source_type": "account",
                                              "source_id": "ACC00001"})
    assert response.status_code == 403
    assert response.is_json
    assert "Security check failed" in response.get_json()["error"]


def test_wrong_token_is_refused(secured):
    _, client, _ = secured
    _token(client)
    response = client.post("/api/cases", json={"title": "Bad token", "source_type": "account",
                                              "source_id": "ACC00001"},
                           headers={"X-CSRF-Token": "not-the-token"})
    assert response.status_code == 403


def test_correct_token_allows_the_change(secured):
    _, client, _ = secured
    account = client.get("/api/risk/accounts").get_json()["accounts"][0]["account_id"]
    token = _token(client)
    response = client.post("/api/cases", json={"title": "With token", "source_type": "account",
                                              "source_id": account},
                           headers={"X-CSRF-Token": token})
    assert response.status_code == 201


def test_reading_requests_never_need_a_token(secured):
    _, client, _ = secured
    assert client.get("/api/cases").status_code == 200
    assert client.get("/api/dashboard/summary").status_code == 200


def test_token_check_applies_to_upload_form_field(secured):
    _, client, _ = secured
    token = _token(client)
    import io
    data = {"transactions": (io.BytesIO(b"transaction_id\n"), "x.csv"), "csrf_token": "nope"}
    assert client.post("/api/dataset/import", data=data,
                       content_type="multipart/form-data").status_code == 403


def test_csrf_can_be_disabled_by_setting(tmp_path):
    app = create_app(str(tmp_path / "off.db"), csrf_enabled=False)
    response = app.test_client().post("/api/cases", json={"title": "x"})
    assert response.status_code != 403


def test_security_headers_are_sent(secured):
    _, client, _ = secured
    response = client.get("/")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "same-origin"
    csp = response.headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp
    assert "script-src 'self'" in csp
    assert "unsafe-eval" not in csp and "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]


def test_api_responses_are_not_cached(secured):
    _, client, _ = secured
    assert client.get("/api/dashboard/summary").headers["Cache-Control"] == "no-store"


def test_session_cookie_is_http_only_and_lax(secured):
    app, _, _ = secured
    assert app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert app.config["SESSION_COOKIE_SAMESITE"] == "Lax"


def test_secret_key_is_created_once_and_reused(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SECRET_KEY", None)
    db = str(tmp_path / "keyed.db")
    first = security.resolve_secret_key(db)
    second = security.resolve_secret_key(db)
    assert first == second
    assert len(first) == 64
    assert os.path.exists(tmp_path / "secret_key.txt")


def test_environment_secret_wins(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SECRET_KEY", "from-environment-value-0123456789abcdef")
    assert security.resolve_secret_key(str(tmp_path / "e.db")) == "from-environment-value-0123456789abcdef"
    assert not os.path.exists(tmp_path / "secret_key.txt")


def test_sql_injection_text_is_treated_as_data(secured):
    _, client, _ = secured
    hostile = "ACC00001' OR '1'='1"
    assert client.get(f"/api/risk/accounts/{hostile}").status_code == 404
    assert client.get(f"/api/investigation/accounts/{hostile}").status_code == 404
    response = client.get("/api/timeline", query_string={"account_id": hostile})
    assert response.status_code == 200
    assert response.get_json()["count"] == 0


def test_markup_in_user_text_is_stored_as_plain_text(secured):
    _, client, _ = secured
    account = client.get("/api/risk/accounts").get_json()["accounts"][0]["account_id"]
    token = _token(client)
    payload = "<img src=x onerror=alert(1)>"
    created = client.post("/api/cases", json={"title": payload, "source_type": "account",
                                             "source_id": account},
                          headers={"X-CSRF-Token": token}).get_json()["case"]
    assert created["title"] == payload  # stored exactly; the browser shows it as text
    assert "application/json" in client.get(f"/api/cases/{created['case_id']}").content_type


def test_error_responses_do_not_reveal_tracebacks(secured, monkeypatch):
    app, client, _ = secured
    from cases import service as case_service
    import sqlite3

    def boom(*args, **kwargs):
        raise sqlite3.OperationalError("secret internal detail /home/x/y.db")
    monkeypatch.setattr(case_service, "list_cases", boom)
    app.testing = False
    response = client.get("/api/cases")
    assert response.status_code == 500
    text = response.get_data(as_text=True)
    assert "secret internal detail" not in text
    assert "Traceback" not in text


def test_no_debug_mode(secured):
    app, _, _ = secured
    assert app.debug is False


def _run_cli(args, env_db):
    env = dict(os.environ, MULESHIELD_DB_PATH=env_db, MULESHIELD_AUTO_SEED="0")
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "manage.py")
    return subprocess.run([sys.executable, script] + args, env=env, capture_output=True, text=True,
                          timeout=120)


def test_cli_reset_refuses_without_yes(tmp_path):
    db = str(tmp_path / "cli.db")
    ensure_first_run_data(db)
    result = _run_cli(["reset"], db)
    assert result.returncode == 2
    assert os.path.exists(db)
    assert "--yes" in result.stderr


def test_cli_reset_backs_up_before_deleting(tmp_path):
    db = str(tmp_path / "cli2.db")
    ensure_first_run_data(db)
    result = _run_cli(["reset", "--yes"], db)
    assert result.returncode == 0, result.stderr
    backups = [f for f in os.listdir(tmp_path) if ".backup-" in f]
    assert len(backups) == 1


def test_cli_init_never_overwrites(tmp_path):
    from generator.seed import seed_standard_dataset
    db = str(tmp_path / "cli3.db")
    seed_standard_dataset(db, seed=42, target_accounts=60)
    before = os.path.getsize(db)
    result = _run_cli(["init"], db)
    assert result.returncode == 0
    assert "Nothing was changed" in result.stdout
    assert os.path.getsize(db) >= before - 1  # no reset happened
    conn_check = sqlite3.connect(db)
    assert conn_check.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] > 0
    conn_check.close()


def test_cli_seed_needs_replace_flag(tmp_path):
    db = str(tmp_path / "cli4.db")
    ensure_first_run_data(db)
    result = _run_cli(["seed", "--accounts", "50"], db)
    assert result.returncode == 2
    assert "--replace" in result.stderr


def test_cli_import_refuses_bad_file_with_reasons(tmp_path):
    db = str(tmp_path / "cli5.db")
    bad = tmp_path / "bad.csv"
    bad.write_text("a,b\n1,2\n", encoding="utf-8")
    result = _run_cli(["import", str(bad)], db)
    assert result.returncode == 1
    assert "missing required column" in result.stderr
