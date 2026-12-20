"""
Front door for the graph engine (Phase 3).

The API routes in app.py call these functions. Each one:
1. checks the filters,
2. builds the graph from the database,
3. returns plain Python data ready for JSON.
"""
import config
from analysis.graph_builder import build_graph, load_accounts, load_transactions
from analysis.graph_filters import normalize_filters
from analysis.graph_stats import compute_statistics, to_builtin
from analysis.paths import MAX_PATH_HOPS, find_paths, trace_money
from analysis.visual_data import build_visual_data


class AccountNotFound(ValueError):
    """Raised when the requested account is not in the filtered graph."""


def load_graph(filters, db_path=None):
    """Return (graph, transactions_dataframe) for the filtered data."""
    transactions = load_transactions(filters, db_path)
    accounts = load_accounts(db_path)
    return build_graph(transactions, accounts), transactions


def get_statistics(raw_filters, db_path=None):
    filters = normalize_filters(raw_filters)
    graph, transactions = load_graph(filters, db_path)
    return to_builtin({
        "filters": filters,
        "statistics": compute_statistics(graph, transactions),
        "notice": config.SIMULATION_NOTICE,
    })


def get_graph_data(raw_filters, max_nodes, db_path=None):
    filters = normalize_filters(raw_filters)
    graph, transactions = load_graph(filters, db_path)
    return to_builtin({
        "filters": filters,
        "statistics": compute_statistics(graph, transactions),
        "graph": build_visual_data(graph, max_nodes),
    })


def get_trace(raw_filters, account_id, direction, max_hops, min_hop_amount, db_path=None):
    filters = normalize_filters(raw_filters)
    graph, _ = load_graph(filters, db_path)
    account_id = (account_id or "").strip().upper()
    if not account_id:
        raise ValueError("account_id is required")
    if account_id not in graph:
        raise AccountNotFound(f"account {account_id} has no transactions in the current filter")
    return to_builtin(trace_money(graph, account_id, direction=direction,
                                  max_hops=max_hops, min_amount=min_hop_amount))


def get_paths(raw_filters, source, target, max_hops, max_paths, db_path=None):
    filters = normalize_filters(raw_filters)
    graph, _ = load_graph(filters, db_path)
    source = (source or "").strip().upper()
    target = (target or "").strip().upper()
    if not source or not target:
        raise ValueError("source and target are both required")
    for account in (source, target):
        if account not in graph:
            raise AccountNotFound(f"account {account} has no transactions in the current filter")
    return to_builtin(find_paths(graph, source, target,
                                 max_hops=min(max_hops, MAX_PATH_HOPS), max_paths=max_paths))
