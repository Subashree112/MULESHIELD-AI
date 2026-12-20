"""
Table definitions for the synthetic dataset (Phase 2).

Every statement uses "IF NOT EXISTS", so running it again never deletes data.
"""

DATASET_TABLE_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS banks (
        bank_id   TEXT PRIMARY KEY,
        bank_code TEXT NOT NULL,
        bank_name TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS customers (
        customer_id   TEXT PRIMARY KEY,
        customer_name TEXT NOT NULL,
        customer_type TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS accounts (
        account_id   TEXT PRIMARY KEY,
        customer_id  TEXT NOT NULL REFERENCES customers(customer_id),
        bank_id      TEXT NOT NULL REFERENCES banks(bank_id),
        account_type TEXT NOT NULL,
        opened_on    TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS transactions (
        transaction_id      TEXT PRIMARY KEY,
        sender_account_id   TEXT NOT NULL REFERENCES accounts(account_id),
        receiver_account_id TEXT NOT NULL REFERENCES accounts(account_id),
        sender_bank_id      TEXT NOT NULL,
        receiver_bank_id    TEXT NOT NULL,
        amount              REAL NOT NULL,
        currency            TEXT NOT NULL,
        timestamp           TEXT NOT NULL,
        status              TEXT NOT NULL,
        channel             TEXT NOT NULL
    )
    """,
    # Ground-truth labels written by the generator. They are for EVALUATION
    # ONLY (Phase 6). The detection engine must never read this table.
    """
    CREATE TABLE IF NOT EXISTS evaluation_labels (
        account_id   TEXT PRIMARY KEY REFERENCES accounts(account_id),
        scenario     TEXT NOT NULL,
        pattern      TEXT NOT NULL,
        is_suspicious INTEGER NOT NULL CHECK (is_suspicious IN (0, 1))
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_txn_sender ON transactions(sender_account_id)",
    "CREATE INDEX IF NOT EXISTS idx_txn_receiver ON transactions(receiver_account_id)",
    "CREATE INDEX IF NOT EXISTS idx_txn_timestamp ON transactions(timestamp)",
    "CREATE INDEX IF NOT EXISTS idx_accounts_bank ON accounts(bank_id)",
)


# Phase 8: investigation cases. Added with IF NOT EXISTS, so existing data is kept.
CASE_TABLE_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS cases (
        case_id     TEXT PRIMARY KEY,
        title       TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        severity    TEXT NOT NULL,
        status      TEXT NOT NULL,
        source_type TEXT NOT NULL,
        source_id   TEXT NOT NULL,
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL,
        closed_at   TEXT,
        snapshot    TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS case_links (
        link_id        INTEGER PRIMARY KEY AUTOINCREMENT,
        case_id        TEXT NOT NULL,
        link_type      TEXT NOT NULL,
        ref_id         TEXT NOT NULL,
        account_id     TEXT,
        transaction_id TEXT,
        source         TEXT NOT NULL,
        explanation    TEXT NOT NULL,
        captured_at    TEXT NOT NULL,
        data           TEXT NOT NULL,
        UNIQUE (case_id, link_type, ref_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS case_events (
        event_id   INTEGER PRIMARY KEY AUTOINCREMENT,
        case_id    TEXT NOT NULL,
        event_type TEXT NOT NULL,
        message    TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_cases_status ON cases (status)",
    "CREATE INDEX IF NOT EXISTS idx_cases_severity ON cases (severity)",
    "CREATE INDEX IF NOT EXISTS idx_cases_created ON cases (created_at)",
    "CREATE INDEX IF NOT EXISTS idx_case_events_case ON case_events (case_id, event_id)",
]

# Phase 10 (schema 3): import history, stored detection runs, analyst review,
# and evaluation runs. All statements use IF NOT EXISTS, so upgrading an existing
# database keeps every row that is already stored.
OPERATIONS_TABLE_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS dataset_imports (
        import_id      INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at     TEXT NOT NULL,
        source         TEXT NOT NULL CHECK (source IN ('generated', 'csv')),
        file_name      TEXT NOT NULL,
        file_sha256    TEXT NOT NULL,
        account_count  INTEGER NOT NULL,
        transaction_count INTEGER NOT NULL,
        rejected_rows  INTEGER NOT NULL DEFAULT 0,
        is_active      INTEGER NOT NULL DEFAULT 0,
        details        TEXT NOT NULL DEFAULT '{}'
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_imports_hash ON dataset_imports(file_sha256)
    """,
    """
    CREATE TABLE IF NOT EXISTS detection_runs (
        run_id          INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at      TEXT NOT NULL,
        dataset_import_id INTEGER REFERENCES dataset_imports(import_id),
        config_json     TEXT NOT NULL,
        flagged_accounts INTEGER NOT NULL,
        network_count   INTEGER NOT NULL,
        finding_count   INTEGER NOT NULL,
        flagged_transactions INTEGER NOT NULL,
        flagged_volume  REAL NOT NULL,
        summary_json    TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS detection_alerts (
        alert_id        INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id          INTEGER NOT NULL REFERENCES detection_runs(run_id) ON DELETE CASCADE,
        finding_id      TEXT NOT NULL,
        pattern         TEXT NOT NULL,
        account_id      TEXT NOT NULL,
        network_id      TEXT,
        confidence      REAL NOT NULL,
        severity        TEXT NOT NULL,
        transaction_ids TEXT NOT NULL,
        reason_codes    TEXT NOT NULL,
        occurred_on     TEXT,
        UNIQUE (run_id, finding_id, account_id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_alerts_run_account ON detection_alerts(run_id, account_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS detection_accounts (
        run_id          INTEGER NOT NULL REFERENCES detection_runs(run_id) ON DELETE CASCADE,
        account_id      TEXT NOT NULL,
        bank_id         TEXT,
        risk_score      REAL NOT NULL,
        risk_level      TEXT NOT NULL,
        network_ids     TEXT NOT NULL,
        patterns        TEXT NOT NULL,
        flagged_volume  REAL NOT NULL,
        explanation     TEXT NOT NULL,
        caveats         TEXT NOT NULL,
        PRIMARY KEY (run_id, account_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS detection_risk_factors (
        run_id          INTEGER NOT NULL REFERENCES detection_runs(run_id) ON DELETE CASCADE,
        account_id      TEXT NOT NULL,
        factor          TEXT NOT NULL,
        points          REAL NOT NULL,
        max_points      REAL NOT NULL,
        detail          TEXT NOT NULL,
        PRIMARY KEY (run_id, account_id, factor)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS detection_networks (
        run_id          INTEGER NOT NULL REFERENCES detection_runs(run_id) ON DELETE CASCADE,
        network_id      TEXT NOT NULL,
        involved_accounts TEXT NOT NULL,
        flagged_accounts  TEXT NOT NULL,
        patterns        TEXT NOT NULL,
        total_volume    REAL NOT NULL,
        confidence      REAL NOT NULL,
        summary         TEXT NOT NULL,
        PRIMARY KEY (run_id, network_id)
    )
    """,
    # Analyst review is recorded per account and survives re-running detection.
    """
    CREATE TABLE IF NOT EXISTS analyst_reviews (
        account_id  TEXT PRIMARY KEY,
        status      TEXT NOT NULL CHECK (status IN ('new', 'under_review', 'cleared', 'escalated')),
        note        TEXT NOT NULL DEFAULT '',
        updated_at  TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS evaluation_runs (
        run_id          INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at      TEXT NOT NULL,
        detection_run_id INTEGER REFERENCES detection_runs(run_id),
        labels_available INTEGER NOT NULL,
        metrics_json    TEXT NOT NULL
    )
    """,
)
