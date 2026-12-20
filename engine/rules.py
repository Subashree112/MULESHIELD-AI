"""
The three suspicious-pattern rules (Phase 4).

Each rule reads only the transactions (amounts, times, senders, receivers and
banks). None of them reads the generator's ground-truth labels.

Every rule returns a list of findings. A finding contains:
- primary_account: the account the rule is about
- flagged_accounts: accounts the rule itself flags
- account_ids: all accounts involved (including counterparties, which are NOT flagged)
- transaction_ids: the transactions that support the finding
- evidence, reason_codes, confidence and a plain-language summary

Confidence is a rule-match strength between 0 and 0.95. It is NOT a probability
that the account is criminal.
"""
from collections import defaultdict
from datetime import timedelta

import networkx as nx

from engine.common import (
    cap_score,
    group_by,
    hours_between,
    latest_before,
    median,
    minutes_between,
)
from engine.reason_codes import PATTERN_TITLES, UNCERTAINTY


def _ordered(records):
    """Time-ordered copy of the records, without self-transfers.

    The rules rely on time order, so they sort their own input instead of trusting
    the caller. A payment to the same account is not a flow between accounts.
    """
    return sorted((t for t in records if t.sender != t.receiver),
                  key=lambda t: (t.time, t.txn_id))


def _finding(pattern, primary, flagged, involved, txns, banks, evidence, reasons,
             confidence, summary):
    return {
        "pattern_type": pattern,
        "pattern_title": PATTERN_TITLES[pattern],
        "primary_account": primary,
        "flagged_accounts": sorted(flagged),
        "account_ids": sorted(involved),
        "bank_ids": sorted(banks),
        "transaction_ids": sorted({t.txn_id for t in txns}),
        "evidence": evidence,
        "reason_codes": reasons,
        "confidence": cap_score(confidence),
        "summary": summary,
        "uncertainty": UNCERTAINTY[pattern],
        "suppressed": False,
        "suppression_reason": None,
    }


# ----------------------------------------------------------------------
# 1. Funnel accounts
# ----------------------------------------------------------------------
def detect_funnels(records, graph, settings):
    """An account receives from several senders and passes most of it on to a few accounts."""
    records = _ordered(records)
    rule = settings["funnel"]
    incoming = group_by(records, "receiver")
    outgoing = group_by(records, "sender")
    findings = []

    for account in sorted(incoming):
        ins = incoming[account]
        senders = {t.sender for t in ins}
        if len(senders) < rule["min_sources"]:
            continue
        outs = [t for t in outgoing.get(account, []) if t.receiver != account]
        if not outs:
            continue

        in_total = sum(t.amount for t in ins)
        out_total = sum(t.amount for t in outs)
        if in_total <= 0:
            continue
        ratio = out_total / in_total
        if ratio < rule["min_forward_ratio"] or ratio > rule["max_forward_ratio"]:
            continue

        destinations = {t.receiver for t in outs}
        if len(destinations) > rule["max_destinations"]:
            continue

        in_times = [t.time for t in ins]
        lags = []
        for t in outs:
            index = latest_before(in_times, t.time)
            if index is not None:
                lags.append(hours_between(in_times[index], t.time))
        median_lag = median(lags) if lags else None
        if median_lag is None or median_lag > rule["max_median_forward_hours"]:
            continue  # money that sits for days is not a funnel
        fast = median_lag <= rule["fast_forward_hours"]

        source_factor = min(1.0, (len(senders) - rule["min_sources"]) / (2.0 * rule["min_sources"]))
        speed_factor = 1.0 if fast else 0.5
        destination_factor = 1.0 if len(destinations) <= 2 else 0.5
        confidence = (0.4 + 0.2 * source_factor + 0.2 * min(1.0, ratio)
                      + 0.2 * speed_factor + 0.1 * destination_factor)

        reasons = ["FUNNEL_MANY_SOURCES", "FUNNEL_FORWARDS_ONWARD", "FUNNEL_FEW_DESTINATIONS"]
        if fast:
            reasons.append("FUNNEL_FAST_FORWARD")

        banks = {account_bank(ins, account)}
        banks |= {t.sender_bank for t in ins} | {t.receiver_bank for t in outs}
        evidence = {
            "distinct_sources": len(senders),
            "destinations": len(destinations),
            "inflow_total": round(in_total, 2),
            "forward_total": round(out_total, 2),
            "forward_ratio": round(ratio, 3),
            "median_forward_lag_hours": round(median_lag, 1) if median_lag is not None else None,
            "payments_received": len(ins),
            "payments_forwarded": len(outs),
        }
        summary = (f"{account} received money from {len(senders)} different accounts and passed on "
                   f"{ratio:.0%} of it to {len(destinations)} account(s).")
        findings.append(_finding(
            "funnel", account, {account}, {account} | senders | destinations,
            ins + outs, banks, evidence, reasons, confidence, summary,
        ))
    return findings


