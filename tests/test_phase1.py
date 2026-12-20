"""
Phase 1 tests: configuration, database foundation and web server.

Run with:  python -m pytest -v
Every test uses a temporary database, so the real data folder is never changed.
"""
import os
import sqlite3

import pytest

import config
from app import create_app
from database.db import get_connection, init_db, read_meta


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "test.db")


@pytest.fixture
def client(db_path):
    app = create_app(db_path)
    app.config["TESTING"] = True
    with app.test_client() as test_client:
        yield test_client


def test_config_paths_are_inside_project():
    """Paths must be relative to the project so it runs from any folder."""
    assert os.path.isabs(config.BASE_DIR)
    assert config.DATABASE_PATH.startswith(config.BASE_DIR)


def test_config_marks_project_as_simulation():
    """The simulation label is a project rule and must never be removed."""
    assert "SIMULATION" in config.SIMULATION_NOTICE.upper()
    assert "synthetic" in config.SIMULATION_NOTICE.lower()


def test_init_db_creates_meta_table(db_path):
    init_db(db_path)
    conn = sqlite3.connect(db_path)
    tables = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")]
    conn.close()
    assert "app_meta" in tables


def test_init_db_is_safe_to_run_twice(db_path):
    init_db(db_path)
    init_db(db_path)  # must not crash or wipe data
    assert read_meta("schema_version", db_path) == config.SCHEMA_VERSION


def test_get_connection_returns_named_columns(db_path):
    init_db(db_path)
    conn = get_connection(db_path)
    row = conn.execute("SELECT key, value FROM app_meta LIMIT 1").fetchone()
    conn.close()
    assert row["key"] == "schema_version"  # access by column name works


def test_index_page_loads_with_simulation_label(client):
    response = client.get("/")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "MULESHIELD AI" in html
    assert "data-source" in html  # discreet data-source label replaces the banner
    assert "SIMULATION AND RISK-ANALYSIS PROTOTYPE" not in html  # banner removed from every page


def test_health_endpoint_reports_ok(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.get_json()
    assert data["status"] == "ok"
    assert data["database"] == "connected"
    assert data["schema_version"] == config.SCHEMA_VERSION
    assert data["mode"] == "simulation"


def test_unknown_page_returns_404(client):
    assert client.get("/this-page-does-not-exist").status_code == 404
