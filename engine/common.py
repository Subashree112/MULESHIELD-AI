"""
Shared helpers for the detection engine (Phase 4).

The rules work on a simple list of transactions (the Tx records below), taken
from the transaction graph. Keeping the rules on plain lists makes them easy to
read and to test.
"""
from bisect import bisect_right
from collections import defaultdict, namedtuple
from datetime import datetime
from statistics import median as _median

Tx = namedtuple(
    "Tx",
    "txn_id sender receiver amount time status sender_bank receiver_bank channel",
)

MAX_CONFIDENCE = 0.95  # a rule match never claims certainty


def graph_transactions(graph, statuses):
    """All edges of the graph as Tx records, sorted by time, for the given statuses."""
    wanted = set(statuses)
    records = []
    for sender, receiver, data in graph.edges(data=True):
        if data["status"] not in wanted:
            continue
        records.append(Tx(
            txn_id=data["transaction_id"],
            sender=sender,
            receiver=receiver,
            amount=float(data["amount"]),
            time=datetime.fromisoformat(data["timestamp"]),
            status=data["status"],
            sender_bank=data["sender_bank_id"],
            receiver_bank=data["receiver_bank_id"],
            channel=data["channel"],
        ))
    records.sort(key=lambda t: (t.time, t.txn_id))
    return records


def group_by(records, attribute):
    """Dictionary: value of `attribute` -> list of records (in the same order)."""
    groups = defaultdict(list)
    for record in records:
        groups[getattr(record, attribute)].append(record)
    return groups


def account_activity(records):
    """For each account: how many days it was active and how many others it dealt with."""
    days = defaultdict(set)
    partners = defaultdict(set)
    for t in records:
        for account, other in ((t.sender, t.receiver), (t.receiver, t.sender)):
            days[account].add(t.time.date())
            partners[account].add(other)
    return {
        account: {"active_days": len(days[account]), "counterparties": len(partners[account])}
        for account in days
    }


def hours_between(earlier, later):
    return (later - earlier).total_seconds() / 3600.0


def minutes_between(earlier, later):
    return (later - earlier).total_seconds() / 60.0


def latest_before(times, moment):
    """Index of the last time in the sorted list `times` that is <= moment, or None."""
    index = bisect_right(times, moment) - 1
    return index if index >= 0 else None


def median(values):
    values = list(values)
    return float(_median(values)) if values else 0.0


def cap_score(score):
    """Keep a confidence score between 0 and MAX_CONFIDENCE, rounded for display."""
    return round(max(0.0, min(MAX_CONFIDENCE, score)), 3)


def confidence_level(score, levels):
    if score >= levels["high"]:
        return "high"
    if score >= levels["medium"]:
        return "medium"
    return "low"
