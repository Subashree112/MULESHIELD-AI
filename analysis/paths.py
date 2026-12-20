"""
Following money through the network (Phase 3).

Two kinds of exploration are provided:

1. trace_money(): starting from one account, follow the money forward (or
   backward) through up to a few hops. Each reachable account is reported once,
   using the shortest route found.
2. find_paths(): list every route of up to a few hops from one account to another.

Both work on a "simple view": one arrow per pair of accounts, with the
amounts added together. This makes the routes easier to read.

"limiting_amount" on a route is the smallest total on any single hop. It is an
upper limit on how much money could have travelled the whole route.
"""
import itertools

import networkx as nx

MAX_PATH_HOPS = 4
MAX_TRACE_RESULTS = 200
MAX_PATHS = 100


def simple_view(graph):
    """Collapse many transactions between the same pair into one arrow."""
    view = nx.DiGraph()
    view.add_nodes_from(graph.nodes)
    for sender, receiver, data in graph.edges(data=True):
        if view.has_edge(sender, receiver):
            view[sender][receiver]["total_amount"] += data["amount"]
            view[sender][receiver]["transaction_count"] += 1
            view[sender][receiver]["transaction_ids"].append(data["transaction_id"])
        else:
            view.add_edge(
                sender,
                receiver,
                total_amount=data["amount"],
                transaction_count=1,
                transaction_ids=[data["transaction_id"]],
            )
    return view


def hop_detail(view, sender, receiver):
    """Summary of one hop: who paid whom, how much, and which transactions."""
    edge = view[sender][receiver]
    return {
        "from_account": sender,
        "to_account": receiver,
        "amount": round(edge["total_amount"], 2),
        "transaction_ids": list(edge["transaction_ids"]),
    }


def _clamp(value, low, high):
    return max(low, min(high, int(value)))


def trace_money(graph, start, direction="out", max_hops=3, min_amount=0.0,
                max_results=MAX_TRACE_RESULTS):
    """Follow money from `start`.

    direction="out": where did the money go?
    direction="in":  where did the money come from?
    """
    if direction not in ("out", "in"):
        raise ValueError("direction must be 'out' or 'in'")
    if start not in graph:
        raise ValueError(f"account {start} is not in the current graph")
    max_hops = _clamp(max_hops, 1, MAX_PATH_HOPS)
    max_results = _clamp(max_results, 1, MAX_TRACE_RESULTS)

    view = simple_view(graph)
    outward = direction == "out"
    visited = {start}
    results = []
    # Each item on the frontier: (account, path so far, hop details, limiting amount)
    frontier = [(start, [start], [], float("inf"))]

    for depth in range(1, max_hops + 1):
        next_frontier = []
        for account, path, hops, limit in frontier:
            neighbours = view.successors(account) if outward else view.predecessors(account)
            for other in sorted(neighbours):
                sender, receiver = (account, other) if outward else (other, account)
                total = view[sender][receiver]["total_amount"]
                if total < min_amount or other in visited:
                    continue
                visited.add(other)
                new_limit = min(limit, total)
                new_path = path + [other]
                new_hops = hops + [hop_detail(view, sender, receiver)]
                results.append({
                    "account_id": other,
                    "hops": depth,
                    "bank_name": graph.nodes[other]["bank_name"],
                    "account_type": graph.nodes[other]["account_type"],
                    "path": new_path,
                    "limiting_amount": round(new_limit, 2),
                    "hop_details": new_hops,
                })
                next_frontier.append((other, new_path, new_hops, new_limit))
                if len(results) >= max_results:
                    return _trace_result(start, direction, max_hops, min_amount, results)
        frontier = next_frontier
        if not frontier:
            break
    return _trace_result(start, direction, max_hops, min_amount, results)


def _trace_result(start, direction, max_hops, min_amount, results):
    return {
        "start_account": start,
        "direction": direction,
        "max_hops": max_hops,
        "min_hop_amount": round(float(min_amount), 2),
        "reached_count": len(results),
        "reached": results,
    }


def find_paths(graph, source, target, max_hops=4, max_paths=20):
    """List routes from `source` to `target` with at most `max_hops` hops."""
    if source not in graph:
        raise ValueError(f"account {source} is not in the current graph")
    if target not in graph:
        raise ValueError(f"account {target} is not in the current graph")
    if source == target:
        raise ValueError("source and target must be different accounts")
    max_hops = _clamp(max_hops, 1, MAX_PATH_HOPS)
    max_paths = _clamp(max_paths, 1, MAX_PATHS)

    view = simple_view(graph)
    routes = []
    all_routes = nx.all_simple_paths(view, source, target, cutoff=max_hops)
    for path in itertools.islice(all_routes, max_paths):
        hops = [hop_detail(view, a, b) for a, b in zip(path, path[1:])]
        routes.append({
            "path": path,
            "hops": len(path) - 1,
            "limiting_amount": round(min(h["amount"] for h in hops), 2),
            "hop_details": hops,
        })
    routes.sort(key=lambda r: (r["hops"], r["path"]))
    return {
        "source": source,
        "target": target,
        "max_hops": max_hops,
        "route_count": len(routes),
        "routes": routes,
    }
