"""
Merchant guard (Phase 4): reduces false alarms on busy legitimate businesses.

A high-volume merchant pays and receives money from many accounts all the time.
That can look a little like a funnel. The guard holds back a finding about a
business or merchant account that has a busy, normal-looking profile, UNLESS
the evidence is strong enough to override it.

Held-back findings are not deleted. They are listed separately with the reason,
so an investigator can still see them.
"""
def has_busy_business_profile(account, graph, activity, guard):
    """True if the account is a business or merchant with many partners on many days."""
    if account not in graph:
        return False
    stats = activity.get(account, {"active_days": 0, "counterparties": 0})
    return (graph.nodes[account]["account_type"] in guard["account_types"]
            and stats["counterparties"] >= guard["min_counterparties"]
            and stats["active_days"] >= guard["min_active_days"])


def apply_merchant_guard(findings, graph, activity, settings):
    """Split findings into (reported, held_back)."""
    guard = settings["merchant_guard"]
    reported, held_back = [], []
    for finding in findings:
        account = finding["primary_account"]
        overrides = (finding["pattern_type"] in guard["override_patterns"]
                     and finding["confidence"] >= guard["override_confidence"])
        if has_busy_business_profile(account, graph, activity, guard) and not overrides:
            held = dict(finding)
            held["reason_codes"] = finding["reason_codes"] + ["MERCHANT_PROFILE_GUARD"]
            held["suppressed"] = True
            held["suppression_reason"] = (
                "The account has a busy business or merchant profile "
                f"({activity[account]['counterparties']} counterparties on "
                f"{activity[account]['active_days']} active days). "
                f"The {finding['pattern_title'].lower()} evidence cannot override the guard "
                f"at this level (score {finding['confidence']:.2f}; overrides need "
                f"{guard['override_confidence']:.2f} or more from: "
                f"{', '.join(guard['override_patterns'])})."
            )
            held_back.append(held)
        else:
            reported.append(finding)
    return reported, held_back

