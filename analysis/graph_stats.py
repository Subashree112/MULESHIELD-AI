"""
Network statistics for the transaction graph (Phase 3).

Every number here describes the structure and money flow of the network.
None of them says whether an account is suspicious.

Definitions used (explained for beginners in README.md):
- Density: how many different account pairs are connected, out of all possible
  pairs. 0 = no connections, 1 = every account pays every other account.
- Average degree: the average number of transactions per account
  (incoming plus outgoing).
- Weakly connected component: a group of accounts that can reach each other
  if we ignore arrow directions. Accounts in different components never
  transacted with each other.
- Strongly connected component: a group where money can travel in a loop
  between every pair of accounts (following arrow directions).
"""
from collections import Counter

import networkx as nx
import numpy as np


def to_builtin(value):
    """Convert numpy numbers and nested containers into plain Python types.

    Flask's JSON encoder cannot handle numpy values, so we convert them first.
    """
    if isinstance(value, dict):
        return {str(k): to_builtin(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_builtin(v) for v in value]
    if isinstance(value, np.generic):
        return value.item()
    return value


def compute_statistics(graph, transactions):
    """Return a dictionary of network statistics for the given graph."""
    accounts = graph.number_of_nodes()
    edges = graph.number_of_edges()

    # One arrow per pair of accounts, ignoring how many transactions there were.
    unique_pairs = nx.DiGraph(graph).number_of_edges() if accounts else 0
    density = unique_pairs / (accounts * (accounts - 1)) if accounts > 1 else 0.0
    average_degree = (2 * edges / accounts) if accounts else 0.0

    weak_sizes = sorted((len(c) for c in nx.weakly_connected_components(graph)), reverse=True)
    strong_count = nx.number_strongly_connected_components(graph) if accounts else 0

    total_volume = float(transactions["amount"].sum()) if not transactions.empty else 0.0
    cross = transactions[transactions["sender_bank_id"] != transactions["receiver_bank_id"]] \
        if not transactions.empty else transactions
    cross_count = int(len(cross))
    cross_volume = float(cross["amount"].sum()) if cross_count else 0.0

    multi_bank_accounts = sum(
        1 for node in graph.nodes if graph.nodes[node]["counterparty_bank_count"] > 1
    )
    banks_involved = len({graph.nodes[n]["bank_id"] for n in graph.nodes})

    bank_flows = []
    if not transactions.empty:
        grouped = transactions.groupby(["sender_bank_id", "receiver_bank_id"]).agg(
            transactions=("transaction_id", "count"), volume=("amount", "sum")
        ).reset_index()
        bank_flows = [
            {"from_bank": row.sender_bank_id, "to_bank": row.receiver_bank_id,
             "transactions": int(row.transactions), "volume": round(float(row.volume), 2)}
            for row in grouped.itertuples(index=False)
        ]

    degree_counts = Counter(total for _, total in graph.degree())
    degree_distribution = [
        {"degree": degree, "accounts": count} for degree, count in sorted(degree_counts.items())
    ]

    ranked = sorted(
        graph.nodes,
        key=lambda n: -(graph.nodes[n]["total_sent"] + graph.nodes[n]["total_received"]),
    )
    top_accounts = [
        {
            "account_id": n,
            "bank_name": graph.nodes[n]["bank_name"],
            "account_type": graph.nodes[n]["account_type"],
            "transaction_count": graph.nodes[n]["transaction_count"],
            "total_sent": graph.nodes[n]["total_sent"],
            "total_received": graph.nodes[n]["total_received"],
        }
        for n in ranked[:5]
    ]

    status_counts = {}
    if not transactions.empty:
        status_counts = {k: int(v) for k, v in transactions["status"].value_counts().sort_index().items()}

    return to_builtin({
        "accounts": accounts,
        "transactions": edges,
        "total_volume": round(total_volume, 2),
        "average_degree": round(average_degree, 3),
        "density": round(density, 6),
        "weakly_connected_components": len(weak_sizes),
        "largest_component_size": weak_sizes[0] if weak_sizes else 0,
        "component_sizes": weak_sizes[:10],
        "strongly_connected_components": strong_count,
        "cross_bank_transactions": cross_count,
        "cross_bank_share": round(cross_count / edges, 4) if edges else 0.0,
        "cross_bank_volume": round(cross_volume, 2),
        "accounts_with_multi_bank_counterparties": multi_bank_accounts,
        "banks_involved": banks_involved,
        "bank_flows": bank_flows,
        "status_counts": status_counts,
        "degree_distribution": degree_distribution,
        "top_accounts": top_accounts,
    })
