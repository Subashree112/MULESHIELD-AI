"""
Stored detection runs.

Running detection computes findings and risk scores with the same algorithms the
pages use, then saves them in the database. The dashboard reads the latest saved
run, so its numbers are stored records, not values recalculated on each view.

Each run keeps a snapshot of the thresholds it used. The same dataset and the same
settings always produce the same stored results.
"""
import json
from datetime import datetime

import config
from database.db import get_connection, init_db
from engine import detection_service, risk_service


def _severity_for(level):
    return level if level in ("low", "medium", "high", "critical") else "low"


def _json(value):
    return json.dumps(value, sort_keys=True, default=str)


def run_detection(db_path=None, dataset_import_id=None):
    """Run detection and risk scoring, then store the results. Returns the run summary."""
    init_db(db_path)
    detection_service.clear_cache()
    risk_service.clear_cache()
    detection = detection_service.get_detection({}, db_path)
    risk = risk_service.get_risk({}, db_path)
    profiles = risk["profiles"]
    level_of = {p["account_id"]: p["level"] for p in profiles}

    conn = get_connection(db_path)
    try:
        with conn:
            bank_of = {r["account_id"]: r["bank_id"] for r in conn.execute(
                "SELECT account_id, bank_id FROM accounts")}
            transaction_ids = sorted({t for f in detection["findings"] for t in f["transaction_ids"]})
            flagged_volume = 0.0
            if transaction_ids:
                marks = ",".join("?" * len(transaction_ids))
                flagged_volume = conn.execute(
                    f"SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE transaction_id IN ({marks})",
                    transaction_ids).fetchone()[0]
            config_snapshot = {"detection": config.DETECTION, "risk": config.RISK}
            cursor = conn.execute(
                """INSERT INTO detection_runs (created_at, dataset_import_id, config_json,
                       flagged_accounts, network_count, finding_count, flagged_transactions,
                       flagged_volume, summary_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (datetime.now().isoformat(timespec="seconds"), dataset_import_id,
                 _json(config_snapshot), len(risk["profiles"]), len(detection["networks"]),
                 len(detection["findings"]), len(transaction_ids), float(flagged_volume),
                 _json(detection["summary"])),
            )
            run_id = cursor.lastrowid

            network_of_finding = {}
            for network in detection["networks"]:
                for finding_id in network["finding_ids"]:
                    network_of_finding[finding_id] = network["network_id"]
            for finding in detection["findings"]:
                occurred = None
                if finding["transaction_ids"]:
                    stamp = conn.execute(
                        f"SELECT MIN(timestamp) FROM transactions WHERE transaction_id IN "
                        f"({','.join('?' * len(finding['transaction_ids']))})",
                        finding["transaction_ids"]).fetchone()[0]
                    occurred = stamp[:10] if stamp else None
                for account_id in finding["flagged_accounts"]:
                    conn.execute(
                        """INSERT OR IGNORE INTO detection_alerts (run_id, finding_id, pattern,
                               account_id, network_id, confidence, severity, transaction_ids,
                               reason_codes, occurred_on)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (run_id, finding["finding_id"], finding["pattern_type"], account_id,
                         network_of_finding.get(finding["finding_id"]),
                         float(finding["confidence"]), _severity_for(level_of.get(account_id, "low")),
                         _json(finding["transaction_ids"]), _json(finding["reason_codes"]), occurred),
                    )
            network_of = {}
            for network in detection["networks"]:
                for account_id in network["flagged_accounts"]:
                    network_of.setdefault(account_id, []).append(network["network_id"])
                conn.execute(
                    """INSERT INTO detection_networks (run_id, network_id, involved_accounts,
                           flagged_accounts, patterns, total_volume, confidence, summary)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (run_id, network["network_id"], _json(network["involved_accounts"]),
                     _json(network["flagged_accounts"]), _json(network["patterns"]),
                     float(network["total_volume"]), float(network["confidence"]), network["summary"]),
                )
            for profile in profiles:
                account_id = profile["account_id"]
                patterns = sorted({
                    f["pattern_type"] for f in detection["findings"]
                    if account_id in f["flagged_accounts"]
                })
                conn.execute(
                    """INSERT INTO detection_accounts (run_id, account_id, bank_id, risk_score,
                           risk_level, network_ids, patterns, flagged_volume, explanation, caveats)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (run_id, account_id, bank_of.get(account_id), float(profile["score"]),
                     profile["level"], _json(sorted(network_of.get(account_id, []))),
                     _json(patterns), float(profile.get("flagged_volume", 0) or 0),
                     _json(profile.get("explanation", "")), _json(profile.get("caveats", []))),
                )
                for component in profile["components"]:
                    conn.execute(
                        """INSERT INTO detection_risk_factors (run_id, account_id, factor, points,
                               max_points, detail) VALUES (?, ?, ?, ?, ?, ?)""",
                        (run_id, account_id, component["key"], float(component["points"]),
                         float(component["max_points"]), component["detail"]),
                    )
    finally:
        conn.close()
    return {"run_id": run_id, "flagged_accounts": len(profiles),
            "networks": len(detection["networks"]), "findings": len(detection["findings"]),
            "flagged_transactions": len(transaction_ids), "flagged_volume": float(flagged_volume)}


def latest_run(db_path=None):
    """Return the most recent stored run as a dict, or None if none exists."""
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM detection_runs ORDER BY run_id DESC LIMIT 1").fetchone()
        return dict(row) if row else None
    finally:
        conn.close()

