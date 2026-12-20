"""
Saving, reading and exporting the synthetic dataset (Phase 2).

Saving replaces the previous dataset completely, so there is always one
active dataset in data/muleshield.db.
"""
import json
from datetime import datetime

import pandas as pd

from database.db import get_connection, init_db

TABLE_COLUMNS = {
    "banks": ("bank_id", "bank_code", "bank_name"),
    "customers": ("customer_id", "customer_name", "customer_type"),
    "accounts": ("account_id", "customer_id", "bank_id", "account_type", "opened_on"),
    "transactions": (
        "transaction_id", "sender_account_id", "receiver_account_id",
        "sender_bank_id", "receiver_bank_id", "amount", "currency",
        "timestamp", "status", "channel",
    ),
    "evaluation_labels": ("account_id", "scenario", "pattern", "is_suspicious"),
}
ORDER_BY = {
    "banks": "bank_id",
    "customers": "customer_id",
    "accounts": "account_id",
    "transactions": "timestamp, transaction_id",
    "evaluation_labels": "account_id",
}
EXPORT_TABLES = tuple(TABLE_COLUMNS)
BROWSE_TABLES = ("accounts", "transactions")


def save_dataset(data, db_path=None):
    """Replace the stored dataset with the one in `data`."""
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        with conn:  # commits all changes together, or none if something fails
            for table in ("transactions", "evaluation_labels", "accounts", "customers", "banks"):
                conn.execute(f"DELETE FROM {table}")
            for table in ("banks", "customers", "accounts", "evaluation_labels", "transactions"):
                columns = TABLE_COLUMNS[table]
                placeholders = ",".join("?" for _ in columns)
                rows = [tuple(row[c] for c in columns) for row in data[table]]
                conn.executemany(
                    f"INSERT INTO {table} ({','.join(columns)}) VALUES ({placeholders})",
                    rows,
                )
            meta = data["metadata"]
            if meta.get("source") == "csv":  # imported file: no generator settings exist
                settings = {
                    "dataset_generated_at": datetime.now().isoformat(timespec="seconds"),
                    "dataset_source": "csv",
                    "dataset_file_name": str(meta.get("file_name", "")),
                }
            else:
                settings = {
                    "dataset_generated_at": datetime.now().isoformat(timespec="seconds"),
                    "dataset_source": "generated",
                    "dataset_seed": str(meta["seed"]),
                    "dataset_target_accounts": str(meta["target_accounts"]),
                    "dataset_noise_level": str(meta["noise_level"]),
                    "dataset_scenario_mix": json.dumps(meta["scenario_mix"], sort_keys=True),
                    "dataset_period_start": meta["start"],
                    "dataset_period_days": str(meta["days"]),
                }
            for key, value in settings.items():
                conn.execute(
                    "INSERT OR REPLACE INTO app_meta (key, value) VALUES (?, ?)", (key, value)
                )
    finally:
        conn.close()


def dataset_exists(db_path=None):
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT value FROM app_meta WHERE key = 'dataset_generated_at'"
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def dataset_summary(db_path=None):
    """Counts and totals for the dashboard. Also safe to call before generating."""
    init_db(db_path)
    if not dataset_exists(db_path):
        return {
            "generated": False,
            "message": "No dataset is loaded. Generate one or import a CSV file on the Dataset page.",
        }
    conn = get_connection(db_path)
    try:
        meta_rows = conn.execute(
            "SELECT key, value FROM app_meta WHERE key LIKE 'dataset_%'"
        ).fetchall()
        meta = {row["key"]: row["value"] for row in meta_rows}

        def scalar(sql, params=()):
            return conn.execute(sql, params).fetchone()[0]

        counts = {t: scalar(f"SELECT COUNT(*) FROM {t}") for t in TABLE_COLUMNS}
        status_counts = {
            row[0]: row[1] for row in conn.execute(
                "SELECT status, COUNT(*) FROM transactions GROUP BY status ORDER BY status")
        }
        scenario_counts = {
            row[0]: row[1] for row in conn.execute(
                "SELECT scenario, COUNT(*) FROM evaluation_labels GROUP BY scenario ORDER BY scenario")
        }
        bank_overview = [
            dict(row) for row in conn.execute(
                """
                SELECT b.bank_id, b.bank_name,
                    (SELECT COUNT(*) FROM accounts a WHERE a.bank_id = b.bank_id) AS accounts,
                    (SELECT COUNT(*) FROM transactions t WHERE t.sender_bank_id = b.bank_id) AS outgoing_count,
                    (SELECT COALESCE(SUM(t.amount), 0) FROM transactions t WHERE t.sender_bank_id = b.bank_id) AS outgoing_volume,
                    (SELECT COUNT(*) FROM transactions t WHERE t.receiver_bank_id = b.bank_id) AS incoming_count
                FROM banks b ORDER BY b.bank_id
                """
            )
        ]
        first, last = conn.execute(
            "SELECT MIN(timestamp), MAX(timestamp) FROM transactions").fetchone()
        return {
            "generated": True,
            "notice": "Synthetic data only. Labels are for evaluation, not for detection.",
            "settings": {
                "source": meta.get("dataset_source", "generated"),
                "file_name": meta.get("dataset_file_name"),
                "seed": int(meta["dataset_seed"]) if "dataset_seed" in meta else None,
                "target_accounts": (int(meta["dataset_target_accounts"])
                                    if "dataset_target_accounts" in meta else None),
                "noise_level": float(meta.get("dataset_noise_level", 0)),
                "scenario_mix": json.loads(meta.get("dataset_scenario_mix", "{}")),
                "generated_at": meta.get("dataset_generated_at"),
                "period_start": meta.get("dataset_period_start"),
                "period_days": int(meta.get("dataset_period_days", 0)),
            },
            "counts": counts,
            "status_counts": status_counts,
            "scenario_counts": scenario_counts,
            "suspicious_labelled_accounts": scalar(
                "SELECT COUNT(*) FROM evaluation_labels WHERE is_suspicious = 1"),
            "total_volume": round(float(scalar("SELECT COALESCE(SUM(amount), 0) FROM transactions")), 2),
            "bank_overview": bank_overview,
            "date_range": {"first": first, "last": last},
        }
    finally:
        conn.close()


def fetch_rows(table, limit=25, offset=0, bank_id=None, account_id=None, db_path=None):
    """Read a page of accounts or transactions, with optional filters."""
    if table not in BROWSE_TABLES:
        raise ValueError(f"table cannot be browsed: {table}")
    where, params = [], []
    if table == "accounts" and bank_id:
        where.append("bank_id = ?")
        params.append(bank_id)
    if table == "transactions" and account_id:
        where.append("(sender_account_id = ? OR receiver_account_id = ?)")
        params.extend([account_id, account_id])
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        total = conn.execute(f"SELECT COUNT(*) FROM {table}{clause}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM {table}{clause} ORDER BY {ORDER_BY[table]} LIMIT ? OFFSET ?",
            params + [limit, offset],
        ).fetchall()
        return {"total": total, "limit": limit, "offset": offset,
                "rows": [dict(row) for row in rows]}
    finally:
        conn.close()


def export_csv(table, db_path=None):
    """Return one table as CSV text (header row included)."""
    if table not in TABLE_COLUMNS:
        raise ValueError(f"unknown table: {table}")
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        columns = ",".join(TABLE_COLUMNS[table])
        frame = pd.read_sql_query(
            f"SELECT {columns} FROM {table} ORDER BY {ORDER_BY[table]}", conn)
        # "\n" line endings keep the file identical on every operating system.
        return frame.to_csv(index=False, lineterminator="\n")
    finally:
        conn.close()
