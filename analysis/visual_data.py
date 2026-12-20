"""
Prepares graph data for drawing with Plotly.js (Phase 3).

The output has two parts:
- "nodes" and "edges": plain lists that the page uses for details and tables.
- "plotly": arrays shaped for Plotly scatter traces (x, y, text, colours).

Colours show account TYPE only (individual, business, merchant). They do not
show risk. Risk colouring is added in a later phase.

Large networks are reduced to the most active accounts (by total money moved)
so the browser stays fast. The response says when this happened.
"""
import math

import networkx as nx

import config
from analysis.paths import simple_view

MAX_VISUAL_NODES = 200
HARD_NODE_LIMIT = 500
TYPE_COLOURS = {
    "individual": "#75A77C",  # sage green
    "business": "#A6C9A5",    # mint green
    "merchant": "#E2E8E2",    # soft grey
    "unknown": "#6F786F",     # dark grey
}


def select_display_nodes(graph, max_nodes):
    """Keep the most active accounts when the graph is too large to draw."""
    if graph.number_of_nodes() <= max_nodes:
        return graph, False
    volume = {n: graph.nodes[n]["total_sent"] + graph.nodes[n]["total_received"] for n in graph}
    ranked = sorted(graph.nodes, key=lambda n: (-volume[n], n))
    return graph.subgraph(ranked[:max_nodes]).copy(), True


def _node_size(volume):
    return max(8.0, min(30.0, 10.0 + 4.0 * math.log10(1.0 + volume)))


# Outline and marker shape by risk level. Shape and width carry the level, so it is not colour-only.
RISK_STYLE = {
    "none": ("circle", 1, "#202522"),
    "low": ("circle", 2, "#75A77C"),
    "medium": ("circle", 3, "#A6C9A5"),
    "high": ("square", 3, "#E2E8E2"),
    "critical": ("diamond", 4, "#F5F7F5"),
}


def build_visual_data(graph, max_nodes=MAX_VISUAL_NODES, risk_levels=None):
    max_nodes = max(1, min(HARD_NODE_LIMIT, int(max_nodes)))
    view_graph, truncated = select_display_nodes(graph, max_nodes)
    view = simple_view(view_graph)

    empty_plotly = {
        "edge": {"x": [], "y": []},
        "edge_midpoints": {"x": [], "y": [], "text": []},
        "nodes": {"x": [], "y": [], "text": [], "customdata": [], "color": [], "size": []},
    }
    if view.number_of_nodes() == 0:
        return {
            "nodes": [], "edges": [], "plotly": empty_plotly, "truncated": False,
            "shown_nodes": 0, "shown_edges": 0,
            "total_nodes": graph.number_of_nodes(), "notice": config.SIMULATION_NOTICE,
        }

    positions = nx.spring_layout(view, seed=config.RANDOM_SEED)

    nodes = []
    for account in sorted(view.nodes):
        details = view_graph.nodes[account]
        x, y = (float(v) for v in positions[account])
        volume = details["total_sent"] + details["total_received"]
        nodes.append({
            "account_id": account,
            "bank_id": details["bank_id"],
            "bank_name": details["bank_name"],
            "account_type": details["account_type"],
            "transaction_count": details["transaction_count"],
            "in_degree": details["in_degree"],
            "out_degree": details["out_degree"],
            "total_sent": details["total_sent"],
            "total_received": details["total_received"],
            "net_flow": details["net_flow"],
            "connection_count": details["connection_count"],
            "counterparty_bank_count": details["counterparty_bank_count"],
            "x": x, "y": y,
            "colour": TYPE_COLOURS.get(details["account_type"], TYPE_COLOURS["unknown"]),
            "size": _node_size(volume),
            "risk_level": (risk_levels or {}).get(account, "none"),
        })
    node_by_id = {n["account_id"]: n for n in nodes}

    edges = []
    for sender, receiver, data in view.edges(data=True):
        edges.append({
            "source": sender,
            "target": receiver,
            "total_amount": round(data["total_amount"], 2),
            "transaction_count": data["transaction_count"],
            "transaction_ids": list(data["transaction_ids"]),
        })

    # Plotly draws a line from each start point to each end point. A None value
    # between two edges stops the line from joining them.
    edge_x, edge_y, mid_x, mid_y, mid_text = [], [], [], [], []
    for edge in edges:
        a, b = node_by_id[edge["source"]], node_by_id[edge["target"]]
        edge_x += [a["x"], b["x"], None]
        edge_y += [a["y"], b["y"], None]
        mid_x.append((a["x"] + b["x"]) / 2)
        mid_y.append((a["y"] + b["y"]) / 2)
        mid_text.append(
            f"{edge['source']} to {edge['target']}: {edge['transaction_count']} transaction(s), "
            f"INR {edge['total_amount']:,.2f}"
        )

    plotly = {
        "edge": {"x": edge_x, "y": edge_y},
        "edge_midpoints": {"x": mid_x, "y": mid_y, "text": mid_text},
        "nodes": {
            "x": [n["x"] for n in nodes],
            "y": [n["y"] for n in nodes],
            "text": [
                f"{n['account_id']} ({n['bank_name']})<br>{n['account_type']}<br>"
                f"Risk level: {n['risk_level']}<br>"
                f"Transactions: {n['transaction_count']}<br>"
                f"Sent: INR {n['total_sent']:,.2f}<br>Received: INR {n['total_received']:,.2f}"
                for n in nodes
            ],
            "customdata": [n["account_id"] for n in nodes],
            "color": [n["colour"] for n in nodes],
            "size": [n["size"] for n in nodes],
            "symbol": [RISK_STYLE[n["risk_level"]][0] for n in nodes],
            "line_width": [RISK_STYLE[n["risk_level"]][1] for n in nodes],
            "line_color": [RISK_STYLE[n["risk_level"]][2] for n in nodes],
            "risk_level": [n["risk_level"] for n in nodes],
        },
    }
    return {
        "nodes": nodes,
        "edges": edges,
        "plotly": plotly,
        "truncated": truncated,
        "shown_nodes": view.number_of_nodes(),
        "shown_edges": view.number_of_edges(),
        "total_nodes": graph.number_of_nodes(),
        "notice": config.SIMULATION_NOTICE,
    }
