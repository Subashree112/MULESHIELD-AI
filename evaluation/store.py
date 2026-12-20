"""
Stored evaluation runs (schema 3).

Evaluation lives in its own package so engine/ never imports it. Detection cannot
see the ground-truth labels, and this module is the only place that stores scores.
"""
import json
from datetime import datetime

from database.db import get_connection, init_db
from evaluation import service as evaluation_service


def _json(value):
    return json.dumps(value, sort_keys=True, default=str)


def record_evaluation(db_path=None, detection_run_id=None):
    """Store an evaluation run. Without ground-truth labels nothing is scored, and that is recorded."""
    init_db(db_path)
    evaluation_service.clear_cache()
    try:
        report = evaluation_service.get_report(db_path, include_experiments=False)
        labels_available, metrics = 1, report["account_level"]
    except ValueError as exc:
        labels_available, metrics = 0, {"reason": str(exc)}
    conn = get_connection(db_path)
    try:
        with conn:
            cursor = conn.execute(
                """INSERT INTO evaluation_runs (created_at, detection_run_id, labels_available, metrics_json)
                   VALUES (?, ?, ?, ?)""",
                (datetime.now().isoformat(timespec="seconds"), detection_run_id, labels_available,
                 _json(metrics)),
            )
            return cursor.lastrowid
    finally:
        conn.close()


def latest_evaluation(db_path=None):
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM evaluation_runs ORDER BY run_id DESC LIMIT 1").fetchone()
        if row is None:
            return None
        result = dict(row)
        result["metrics"] = json.loads(result.pop("metrics_json"))
        return result
    finally:
        conn.close()



def labels_available(db_path=None):
    """True when the stored dataset has ground-truth labels (generated data does, imports do not)."""
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        return conn.execute("SELECT COUNT(*) FROM evaluation_labels").fetchone()[0] > 0
    finally:
        conn.close()
