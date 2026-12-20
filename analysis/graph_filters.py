"""
Filter settings for the transaction graph (Phase 3).

Filters come from web addresses (query strings) or JSON. This module checks
them and turns them into a clean dictionary. Bad input raises ValueError with
a message a beginner can understand, so the API can show it.

Filters only select transactions by bank, amount, date, status or account
neighbourhood. They never use generator ground-truth information.
"""
import math
from datetime import date

ALLOWED_STATUSES = ("completed", "pending", "failed", "reversed")
MAX_HOPS = 3  # how many steps away from an account the "account" filter may explore


def _blank(value):
    return value is None or (isinstance(value, str) and value.strip() == "")


def _amount(raw, name):
    if _blank(raw):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number")
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be 0 or more")
    return round(value, 2)


def _day(raw, name):
    if _blank(raw):
        return None
    try:
        return date.fromisoformat(str(raw).strip()).isoformat()
    except ValueError:
        raise ValueError(f"{name} must look like 2026-01-31")


def _hops(raw):
    if _blank(raw):
        return 1
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise ValueError("hops must be a whole number")
    if not 1 <= value <= MAX_HOPS:
        raise ValueError(f"hops must be between 1 and {MAX_HOPS}")
    return value


def _statuses(raw):
    if _blank(raw):
        return None
    items = raw.split(",") if isinstance(raw, str) else list(raw)
    cleaned = [str(item).strip().lower() for item in items if str(item).strip()]
    unknown = [s for s in cleaned if s not in ALLOWED_STATUSES]
    if unknown:
        raise ValueError(f"unknown status: {', '.join(unknown)}")
    return sorted(set(cleaned)) or None


def normalize_filters(raw):
    """Check and clean the filter values.

    `raw` can be request.args (a dictionary-like object) or a plain dictionary.
    Every key is optional. Missing keys mean "no filter".
    """
    if raw is None:
        raw = {}
    account = None if _blank(raw.get("account_id")) else str(raw.get("account_id")).strip().upper()
    bank = None if _blank(raw.get("bank_id")) else str(raw.get("bank_id")).strip().upper()
    filters = {
        "bank_id": bank,
        "account_id": account,
        "hops": _hops(raw.get("hops")),
        "min_amount": _amount(raw.get("min_amount"), "min_amount"),
        "max_amount": _amount(raw.get("max_amount"), "max_amount"),
        "start_date": _day(raw.get("start_date"), "start_date"),
        "end_date": _day(raw.get("end_date"), "end_date"),
        "statuses": _statuses(raw.get("statuses")),
    }
    if (filters["min_amount"] is not None and filters["max_amount"] is not None
            and filters["min_amount"] > filters["max_amount"]):
        raise ValueError("min_amount cannot be greater than max_amount")
    if filters["start_date"] and filters["end_date"] and filters["start_date"] > filters["end_date"]:
        raise ValueError("start_date cannot be after end_date")
    return filters
