"""Phase 7: numbers for the dashboard cards and charts.

Nothing here is typed in by hand. Figures come from the stored detection run for
the active dataset (see engine/runs.py) and from the database tables themselves.

The evaluation figures use the synthetic labels, but only to score the detector.
They are labelled that way on the page.
"""
import config
from database.db import get_connection
from generator.storage import dataset_summary

LEVELS = ("low", "medium", "high", "critical")
_CHUNK = 500  # keeps SQL parameter lists well under SQLite's limit


def flagged_transaction_volume(transaction_ids, db_path=None):
    """Number and total amount of distinct transactions cited by reported findings."""
    ids = sorted(set(transaction_ids))
    if not ids:
        return {"count": 0, "volume": 0.0}
    count, total = 0, 0.0
    conn = get_connection(db_path)
    try:
        for start in range(0, len(ids), _CHUNK):
            chunk = ids[start:start + _CHUNK]
            marks = ",".join("?" * len(chunk))
            row = conn.execute(
                f"SELECT COUNT(*), COALESCE(SUM(amount), 0) FROM transactions "
                f"WHERE transaction_id IN ({marks})",
                chunk,
            ).fetchone()
            count += row[0]
            total += row[1]
    finally:
        conn.close()
    return {"count": count, "volume": round(total, 2)}


def _empty(message):
    return {
        "generated": False,
        "notice": config.SIMULATION_NOTICE,
        "message": message,
        "cards": {key: 0 for key in (
            "total_accounts", "total_transactions", "suspicious_accounts", "high_risk_accounts",
            "critical_accounts", "suspicious_networks", "flagged_transactions", "flagged_volume",
            "total_volume")},
        "evaluation": {"available": False, "precision": None, "recall": None, "f1": None},
        "risk_distribution": {level: 0 for level in LEVELS},
        "patterns": {},
        "bank_overview": [],
        "date_range": {"first": None, "last": None},
    }


def _active_import_id(db_path):
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT import_id FROM dataset_imports WHERE is_active = 1").fetchone()
        return row["import_id"] if row else None
    finally:
        conn.close()


def ensure_current_run(db_path=None):
    """Return the stored run for the active dataset, running detection once if it is missing."""
    from engine import runs
    from evaluation import store as evaluation_store
    import_id = _active_import_id(db_path)
    latest = runs.latest_run(db_path)
    if latest is None or latest["dataset_import_id"] != import_id:
        run = runs.run_detection(db_path, dataset_import_id=import_id)
        evaluation_store.record_evaluation(db_path, detection_run_id=run["run_id"])
        latest = runs.latest_run(db_path)
    return latest


def _stored_numbers(run_id, db_path):
    conn = get_connection(db_path)
    try:
        levels = {level: 0 for level in LEVELS}
        for row in conn.execute(
            "SELECT risk_level, COUNT(*) AS n FROM detection_accounts WHERE run_id = ? GROUP BY risk_level",
            (run_id,)):
            levels[row["risk_level"]] = row["n"]
        patterns = {row["pattern"]: row["n"] for row in conn.execute(
            "SELECT pattern, COUNT(DISTINCT finding_id) AS n FROM detection_alerts WHERE run_id = ? "
            "GROUP BY pattern", (run_id,))}
        critical_alerts = conn.execute(
            "SELECT COUNT(DISTINCT account_id) FROM detection_alerts WHERE run_id = ? AND severity = 'critical'",
            (run_id,)).fetchone()[0]
        trend = [dict(r) for r in conn.execute(
            """SELECT occurred_on AS day, COUNT(DISTINCT finding_id) AS findings,
                      COUNT(DISTINCT account_id) AS accounts
               FROM detection_alerts WHERE run_id = ? AND occurred_on IS NOT NULL
               GROUP BY occurred_on ORDER BY occurred_on""", (run_id,))]
        open_cases = conn.execute(
            "SELECT COUNT(*) FROM cases WHERE status != 'closed'").fetchone()[0]
        critical_open = conn.execute(
            "SELECT COUNT(*) FROM cases WHERE status != 'closed' AND severity = 'critical'").fetchone()[0]
        reviews = {row["status"]: row["n"] for row in conn.execute(
            "SELECT status, COUNT(*) AS n FROM analyst_reviews GROUP BY status")}
    finally:
        conn.close()
    return {"levels": levels, "patterns": patterns, "critical_alerts": critical_alerts,
            "trend": trend, "open_cases": open_cases, "critical_open_cases": critical_open,
            "reviews": reviews}


def dashboard_summary(db_path=None):
    """Everything the dashboard shows, read from stored records."""
    from evaluation import store as evaluation_store
    dataset = dataset_summary(db_path)
    if not dataset.get("generated"):
        return _empty(dataset.get("message", "No dataset yet."))

    run = ensure_current_run(db_path)
    stored = _stored_numbers(run["run_id"], db_path)
    evaluation = evaluation_store.latest_evaluation(db_path)
    counts = dataset["counts"]
    flagged_volume = run["flagged_volume"]

    if evaluation and evaluation["labels_available"]:
        account = evaluation["metrics"]
        evaluation_block = {
            "available": True, "precision": account["precision"], "recall": account["recall"],
            "f1": account["f1"], "accuracy": account["accuracy"],
            "false_positive_rate": (account["fp"] / (account["fp"] + account["tn"])
                                    if (account["fp"] + account["tn"]) else None),
            "note": "Measured against the labels written by the synthetic generator. "
                    "They score the detector only and are never used to flag accounts.",
        }
    else:
        evaluation_block = {
            "available": False, "precision": None, "recall": None, "f1": None,
            "note": "This dataset has no ground-truth labels, so precision and recall are not calculated.",
        }

    return {
        "generated": True,
        "notice": config.SIMULATION_NOTICE,
        "message": None,
        "dataset": {
            "generated_at": dataset["settings"]["generated_at"],
            "source": dataset["settings"].get("source"),
            "seed": dataset["settings"].get("seed"),
            "target_accounts": dataset["settings"].get("target_accounts"),
        },
        "run": {"run_id": run["run_id"], "created_at": run["created_at"]},
        "cards": {
            "total_accounts": counts["accounts"],
            "total_transactions": counts["transactions"],
            "suspicious_accounts": run["flagged_accounts"],
            "high_risk_accounts": stored["levels"]["high"],
            "critical_accounts": stored["levels"]["critical"],
            "suspicious_networks": run["network_count"],
            "flagged_transactions": run["flagged_transactions"],
            "flagged_volume": round(flagged_volume, 2),
            "total_volume": dataset["total_volume"],
            "critical_alerts": stored["critical_alerts"],
            "open_cases": stored["open_cases"],
            "critical_open_cases": stored["critical_open_cases"],
        },
        "evaluation": evaluation_block,
        "risk_distribution": stored["levels"],
        "patterns": stored["patterns"],
        "trend": stored["trend"],
        "reviews": stored["reviews"],
        "bank_overview": dataset["bank_overview"],
        "date_range": dataset["date_range"],
    }
