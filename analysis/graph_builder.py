"""
Builds the transaction graph from the SQLite tables (Phase 3).

Graph shape
-----------
- Each ACCOUNT is a node.
- Each TRANSACTION is a directed edge from the sender to the receiver.
- Two transactions between the same pair of accounts create two separate
  edges. This type of graph is called a MultiDiGraph in NetworkX.
  The transaction ID is used as the edge key.

The graph is built only from the transactions and accounts tables. Generator
ground-truth labels are never read by this module.
"""
import networkx as nx
import pandas as pd

from database.db import get_connection, init_db

TRANSACTION_SQL = """
SELECT t.transaction_id, t.sender_account_id, t.receiver_account_id,
       t.sender_bank_id, t.receiver_bank_id, t.amount, t.timestamp,
       t.channel, t.status
FROM transactions t
"""
ACCOUNT_SQL = """
SELECT a.account_id, a.customer_id, a.bank_id, a.account_type,
       COALESCE(b.bank_name, 'Unknown bank') AS bank_name
FROM accounts a
LEFT JOIN banks b ON b.bank_id = a.bank_id
"""


def load_accounts(db_path=None):
    """All accounts with their bank name and account type."""
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        return pd.read_sql_query(ACCOUNT_SQL, conn)
    finally:
        conn.close()


def load_transactions(filters, db_path=None):
    """Transactions that pass the SQL-level filters (bank, amount, dates, status).

    The account "neighbourhood" filter is applied afterwards in Python.
    """
    init_db(db_path)
    clauses, params = [], []
    if filters.get("bank_id"):
        clauses.append("(t.sender_bank_id = ? OR t.receiver_bank_id = ?)")
        params.extend([filters["bank_id"], filters["bank_id"]])
    if filters.get("min_amount") is not None:
        clauses.append("t.amount >= ?")
        params.append(filters["min_amount"])
    if filters.get("max_amount") is not None:
        clauses.append("t.amount <= ?")
        params.append(filters["max_amount"])
    if filters.get("start_date"):
        clauses.append("date(t.timestamp) >= date(?)")
        params.append(filters["start_date"])
    if filters.get("end_date"):
        clauses.append("date(t.timestamp) <= date(?)")
        params.append(filters["end_date"])
    if filters.get("statuses"):
        marks = ",".join("?" for _ in filters["statuses"])
        clauses.append(f"t.status IN ({marks})")
        params.extend(filters["statuses"])

    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = TRANSACTION_SQL + where + " ORDER BY t.timestamp, t.transaction_id"
    conn = get_connection(db_path)
    try:
        frame = pd.read_sql_query(sql, conn, params=params)
    finally:
        conn.close()

    if filters.get("account_id"):
        frame = expand_neighbourhood(frame, filters["account_id"], filters.get("hops", 1))
    return frame


def expand_neighbourhood(transactions, account_id, hops):
    """Keep transactions within `hops` steps of an account, ignoring direction.

    hops=1 keeps every transaction that touches the account.
    hops=2 also keeps transactions touching those accounts' counterparties.
    """
    if transactions.empty:
        return transactions
    keep = pd.Series(False, index=transactions.index)
    expanded = {account_id}
    frontier = {account_id}
    for _ in range(hops):
        touching = (transactions["sender_account_id"].isin(frontier)
                    | transactions["receiver_account_id"].isin(frontier))
        keep |= touching
        reached = (set(transactions.loc[touching, "sender_account_id"])
                   | set(transactions.loc[touching, "receiver_account_id"]))
        frontier = reached - expanded
        expanded |= reached
        if not frontier:
            break
    return transactions[keep].reset_index(drop=True)


def build_graph(transactions, accounts):
    """Create the MultiDiGraph with node and edge attributes."""
    graph = nx.MultiDiGraph()
    info = accounts.set_index("account_id").to_dict("index") if not accounts.empty else {}

    def ensure_node(account_id, fallback_bank):
        if account_id in graph:
            return
        details = info.get(account_id, {})
        graph.add_node(
            account_id,
            account_id=account_id,
            bank_id=details.get("bank_id", fallback_bank),
            bank_name=details.get("bank_name", "Unknown bank"),
            account_type=details.get("account_type", "unknown"),
            customer_id=details.get("customer_id"),
        )

    for row in transactions.itertuples(index=False):
        ensure_node(row.sender_account_id, row.sender_bank_id)
        ensure_node(row.receiver_account_id, row.receiver_bank_id)
        graph.add_edge(
            row.sender_account_id,
            row.receiver_account_id,
            key=row.transaction_id,
            transaction_id=row.transaction_id,
            amount=float(row.amount),
            timestamp=row.timestamp,
            channel=row.channel,
            status=row.status,
            sender_bank_id=row.sender_bank_id,
            receiver_bank_id=row.receiver_bank_id,
        )
    calculate_node_attributes(graph)
    return graph


def calculate_node_attributes(graph):
    """Add counts, money totals, net flow and degree values to every account."""
    for node in graph.nodes:
        sent = sum(data["amount"] for _, _, data in graph.out_edges(node, data=True))
        received = sum(data["amount"] for _, _, data in graph.in_edges(node, data=True))
        in_degree = graph.in_degree(node)
        out_degree = graph.out_degree(node)
        neighbours = set(graph.successors(node)) | set(graph.predecessors(node))
        counterparty_banks = {graph.nodes[n]["bank_id"] for n in neighbours}
        graph.nodes[node].update(
            transaction_count=in_degree + out_degree,
            in_degree=in_degree,
            out_degree=out_degree,
            weighted_in_degree=round(received, 2),
            weighted_out_degree=round(sent, 2),
            total_received=round(received, 2),
            total_sent=round(sent, 2),
            net_flow=round(received - sent, 2),
            connection_count=len(neighbours),
            counterparty_bank_count=len(counterparty_banks),
        )
