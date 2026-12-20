"""
SQLite database helpers.

SQLite is a single file on disk (data/muleshield.db). No database server
needs to be installed, which keeps setup simple and offline-friendly.
"""
import os
import sqlite3

import config
from database.schema import (CASE_TABLE_STATEMENTS, DATASET_TABLE_STATEMENTS,
                             OPERATIONS_TABLE_STATEMENTS)


def get_connection(db_path=None):
    """Open a connection to the SQLite file.

    db_path is optional. Tests pass a temporary path so they never touch the
    real database file.
    """
    path = db_path or config.DATABASE_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row  # lets us read columns by name
    return conn


def init_db(db_path=None):
    """Create the foundation tables if they do not exist yet.

    Safe to run many times: "IF NOT EXISTS" means existing data is kept.
    Later phases add their own tables here without changing these.
    """
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS app_meta (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        for statement in DATASET_TABLE_STATEMENTS:  # Phase 2 tables
            conn.execute(statement)
        for statement in CASE_TABLE_STATEMENTS:  # Phase 8 tables
            conn.execute(statement)
        for statement in OPERATIONS_TABLE_STATEMENTS:  # schema 3 tables
            conn.execute(statement)
        conn.execute(
            "INSERT OR REPLACE INTO app_meta (key, value) VALUES (?, ?)",
            ("schema_version", config.SCHEMA_VERSION),
        )
        conn.commit()
    finally:
        conn.close()


def read_meta(key, db_path=None):
    """Return the stored value for a key in app_meta, or None if missing."""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT value FROM app_meta WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else None
    finally:
        conn.close()
