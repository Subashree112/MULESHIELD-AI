"""
Import a transaction CSV as the active dataset.

Required file: transactions CSV with these columns (any order):
    transaction_id, sender_account_id, receiver_account_id, sender_bank_id,
    receiver_bank_id, amount, currency, timestamp, status, channel

Optional accounts CSV: account_id, bank_id, account_type
    account_type is individual, business or merchant. Accounts not listed
    default to "individual", which is stated in the import result.

Rules:
* The header must contain every required column, or the whole file is refused.
* Bad rows are rejected one by one with a reason. Good rows are still imported.
* Importing a file identical to the active dataset is refused (duplicate).
* Importing replaces the active transaction data. Cases are kept, and so is the
  import history row of every earlier file.
* Files are read from memory only. Nothing from the upload is written to disk
  under the uploaded name, so path tricks in file names have no effect.
"""
import csv
import hashlib
import io
import json
import math
from datetime import datetime

from database.db import get_connection, init_db
from generator.storage import save_dataset

REQUIRED_COLUMNS = (
    "transaction_id", "sender_account_id", "receiver_account_id", "sender_bank_id",
    "receiver_bank_id", "amount", "currency", "timestamp", "status", "channel",
)
ACCOUNT_COLUMNS = ("account_id", "bank_id", "account_type")
ALLOWED_STATUSES = ("completed", "pending", "failed", "reversed")
ALLOWED_ACCOUNT_TYPES = ("individual", "business", "merchant")
MAX_ROWS = 100_000
MAX_REPORTED_ROWS = 50
MAX_AMOUNT = 1_000_000_000_000  # one trillion, a sanity limit


class ImportRefused(ValueError):
    """The file cannot be imported at all. The message is safe to show the user."""

    def __init__(self, message, status=400, rejected=None):
        super().__init__(message)
        self.status = status
        self.rejected = rejected or []  # examples of rejected rows, when there are any


def _decode(raw, label):
    if not raw:
        raise ImportRefused(f"The {label} file is empty.")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ImportRefused(f"The {label} file must be UTF-8 encoded text.")


def _read_csv(text, required, label):
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise ImportRefused(f"The {label} file has no header row.")
    names = [n.strip() for n in reader.fieldnames]
    missing = [c for c in required if c not in names]
    if missing:
        raise ImportRefused(f"The {label} file is missing required column(s): {', '.join(missing)}.")
    rows = []
    for number, row in enumerate(reader, start=2):  # line 1 is the header
        rows.append((number, {(k or "").strip(): (v or "").strip() for k, v in row.items()}))
        if len(rows) > MAX_ROWS:
            raise ImportRefused(f"The {label} file has more than {MAX_ROWS:,} rows.")
    return rows


def _parse_amount(text):
    try:
        value = float(text)
    except ValueError:
        raise ValueError("amount must be a number")
    if not math.isfinite(value) or value <= 0:
        raise ValueError("amount must be a positive number")
    if value > MAX_AMOUNT:
        raise ValueError("amount is larger than the allowed limit")
    return round(value, 2)


def _parse_timestamp(text):
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("timestamp must look like 2026-01-05T10:15:00")
    if moment.tzinfo is not None:
        moment = moment.replace(tzinfo=None)
    return moment.isoformat(timespec="seconds")


def _clean_transaction(row):
    """Return (clean_dict, None) for a valid row, or (None, reason) for a bad one."""
    for column in REQUIRED_COLUMNS:
        if not row.get(column):
            return None, f"{column} is empty"
    if len(row["transaction_id"]) > 40:
        return None, "transaction_id is longer than 40 characters"
    for column in ("sender_account_id", "receiver_account_id"):
        if len(row[column]) > 40:
            return None, f"{column} is longer than 40 characters"
    if row["sender_account_id"] == row["receiver_account_id"]:
        return None, "sender and receiver are the same account"
    if row["status"].lower() not in ALLOWED_STATUSES:
        return None, f"status must be one of: {', '.join(ALLOWED_STATUSES)}"
    if len(row["currency"]) != 3 or not row["currency"].isalpha():
        return None, "currency must be a 3-letter code such as INR"
    if len(row["channel"]) > 30:
        return None, "channel is longer than 30 characters"
    try:
        amount = _parse_amount(row["amount"])
    except ValueError as exc:
        return None, str(exc)
    try:
        when = _parse_timestamp(row["timestamp"])
    except ValueError as exc:
        return None, str(exc)
    return {
        "transaction_id": row["transaction_id"],
        "sender_account_id": row["sender_account_id"],
        "receiver_account_id": row["receiver_account_id"],
        "sender_bank_id": row["sender_bank_id"],
        "receiver_bank_id": row["receiver_bank_id"],
        "amount": amount,
        "currency": row["currency"].upper(),
        "timestamp": when,
        "status": row["status"].lower(),
        "channel": row["channel"],
    }, None


def file_fingerprint(transactions_bytes, accounts_bytes=None):
    digest = hashlib.sha256()
    digest.update(b"transactions\n" + transactions_bytes)
    if accounts_bytes:
        digest.update(b"\naccounts\n" + accounts_bytes)
    return digest.hexdigest()