def account_bank(transactions, account):
    """The bank of `account`, read from the first transaction that involves it."""
    for t in transactions:
        if t.receiver == account:
            return t.receiver_bank
        if t.sender == account:
            return t.sender_bank
    return None


# ----------------------------------------------------------------------
# 2. Rapid pass-through accounts
# ----------------------------------------------------------------------
def detect_pass_through(records, graph, settings):
    """An account receives a payment and sends most of it on within a short time, repeatedly."""
    records = _ordered(records)
    rule = settings["pass_through"]
    incoming = group_by(records, "receiver")
    outgoing = group_by(records, "sender")
    delay = timedelta(minutes=rule["max_delay_minutes"])
    findings = []

    for account in sorted(set(incoming) & set(outgoing)):
        outs = outgoing[account]
        events = []
        for inflow in incoming[account]:
            if inflow.amount < rule["min_amount"] or inflow.sender == account:
                continue
            deadline = inflow.time + delay
            matched = []
            for out in outs:
                if out.time <= inflow.time:
                    continue
                if out.time > deadline:
                    break
                if out.receiver in (account, inflow.sender):
                    continue
                matched.append(out)
            if not matched:
                continue
            forwarded = sum(t.amount for t in matched)
            ratio = forwarded / inflow.amount
            if ratio < rule["min_forward_ratio"] or ratio > rule["max_forward_ratio"]:
                continue
            events.append({
                "inflow": inflow,
                "matched": matched,
                "ratio": ratio,
                "delay_minutes": minutes_between(inflow.time, matched[-1].time),
            })

        if len(events) < rule["min_events"]:
            continue

        delays = [e["delay_minutes"] for e in events]
        median_delay = median(delays)
        ratios = [e["ratio"] for e in events]
        sources = {e["inflow"].sender for e in events}
        onward = {t.receiver for e in events for t in e["matched"]}
        event_txns = [e["inflow"] for e in events] + [t for e in events for t in e["matched"]]
        involved = {account} | sources | onward
        banks = {t.sender_bank for t in event_txns} | {t.receiver_bank for t in event_txns}

        confidence = (0.5
                      + 0.25 * min(1.0, (len(events) - rule["min_events"]) / 3.0)
                      + 0.25 * (1.0 - min(1.0, median_delay / rule["max_delay_minutes"])))
        reasons = ["PASS_THROUGH_REPEATED", "PASS_THROUGH_FAST_OUTFLOW"]
        evidence = {
            "events": len(events),
            "median_delay_minutes": round(median_delay, 1),
            "average_forward_ratio": round(sum(ratios) / len(ratios), 3),
            "distinct_sources": len(sources),
            "distinct_onward_accounts": len(onward),
            "total_received": round(sum(e["inflow"].amount for e in events), 2),
            "total_forwarded": round(sum(t.amount for e in events for t in e["matched"]), 2),
        }
        summary = (f"{account} passed on most of {len(events)} incoming payment(s) within "
                   f"{rule['max_delay_minutes']} minutes (median {median_delay:.0f} minutes).")
        findings.append(_finding(
            "pass_through", account, {account}, involved, event_txns, banks,
            evidence, reasons, confidence, summary,
        ))
    return findings


