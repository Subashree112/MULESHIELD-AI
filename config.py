"""
MULESHIELD AI - central configuration.

Every setting the app uses lives here so beginners can find and change it
in one place. Nothing in this file is a secret or a credential.
"""
import os


def _load_dotenv(path):
    """Read KEY=VALUE lines from a .env file. Real environment variables always win.

    This avoids an extra dependency. The file is optional and never required.
    """
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as handle:
        for raw in handle:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


def _env_bool(name, default):
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name, default, low, high):
    raw = os.environ.get(name, "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        value = default
    return max(low, min(high, value))

# ---------------------------------------------------------------------------
# Project paths (all relative to this file, so the project runs from any folder)
# ---------------------------------------------------------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_load_dotenv(os.path.join(BASE_DIR, ".env"))  # optional local settings, see .env.example
DATA_DIR = os.path.join(BASE_DIR, "data")
# Set MULESHIELD_DB_PATH to keep the database somewhere else.
DATABASE_PATH = os.environ.get("MULESHIELD_DB_PATH") or os.path.join(DATA_DIR, "muleshield.db")

# Security and upload settings (all overridable with environment variables).
SECRET_KEY = os.environ.get("MULESHIELD_SECRET_KEY") or None  # None: a local key file is used
CSRF_ENABLED = _env_bool("MULESHIELD_CSRF", True)
MAX_UPLOAD_MB = _env_int("MULESHIELD_MAX_UPLOAD_MB", 10, 1, 100)
# On an empty database, load the standard synthetic dataset and run detection once.
AUTO_SEED = _env_bool("MULESHIELD_AUTO_SEED", True)

# ---------------------------------------------------------------------------
# Application identity
# ---------------------------------------------------------------------------
APP_NAME = "MULESHIELD AI"
APP_TAGLINE = "Intelligent Cross-Bank Transaction Network Investigation"
APP_VERSION = "0.1.0"
SCHEMA_VERSION = "3"  # 2 added case tables; 3 adds import history, stored detection runs, reviews, evaluation runs

SIMULATION_NOTICE = (
    "Simulation: all data is synthetic. "
    "A risk score is an indicator for human review, not proof of criminal activity."
)

# ---------------------------------------------------------------------------
# Web server settings (local only - the app never listens on the internet)
# ---------------------------------------------------------------------------
HOST = "127.0.0.1"
PORT = 5000

# ---------------------------------------------------------------------------
# Reproducibility: the same seed always produces the same synthetic dataset.
# Used from Phase 2 onwards.
# ---------------------------------------------------------------------------
RANDOM_SEED = 42

# ---------------------------------------------------------------------------
# Phase 2: synthetic banking dataset
# All banks, customers, accounts and transactions below are INVENTED.
# ---------------------------------------------------------------------------
DATASET_CURRENCY = "INR"
DATASET_START_DATE = "2026-01-01"  # first day of the synthetic period
DATASET_DAYS = 90                  # length of the synthetic period in days

# Dataset size = number of accounts. The generator may finish a little above
# the target because it always completes the last scenario it started.
DATASET_SIZES = {"small": 120, "standard": 300, "large": 1000}
DEFAULT_DATASET_SIZE = "standard"
MIN_DATASET_ACCOUNTS = 10
MAX_DATASET_ACCOUNTS = 5000

# 0 = no background noise, 1 = default, 2 = roughly twice as much noise.
NOISE_LEVEL = 1.0

# Relative weights for how often each scenario is chosen while building the
# dataset. They are normalised automatically, so they do not need to add to 1.
SCENARIO_PROPORTIONS = {
    "normal_banking": 0.50,
    "legitimate_merchant": 0.15,
    "suspicious_funnel": 0.10,
    "rapid_passthrough": 0.08,
    "circular_network": 0.07,
    "mixed": 0.10,
}

# Four fictional banks. The names are invented and do not refer to any real bank.
BANKS = [
    {"bank_id": "BNK01", "bank_code": "NSB", "bank_name": "Northwind Savings Bank (Synthetic)"},
    {"bank_id": "BNK02", "bank_code": "MFB", "bank_name": "Meridian Federal Bank (Synthetic)"},
    {"bank_id": "BNK03", "bank_code": "HTC", "bank_name": "Harbor Trust Co-operative (Synthetic)"},
    {"bank_id": "BNK04", "bank_code": "CDB", "bank_name": "Crestline Digital Bank (Synthetic)"},
]

# ---------------------------------------------------------------------------
# Phase 4: suspicious pattern detection thresholds
#
# These are RULE thresholds, not learned values. Each one is a plain number you
# can change to see how the findings respond. Detection never reads the
# generator's ground-truth labels.
#
# A finding means "this pattern matches the rule". It is an indicator for a
# human to review, not proof of criminal activity.
# ---------------------------------------------------------------------------
DETECTION = {
    # Only transactions with these statuses are analysed.
    "statuses": ["completed"],

    # FUNNEL: an account receives from several different accounts and passes
    # most of the money on to a few destinations.
    "funnel": {
        "min_sources": 4,            # distinct senders needed
        "min_forward_ratio": 0.8,    # at least 80% of the money received is passed on
        "max_forward_ratio": 1.2,    # more than 120% passed on suggests other money mixed in
        "max_destinations": 2,       # forwarding to more than 2 accounts is not treated as a funnel
        "fast_forward_hours": 96,    # forwarding within 4 days counts as "fast" (raises confidence)
        "max_median_forward_hours": 120,  # slower forwarding (median over 5 days) is not reported
    },

    # PASS-THROUGH: an account receives money and sends nearly all of it on
    # within a short time, several times.
    "pass_through": {
        "min_amount": 1000,          # ignore very small payments
        "max_delay_minutes": 60,     # the forwarding must happen within this time
        "min_forward_ratio": 0.85,   # at least 85% of the payment is sent on
        "max_forward_ratio": 1.05,   # not much more than was received
        "min_events": 2,             # the pattern must repeat at least this many times
    },

    # CIRCULAR: money travels around a closed loop of accounts.
    "circular": {
        "min_cycle_length": 3,       # shortest loop (A -> B -> C -> A)
        "max_cycle_length": 5,       # longest loop searched
        "min_cycle_amount": 20000,   # every hop must move at least this much (INR)
        "max_hop_gap_hours": 72,     # each hop must follow the previous one within this time
        "max_span_days": 14,         # the whole loop must finish within this many days
        "min_loop_ratio": 0.8,       # the amount may shrink at most 20% around the loop
        "min_banks": 2,              # the loop must cross at least this many banks
        "max_cycles_examined": 20000,  # safety limit on how many loops are checked
    },

    # MERCHANT GUARD: business and merchant accounts that are busy in a normal
    # way are held back unless the evidence is strong. This reduces false alarms.
    "merchant_guard": {
        "account_types": ["merchant", "business"],
        "min_counterparties": 15,    # distinct accounts they trade with
        "min_active_days": 20,       # days with at least one transaction
        "override_confidence": 0.85, # evidence at least this strong can still be reported
        # Only these patterns can override the guard. Many paying customers is the
        # normal shape of a merchant, so a funnel alone cannot override it. Repeated
        # rapid pass-through or closed loops of money are not explained by normal trade.
        "override_patterns": ["pass_through", "circular_flow"],
    },

    # NETWORKS: findings that share accounts are grouped into one network.
    "network": {
        "min_involved_accounts": 3,
    },

    # Labels for the confidence score (score = rule-match strength, not a probability).
    "confidence_levels": {"high": 0.8, "medium": 0.6},
}

# ----------------------------------------------------------------------
# Phase 5: explainable risk score (0-100) for each flagged account.
# The score is a sum of components. Each component has a maximum number of
# points, and the weights must add up to 100 (checked by the tests).
# A score is an ordering aid for review. It is NOT a probability of crime.
# ----------------------------------------------------------------------
RISK = {
    "weights": {
        "funnel": 20,          # best funnel evidence (confidence, new transactions only)
        "pass_through": 20,    # best rapid pass-through evidence
        "circular_flow": 25,   # best circular-loop evidence (weighted highest: closed loops are hard to explain)
        "network": 10,         # other flagged accounts in the same network
        "money_flow": 10,      # share of the account's money that is tied to reported findings
        "volume": 5,           # size of the flagged money (log scale)
        "repetition": 10,      # further findings that add NEW transactions
    },
    # Lowest score for each level. Levels: low < medium <= high <= critical.
    "level_minimums": {"low": 0, "medium": 25, "high": 50, "critical": 75},
    # Critical needs evidence from at least this many separate findings.
    # A single finding can never make an account Critical on its own.
    "critical_min_findings": 2,
    "money_flow_full_share": 0.5,       # share of total money that gives full money-flow points
    "volume_saturation_inr": 1000000,   # flagged money at which volume points are full (INR 10 lakh)
    "network_saturation_accounts": 5,   # other flagged accounts in the network for full network points
    "repetition_saturation": 3,         # extra findings for full repetition points
    # Busy business and merchant accounts (see DETECTION["merchant_guard"]) are capped at this
    # score unless a strong override pattern is present, so ordinary trade cannot reach High or Critical.
    "merchant_score_cap": 49,
}

# ----------------------------------------------------------------------
# Phase 6: evaluation settings. Used ONLY by the evaluation package.
# Nothing here changes how detection or risk scoring behaves in normal use.
# The experiments below run on copies of DETECTION, so config.DETECTION is never changed.
# ----------------------------------------------------------------------
EVALUATION = {
    # Which planted patterns count as truth for each rule (see evaluation/ground_truth.py).
    "truth_map": {
        "funnel": ["funnel_collector", "funnel_mule"],
        "pass_through": ["passthrough_mule", "multi_network_mule"],
        "circular_flow": ["circular_member"],
    },
    # A group of suspicious accounts linked by transactions counts as a true network
    # if it has at least this many accounts.
    "truth_network_min_accounts": 3,
    # Risk-score cut-offs for the precision-recall curve. An account is predicted positive
    # if its score is at least the cut-off.
    "risk_cutoffs": [10, 20, 25, 30, 35, 40, 45, 50, 60, 75],
    # Named experiments. Each one changes a few DETECTION values on a copy and re-runs detection.
    "experiments": [
        {"name": "Current settings (baseline)", "overrides": {}},
        {"name": "Stricter funnel (6 senders minimum)", "overrides": {"funnel.min_sources": 6}},
        {"name": "Looser funnel (3 senders, up to 3 destinations)",
         "overrides": {"funnel.min_sources": 3, "funnel.max_destinations": 3}},
        {"name": "Stricter pass-through (3 events minimum)", "overrides": {"pass_through.min_events": 3}},
        {"name": "Higher pass-through amount (INR 5,000)", "overrides": {"pass_through.min_amount": 5000}},
        {"name": "Lower circular amount (INR 5,000 per hop)", "overrides": {"circular.min_cycle_amount": 5000}},
    ],
    # Threshold sweeps: change one value at a time and record precision and recall.
    "sweeps": [
        {"name": "Funnel: minimum senders", "path": "funnel.min_sources", "values": [3, 4, 5, 6, 8]},
        {"name": "Funnel: minimum forward ratio", "path": "funnel.min_forward_ratio",
         "values": [0.6, 0.7, 0.8, 0.9]},
        {"name": "Pass-through: minimum events", "path": "pass_through.min_events", "values": [2, 3, 4]},
        {"name": "Circular: minimum amount per hop", "path": "circular.min_cycle_amount",
         "values": [5000, 10000, 20000, 50000]},
    ],
}
