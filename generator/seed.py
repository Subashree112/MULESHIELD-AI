"""
First-run setup: load the standard synthetic dataset and store one detection run.

This runs only when the database has no dataset yet. It never replaces data that
already exists, so an existing database is never overwritten automatically.
"""
import json
from datetime import datetime

import config
from database.db import get_connection, init_db
from engine import runs
from evaluation import store as evaluation_store
from generator.storage import dataset_exists, save_dataset
from generator.synthetic import generate_dataset
from generator.validation import validate_dataset


def seed_standard_dataset(db_path=None, seed=None, target_accounts=None, scenario_mix=None):
    """Generate the synthetic dataset, store it, and store detection and evaluation results."""
    init_db(db_path)
    seed = config.RANDOM_SEED if seed is None else seed
    size = target_accounts or config.DATASET_SIZES[config.DEFAULT_DATASET_SIZE]
    data = generate_dataset(seed=seed, target_accounts=size, scenario_mix=scenario_mix)
    problems = validate_dataset(data)
    if problems:
        raise RuntimeError("generated data failed validation: " + "; ".join(problems[:5]))
    save_dataset(data, db_path)
    label = f"Generated synthetic dataset (seed {seed}, target {size} accounts)"
    # A new generated dataset becomes the active one, so the old import row is deactivated below.
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute("UPDATE dataset_imports SET is_active = 0 WHERE is_active = 1")
            cursor = conn.execute(
                """INSERT INTO dataset_imports (created_at, source, file_name, file_sha256,
                       account_count, transaction_count, rejected_rows, is_active, details)
                   VALUES (?, 'generated', ?, ?, ?, ?, 0, 1, ?)""",
                (datetime.now().isoformat(timespec="seconds"), label,
                 f"generated-seed-{seed}-target-{size}",
                 len(data["accounts"]), len(data["transactions"]),
                 json.dumps({"seed": seed, "target_accounts": size,
                             "scenario_mix": scenario_mix}, sort_keys=True)),
            )
            import_id = cursor.lastrowid
    finally:
        conn.close()
    run = runs.run_detection(db_path, dataset_import_id=import_id)
    evaluation_id = evaluation_store.record_evaluation(db_path, detection_run_id=run["run_id"])
    return {"import_id": import_id, "detection_run_id": run["run_id"],
            "evaluation_run_id": evaluation_id, "accounts": len(data["accounts"]),
            "transactions": len(data["transactions"])}


def ensure_first_run_data(db_path=None):
    """Seed an empty database when AUTO_SEED is on. Returns a short status word."""
    init_db(db_path)
    if dataset_exists(db_path):
        return "existing"
    if not config.AUTO_SEED:
        return "empty"
    seed_standard_dataset(db_path)
    return "seeded"
