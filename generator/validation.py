"""
Dataset validation (Phase 2).

Checks generated data BEFORE it is saved. The function returns a list of
human-readable problems. An empty list means every check passed.
"""
import math
from datetime import datetime, timedelta

import config
from generator.synthetic import ACCOUNT_TYPES, CHANNELS, SCENARIO_NAMES, STATUSES

REQUIRED_TABLES = ("banks", "customers", "accounts", "transactions", "evaluation_labels")
MAX_REPORTED_ERRORS = 50


def _duplicates(values):
    seen, duplicated = set(), set()
    for value in values:
        if value in seen:
            duplicated.add(value)
        seen.add(value)
    return sorted(duplicated)


def validate_dataset(data):
    errors = []

    def problem(message):
        if len(errors) < MAX_REPORTED_ERRORS:
            errors.append(message)

    missing = [name for name in REQUIRED_TABLES if name not in data]
    if missing:
        return [f"missing table: {name}" for name in missing]

    # 1. Uniqueness of identifiers
    for label, values in (
        ("bank_id", [b["bank_id"] for b in data["banks"]]),
        ("customer_id", [c["customer_id"] for c in data["customers"]]),
        ("account_id", [a["account_id"] for a in data["accounts"]]),
        ("transaction_id", [t["transaction_id"] for t in data["transactions"]]),
    ):
        for duplicate in _duplicates(values):
            problem(f"duplicate {label}: {duplicate}")

    if len(data["banks"]) < 2:
        problem("at least two banks are required")
    if not data["accounts"]:
        problem("no accounts were generated")
    if not data["transactions"]:
        problem("no transactions were generated")

    banks = {b["bank_id"] for b in data["banks"]}
    customers = {c["customer_id"] for c in data["customers"]}
    accounts = {a["account_id"]: a for a in data["accounts"]}

    # 2. Accounts point to real customers and banks
    for account in data["accounts"]:
        if account["customer_id"] not in customers:
            problem(f"{account['account_id']}: unknown customer {account['customer_id']}")
        if account["bank_id"] not in banks:
            problem(f"{account['account_id']}: unknown bank {account['bank_id']}")
        if account["account_type"] not in ACCOUNT_TYPES:
            problem(f"{account['account_id']}: unknown account type {account['account_type']}")

    # 3. Exactly one label per account
    labelled = set()
    for label in data["evaluation_labels"]:
        account_id = label["account_id"]
        if account_id in labelled:
            problem(f"{account_id}: more than one label")
        labelled.add(account_id)
        if account_id not in accounts:
            problem(f"label refers to unknown account {account_id}")
        if label["is_suspicious"] not in (0, 1):
            problem(f"{account_id}: is_suspicious must be 0 or 1")
        if label["scenario"] not in SCENARIO_NAMES:
            problem(f"{account_id}: unknown scenario {label['scenario']}")
    # Imported CSV files carry no ground-truth labels, so only generated data must have them.
    imported = (data.get("metadata") or {}).get("source") == "csv"
    for account_id in accounts:
        if account_id not in labelled and not imported:
            problem(f"{account_id}: has no evaluation label")

    # 4. Each transaction is correct
    start = datetime.fromisoformat(config.DATASET_START_DATE)
    end = start + timedelta(days=config.DATASET_DAYS)
    for txn in data["transactions"]:
        tid = txn["transaction_id"]
        for side in ("sender", "receiver"):
            account_id = txn[f"{side}_account_id"]
            if account_id not in accounts:
                problem(f"{tid}: unknown {side} account {account_id}")
            elif accounts[account_id]["bank_id"] != txn[f"{side}_bank_id"]:
                problem(f"{tid}: {side} bank does not match the account's bank")
        if txn["sender_account_id"] == txn["receiver_account_id"]:
            problem(f"{tid}: sender and receiver are the same account")

        amount = txn["amount"]
        if (isinstance(amount, bool) or not isinstance(amount, (int, float))
                or not math.isfinite(amount) or amount <= 0):
            problem(f"{tid}: amount must be a positive number")
        elif abs(round(amount, 2) - amount) > 1e-9:
            problem(f"{tid}: amount has more than 2 decimal places")

        if txn["status"] not in STATUSES:
            problem(f"{tid}: unknown status {txn['status']}")
        if txn["channel"] not in CHANNELS:
            problem(f"{tid}: unknown channel {txn['channel']}")
        if txn["currency"] != config.DATASET_CURRENCY:
            problem(f"{tid}: currency must be {config.DATASET_CURRENCY}")

        try:
            when = datetime.fromisoformat(txn["timestamp"])
        except (TypeError, ValueError):
            problem(f"{tid}: timestamp is not a valid date and time")
            continue
        if not (start <= when <= end):
            problem(f"{tid}: timestamp is outside the dataset period")
    return errors
