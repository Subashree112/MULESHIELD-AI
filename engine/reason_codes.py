"""
Reason codes and pattern names (Phase 4).

Every finding lists the reason codes that fired, so an investigator can see
exactly which rule matched and why. The descriptions are shown in the dashboard.
"""

PATTERN_ORDER = ("funnel", "pass_through", "circular_flow")

PATTERN_TITLES = {
    "funnel": "Funnel account",
    "pass_through": "Rapid pass-through",
    "circular_flow": "Circular flow",
}

REASON_CODES = {
    "FUNNEL_MANY_SOURCES": "Received money from several different accounts.",
    "FUNNEL_FORWARDS_ONWARD": "Passed on most of the money it received.",
    "FUNNEL_FEW_DESTINATIONS": "Passed the money on to only a few accounts.",
    "FUNNEL_FAST_FORWARD": "Passed the money on soon after receiving it.",
    "PASS_THROUGH_REPEATED": "Showed the same receive-and-send pattern more than once.",
    "PASS_THROUGH_FAST_OUTFLOW": "Sent most of each payment on within the short time limit.",
    "CIRCULAR_LOOP_CLOSED": "Money travelled around a closed loop back to where it started.",
    "CIRCULAR_AMOUNT_PRESERVED": "Most of the amount was kept along the loop.",
    "CIRCULAR_TIMED_HOPS": "Each hop followed the previous one within the allowed time gap.",
    "CIRCULAR_MULTI_BANK": "The loop crossed more than one bank.",
    "NETWORK_LINKED": "Shares accounts with other findings, so they form one connected network.",
    "MERCHANT_PROFILE_GUARD": "Busy business or merchant profile. The finding was held back because the evidence was not strong enough to override it.",
}

UNCERTAINTY = {
    "funnel": (
        "Collecting money from several people and passing it on can be legitimate, for example "
        "a group collection, a shared bill or a supplier payment. The purpose of the payments "
        "must be checked by a person."
    ),
    "pass_through": (
        "Money arriving and leaving quickly can also be legitimate, for example a payment "
        "passed straight to a supplier or a family member. A person must confirm the purpose."
    ),
    "circular_flow": (
        "Money returning to its starting point can be legitimate, for example repaying a loan "
        "through several people or a business settling its own accounts. A person must check the "
        "purpose of each payment."
    ),
}