def import_csv(transactions_bytes, file_name, db_path=None, accounts_bytes=None):
    """Validate and import the files. Returns a summary dict or raises ImportRefused."""
    init_db(db_path)
    fingerprint = file_fingerprint(transactions_bytes, accounts_bytes)

    conn = get_connection(db_path)
    try:
        active = conn.execute(
            "SELECT import_id, file_name, created_at FROM dataset_imports WHERE is_active = 1"
        ).fetchone()
        if active is not None and conn.execute(
            "SELECT 1 FROM dataset_imports WHERE is_active = 1 AND file_sha256 = ?", (fingerprint,)
        ).fetchone():
            raise ImportRefused(status=409, message=(
                f"This file is already the active dataset (imported as {active['file_name']} "
                f"on {active['created_at'][:16].replace('T', ' ')}). Nothing was changed."
            ))
    finally:
        conn.close()

    text = _decode(transactions_bytes, "transactions")
    tx_rows = _read_csv(text, REQUIRED_COLUMNS, "transactions")
    if not tx_rows:
        raise ImportRefused("The transactions file has a header but no data rows.")

    accepted, rejected, seen_ids = [], [], set()
    for number, row in tx_rows:
        clean, reason = _clean_transaction(row)
        if reason is None and row["transaction_id"] in seen_ids:
            reason = "transaction_id appears more than once in this file"
        if reason is not None:
            if len(rejected) < MAX_REPORTED_ROWS:
                rejected.append({"line": number, "reason": reason})
            continue
        seen_ids.add(clean["transaction_id"])
        accepted.append(clean)
    rejected_total = len(tx_rows) - len(accepted)
    if not accepted:
        raise ImportRefused("No valid transaction rows were found. Check the reasons listed below.",
                            rejected=rejected)

    # Account types: from the optional accounts file, otherwise "individual".
    types = {}
    if accounts_bytes:
        acc_text = _decode(accounts_bytes, "accounts")
        for number, row in _read_csv(acc_text, ACCOUNT_COLUMNS, "accounts"):
            kind = row.get("account_type", "").lower()
            if not row.get("account_id"):
                continue
            if kind not in ALLOWED_ACCOUNT_TYPES:
                raise ImportRefused(
                    f"accounts file line {number}: account_type must be one of "
                    f"{', '.join(ALLOWED_ACCOUNT_TYPES)}."
                )
            types[row["account_id"]] = kind

    bank_names = {}
    account_bank = {}
    for tx in accepted:
        bank_names.setdefault(tx["sender_bank_id"], tx["sender_bank_id"])
        bank_names.setdefault(tx["receiver_bank_id"], tx["receiver_bank_id"])
        account_bank.setdefault(tx["sender_account_id"], tx["sender_bank_id"])
        account_bank.setdefault(tx["receiver_account_id"], tx["receiver_bank_id"])

    accounts_seen = sorted(account_bank)
    data = {
        "banks": [{"bank_id": b, "bank_code": b, "bank_name": b} for b in sorted(bank_names)],
        "customers": [
            {"customer_id": f"CUS-{a}", "customer_name": a, "customer_type": types.get(a, "individual")}
            for a in accounts_seen
        ],
        "accounts": [
            {"account_id": a, "customer_id": f"CUS-{a}", "bank_id": account_bank[a],
             "account_type": types.get(a, "individual"), "opened_on": "1970-01-01"}
            for a in accounts_seen
        ],
        "transactions": accepted,
        "evaluation_labels": [],  # an imported file has no ground-truth labels
        "metadata": {"source": "csv", "file_name": file_name},
    }
    save_dataset_checked(data, db_path)

    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute("UPDATE dataset_imports SET is_active = 0 WHERE is_active = 1")
            cursor = conn.execute(
                """INSERT INTO dataset_imports (created_at, source, file_name, file_sha256,
                       account_count, transaction_count, rejected_rows, is_active, details)
                   VALUES (?, 'csv', ?, ?, ?, ?, ?, 1, ?)""",
                (datetime.now().isoformat(timespec="seconds"), file_name, fingerprint,
                 len(accounts_seen), len(accepted), rejected_total,
                 _details(rejected, bool(accounts_bytes), len(tx_rows))),
            )
            import_id = cursor.lastrowid
    finally:
        conn.close()
    return {
        "import_id": import_id,
        "file_name": file_name,
        "accounts": len(accounts_seen),
        "transactions": len(accepted),
        "rejected": rejected_total,
        "rejected_examples": rejected,
        "default_account_type_used": len(types) < len(accounts_seen),  # some accounts were not typed
    }


def _details(rejected, has_accounts_file, total_rows):
    return json.dumps({"rows_in_file": total_rows, "has_accounts_file": has_accounts_file,
                       "rejected_examples": rejected}, sort_keys=True)


def save_dataset_checked(data, db_path):
    from generator.validation import validate_dataset
    problems = validate_dataset(data)
    if problems:
        raise ImportRefused("The data failed consistency checks: " + "; ".join(problems[:5]))
    save_dataset(data, db_path)
