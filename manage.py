"""
MULESHIELD AI command-line tools.

Examples (run from the project folder, with the virtual environment active):

  python manage.py init                       create the database; load sample data if it is empty
  python manage.py status                     show what is stored
  python manage.py seed --accounts 300        replace the dataset with generated synthetic data
  python manage.py import transactions.csv    replace the dataset with a CSV file
  python manage.py import tx.csv --accounts accounts.csv
  python manage.py detect                     run detection again and store the results
  python manage.py reset --yes                back up the database, then start with an empty one

Nothing here deletes data unless you ask for it. "reset" needs --yes and always
makes a backup copy first.
"""
import argparse
import os
import shutil
import sqlite3
import sys
from datetime import datetime

import config
from database.db import get_connection, init_db
from engine import runs
from evaluation import store as evaluation_store
from generator.csv_import import ImportRefused, import_csv
from generator.seed import ensure_first_run_data, seed_standard_dataset


def _print_status():
    init_db()
    conn = get_connection()
    try:
        counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("accounts", "transactions", "cases", "detection_runs", "dataset_imports")}
        active = conn.execute("SELECT file_name, source FROM dataset_imports WHERE is_active = 1").fetchone()
    finally:
        conn.close()
    print(f"Database: {config.DATABASE_PATH}")
    print(f"Schema version: {config.SCHEMA_VERSION}")
    print(f"Active dataset: {active['file_name'] if active else 'none'}")
    for name, value in counts.items():
        print(f"{name.replace('_', ' ').capitalize()}: {value:,}")


def cmd_init(args):
    status = ensure_first_run_data()
    print({"existing": "Database already has data. Nothing was changed.",
           "seeded": "Database created and sample data loaded.",
           "empty": "Database created. AUTO_SEED is off, so no data was loaded."}[status])
    _print_status()
    return 0


def cmd_status(args):
    _print_status()
    return 0


def cmd_seed(args):
    if not args.replace:
        print("Refusing to replace the current dataset without --replace.", file=sys.stderr)
        return 2
    result = seed_standard_dataset(target_accounts=args.accounts, seed=args.seed)
    print(f"Stored {result['accounts']} accounts and {result['transactions']} transactions.")
    print(f"Detection run {result['detection_run_id']} saved.")
    return 0


def _read(path):
    with open(path, "rb") as handle:
        return handle.read()


def cmd_import(args):
    try:
        result = import_csv(_read(args.transactions), os.path.basename(args.transactions),
                            accounts_bytes=_read(args.accounts) if args.accounts else None)
    except ImportRefused as exc:
        print(f"Import refused: {exc}", file=sys.stderr)
        for item in exc.rejected[:20]:
            print(f"  line {item['line']}: {item['reason']}", file=sys.stderr)
        return 1
    run = runs.run_detection(dataset_import_id=result["import_id"])
    evaluation_store.record_evaluation(detection_run_id=run["run_id"])
    print(f"Imported {result['transactions']:,} transactions, {result['accounts']:,} accounts, "
          f"{result['rejected']:,} rejected row(s). Detection run {run['run_id']} saved.")
    return 0


def cmd_detect(args):
    run = runs.run_detection(dataset_import_id=_active_import_id())
    evaluation_store.record_evaluation(detection_run_id=run["run_id"])
    print(f"Detection run {run['run_id']} saved: {run['flagged_accounts']} flagged accounts, "
          f"{run['networks']} networks, {run['findings']} findings.")
    return 0


def _active_import_id():
    conn = get_connection()
    try:
        row = conn.execute("SELECT import_id FROM dataset_imports WHERE is_active = 1").fetchone()
        return row["import_id"] if row else None
    finally:
        conn.close()


def cmd_reset(args):
    if not args.yes:
        print("Reset deletes the database. Run again with --yes to confirm. A backup is made first.",
              file=sys.stderr)
        return 2
    path = config.DATABASE_PATH
    if os.path.exists(path):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = f"{os.path.splitext(path)[0]}.backup-{stamp}.db"
        shutil.copy2(path, backup)
        os.remove(path)
        print(f"Backup saved to {backup}")
    init_db()
    print("A new empty database was created. Run 'python manage.py init' to load sample data.")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="manage.py", description="MULESHIELD AI tools")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="create the database and load sample data if it is empty")
    sub.add_parser("status", help="show what is stored")
    seed = sub.add_parser("seed", help="replace the dataset with generated synthetic data")
    seed.add_argument("--accounts", type=int, default=None, help="target number of accounts (10 to 5000)")
    seed.add_argument("--seed", type=int, default=None, help="random seed (default: config.RANDOM_SEED)")
    seed.add_argument("--replace", action="store_true", help="confirm that the current dataset may be replaced")
    imp = sub.add_parser("import", help="replace the dataset with a CSV file")
    imp.add_argument("transactions", help="transactions CSV file")
    imp.add_argument("--accounts", default=None, help="optional accounts CSV file")
    sub.add_parser("detect", help="run detection again and store the results")
    reset = sub.add_parser("reset", help="back up the database and start with an empty one")
    reset.add_argument("--yes", action="store_true", help="confirm the reset")
    return parser


COMMANDS = {"init": cmd_init, "status": cmd_status, "seed": cmd_seed,
            "import": cmd_import, "detect": cmd_detect, "reset": cmd_reset}


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return COMMANDS[args.command](args)
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
