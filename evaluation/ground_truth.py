"""Ground truth: what the generator planted. Used ONLY to score detector output.

Nothing in this module feeds back into detection. Labels are read from the
evaluation_labels table, which is never read by engine/ or analysis/.
"""
import sqlite3

import config


def load_labels(db_path):
    """{account_id: {"scenario", "pattern", "is_suspicious"}} read from evaluation_labels."""
    with sqlite3.connect(db_path or config.DATABASE_PATH) as conn:
        rows = conn.execute(
            "SELECT account_id, scenario, pattern, is_suspicious FROM evaluation_labels "
            "ORDER BY account_id").fetchall()
    return {account: {"scenario": scenario, "pattern": pattern, "is_suspicious": bool(flag)}
            for account, scenario, pattern, flag in rows}


def suspicious_accounts(labels):
    return {a for a, info in labels.items() if info["is_suspicious"]}


def rule_truth(labels, rule):
    """Accounts whose planted pattern is one the given rule is designed to find.

    The mapping is in config.EVALUATION["truth_map"]. It is a documented choice,
    not a fact: for example a cash-out account is suspicious but is not a funnel
    account under this mapping.
    """
    patterns = set(config.EVALUATION["truth_map"][rule])
    return {a for a, info in labels.items() if info["pattern"] in patterns}


def suspicious_transactions(records, suspicious):
    """Transactions where both the sender and the receiver are planted suspicious accounts."""
    return {t.txn_id for t in records if t.sender in suspicious and t.receiver in suspicious
            and t.sender != t.receiver}


def transactions_within(records, accounts):
    """Transactions where both parties are in `accounts`."""
    return {t.txn_id for t in records if t.sender in accounts and t.receiver in accounts
            and t.sender != t.receiver}


def truth_networks(records, suspicious, min_accounts):
    """Groups of suspicious accounts linked by transactions between suspicious accounts.

    Uses union-find. A group needs at least `min_accounts` members. Ordinary
    payments from a normal account into a suspicious one do not join groups.
    """
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for t in records:
        if t.sender in suspicious and t.receiver in suspicious and t.sender != t.receiver:
            ra, rb = find(t.sender), find(t.receiver)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)
    groups = {}
    for account in parent:
        groups.setdefault(find(account), set()).add(account)
    return sorted((sorted(g) for g in groups.values() if len(g) >= min_accounts), key=lambda g: g[0])
