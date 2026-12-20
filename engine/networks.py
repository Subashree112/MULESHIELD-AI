"""
Suspicious networks (Phase 4): findings that share accounts are joined together.

Example: a funnel's cash-out account is also the start of a pass-through chain.
The two findings share that account, so they become one network.

A network is only reported if it involves enough accounts (see config.py,
DETECTION["network"]).
"""
from collections import defaultdict

from engine.reason_codes import PATTERN_ORDER


def build_networks(findings, transactions, settings):
    minimum = settings["network"]["min_involved_accounts"]
    amount_of = {t.txn_id: t.amount for t in transactions}

    parent = list(range(len(findings)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(a, b):
        ra, rb = root(a), root(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    owner = {}
    for index, finding in enumerate(findings):
        for account in finding["account_ids"]:
            if account in owner:
                join(index, owner[account])
            else:
                owner[account] = index

    groups = defaultdict(list)
    for index in range(len(findings)):
        groups[root(index)].append(index)

    networks = []
    for indices in groups.values():
        members = [findings[i] for i in sorted(indices)]
        involved = sorted({a for f in members for a in f["account_ids"]})
        if len(involved) < minimum:
            continue
        txn_ids = sorted({t for f in members for t in f["transaction_ids"]})
        reasons = ["NETWORK_LINKED"] if len(members) > 1 else []
        networks.append({
            "involved_accounts": involved,
            "flagged_accounts": sorted({a for f in members for a in f["flagged_accounts"]}),
            "bank_ids": sorted({b for f in members for b in f["bank_ids"]}),
            "patterns": sorted({f["pattern_type"] for f in members}, key=PATTERN_ORDER.index),
            "finding_ids": [f["finding_id"] for f in members],
            "transaction_ids": txn_ids,
            "total_volume": round(sum(amount_of.get(t, 0.0) for t in txn_ids), 2),
            "confidence": max(f["confidence"] for f in members),
            "reason_codes": reasons,
            "summary": (f"{len(involved)} accounts are connected through {len(members)} finding(s) "
                        f"({', '.join(sorted({f['pattern_type'] for f in members}))}), "
                        f"spanning {len({b for f in members for b in f['bank_ids']})} bank(s)."),
        })

    networks.sort(key=lambda n: n["involved_accounts"][0])
    for number, network in enumerate(networks, start=1):
        network["network_id"] = f"N-{number:04d}"
    return networks