# ----------------------------------------------------------------------
# 3. Circular flows
# ----------------------------------------------------------------------
def detect_circular_flows(records, graph, settings):
    """Money travels around a closed loop of 3 to 5 accounts, across banks, and comes back."""
    rule = settings["circular"]
    min_amount = rule["min_cycle_amount"]
    records = _ordered(records)

    # Every hop of a loop must move at least min_cycle_amount, so smaller
    # transfers can be left out before searching. This keeps the search fast
    # without missing any loop.
    pairs = defaultdict(list)
    for t in records:
        if t.amount >= min_amount:
            pairs[(t.sender, t.receiver)].append(t)
    if not pairs:
        return []

    directed = nx.DiGraph()
    directed.add_edges_from(pairs.keys())
    findings = []
    seen = set()
    examined = 0
    limit_reached = False

    components = sorted(nx.strongly_connected_components(directed), key=lambda c: min(c))
    for component in components:
        if len(component) < rule["min_cycle_length"] or limit_reached:
            continue
        sub = directed.subgraph(component)
        for cycle in nx.simple_cycles(sub, length_bound=rule["max_cycle_length"]):
            examined += 1
            if examined > rule["max_cycles_examined"]:
                limit_reached = True
                break
            if len(cycle) < rule["min_cycle_length"] or frozenset(cycle) in seen:
                continue
            found = _find_loop_chain(cycle, pairs, rule)
            if found is None:
                continue
            seen.add(frozenset(cycle))
            chain, loop_amount, loop_ratio, span_days, banks = found
            gaps = [round(hours_between(chain[i].time, chain[i + 1].time), 1)
                    for i in range(len(chain) - 1)]
            first = min(cycle)
            confidence = (0.5
                          + 0.2 * min(1.0, loop_ratio)
                          + 0.15 * min(1.0, (len(banks) - 1) / 2.0)
                          + 0.1 * (1.0 - min(1.0, span_days / rule["max_span_days"])))
            reasons = ["CIRCULAR_LOOP_CLOSED", "CIRCULAR_AMOUNT_PRESERVED", "CIRCULAR_TIMED_HOPS"]
            if len(banks) >= 2:
                reasons.append("CIRCULAR_MULTI_BANK")
            evidence = {
                "loop_accounts": len(cycle),
                "loop_order": list(cycle),
                "banks_crossed": len(banks),
                "smallest_hop_amount": round(loop_amount, 2),
                "amount_kept_ratio": round(loop_ratio, 3),
                "span_days": round(span_days, 2),
                "hop_gaps_hours": gaps,
            }
            summary = (f"Money went round a loop of {len(cycle)} accounts across {len(banks)} bank(s) "
                       f"and returned to {first} within {span_days:.1f} days, keeping at least "
                       f"{loop_ratio:.0%} of the amount.")
            findings.append(_finding(
                "circular_flow", first, set(cycle), set(cycle), chain, banks,
                evidence, reasons, confidence, summary,
            ))
            if examined > rule["max_cycles_examined"]:
                limit_reached = True
                break
    return findings


def _find_loop_chain(cycle, pairs, rule):
    """Try to pick one payment per hop, in time order, that closes the loop.

    Returns (chain, smallest_amount, amount_kept_ratio, span_days, banks) or None.
    The search is greedy: each hop takes the earliest payment that follows the
    previous one within the allowed time gap.
    """
    # The loop may start with any of its hops, so every rotation is tried. Trying
    # only one rotation made the result depend on the order networkx returns cycles.
    for offset in range(len(cycle)):
        rotated = cycle[offset:] + cycle[:offset]
        found = _chain_from(rotated, pairs, rule)
        if found is not None:
            return found
    return None


def _chain_from(cycle, pairs, rule):
    hops = [(cycle[i], cycle[(i + 1) % len(cycle)]) for i in range(len(cycle))]
    max_gap = timedelta(hours=rule["max_hop_gap_hours"])
    max_span = timedelta(days=rule["max_span_days"])

    for start in pairs.get(hops[0], []):
        chain = [start]
        for hop in hops[1:]:
            previous = chain[-1].time
            candidates = [t for t in pairs.get(hop, []) if previous <= t.time <= previous + max_gap]
            if not candidates:
                break
            chain.append(candidates[0])
        if len(chain) != len(hops):
            continue

        amounts = [t.amount for t in chain]
        loop_amount = min(amounts)
        if loop_amount < rule["min_cycle_amount"]:
            continue
        loop_ratio = loop_amount / max(amounts)
        if loop_ratio < rule["min_loop_ratio"]:
            continue
        span = chain[-1].time - chain[0].time
        if span > max_span:
            continue
        banks = {t.sender_bank for t in chain}
        if len(banks) < rule["min_banks"]:
            continue
        return chain, loop_amount, loop_ratio, span.total_seconds() / 86400.0, banks
    return None
