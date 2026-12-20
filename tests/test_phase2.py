"""
Phase 2 tests: synthetic dataset generation, validation, storage, CSV export and API.

Run with:  python -m pytest -v tests/test_phase2.py
Every test uses temporary databases, so data/muleshield.db is never changed.
"""
import copy
import csv
import hashlib
import io
from collections import Counter, defaultdict
from datetime import datetime, timedelta

import pytest

import config
from app import create_app
from generator.storage import TABLE_COLUMNS, dataset_summary, export_csv, fetch_rows, save_dataset
from generator.synthetic import SCENARIO_NAMES, DatasetBuilder, generate_dataset, normalize_mix
from generator.validation import validate_dataset

SINGLE_SCENARIO_TARGET = 40


@pytest.fixture(scope="module")
def dataset():
    """One default-mix dataset shared by many tests (generated once for speed)."""
    return generate_dataset(target_accounts=300)


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "phase2.db")


@pytest.fixture
def client(db_path):
    app = create_app(db_path)
    app.config["TESTING"] = True
    with app.test_client() as test_client:
        yield test_client


def labels_by_account(data):
    return {row["account_id"]: row for row in data["evaluation_labels"]}


def pattern_accounts(data, pattern):
    return [row["account_id"] for row in data["evaluation_labels"] if row["pattern"] == pattern]


def transactions_of(data, account_id):
    incoming = [t for t in data["transactions"] if t["receiver_account_id"] == account_id]
    outgoing = [t for t in data["transactions"] if t["sender_account_id"] == account_id]
    return incoming, outgoing


# ----------------------------------------------------------------------
# Reproducibility
# ----------------------------------------------------------------------
def test_same_seed_gives_identical_dataset():
    first = generate_dataset(seed=42, target_accounts=200)
    second = generate_dataset(seed=42, target_accounts=200)
    assert first == second


def test_different_seed_gives_different_dataset():
    first = generate_dataset(seed=42, target_accounts=200)
    other = generate_dataset(seed=7, target_accounts=200)
    assert first["transactions"] != other["transactions"]


def test_default_seed_comes_from_config():
    default = generate_dataset(target_accounts=150)
    explicit = generate_dataset(seed=config.RANDOM_SEED, target_accounts=150)
    assert default == explicit
    assert default["metadata"]["seed"] == config.RANDOM_SEED


# ----------------------------------------------------------------------
# Validation and uniqueness
# ----------------------------------------------------------------------
def test_generated_dataset_passes_validation(dataset):
    assert validate_dataset(dataset) == []


def test_all_identifiers_are_unique(dataset):
    for table, key in (("banks", "bank_id"), ("customers", "customer_id"),
                       ("accounts", "account_id"), ("transactions", "transaction_id")):
        values = [row[key] for row in dataset[table]]
        assert len(values) == len(set(values)), f"duplicate {key} values"


def test_identifier_formats(dataset):
    assert all(t["transaction_id"].startswith("TXN") for t in dataset["transactions"])
    assert all(a["account_id"].startswith("ACC") for a in dataset["accounts"])
    assert all(c["customer_id"].startswith("CUS") for c in dataset["customers"])


def test_every_account_has_exactly_one_label(dataset):
    labelled = Counter(row["account_id"] for row in dataset["evaluation_labels"])
    accounts = {a["account_id"] for a in dataset["accounts"]}
    assert set(labelled) == accounts
    assert all(count == 1 for count in labelled.values())


def test_amounts_positive_with_two_decimals(dataset):
    for txn in dataset["transactions"]:
        assert txn["amount"] > 0
        assert round(txn["amount"], 2) == txn["amount"]


def test_timestamps_inside_period(dataset):
    start = datetime.fromisoformat(config.DATASET_START_DATE)
    end = start + timedelta(days=config.DATASET_DAYS)
    for txn in dataset["transactions"]:
        when = datetime.fromisoformat(txn["timestamp"])
        assert start <= when <= end


def test_status_and_channel_values(dataset):
    assert {t["status"] for t in dataset["transactions"]} <= {"completed", "pending", "failed", "reversed"}
    assert {t["channel"] for t in dataset["transactions"]} <= {"UPI", "IMPS", "NEFT", "RTGS", "CARD"}
    assert all(t["currency"] == "INR" for t in dataset["transactions"])


def test_completed_transactions_are_the_majority(dataset):
    completed = sum(1 for t in dataset["transactions"] if t["status"] == "completed")
    assert completed / len(dataset["transactions"]) > 0.85


# ----------------------------------------------------------------------
# Realism: account types, banks, scenarios
# ----------------------------------------------------------------------
def test_multiple_banks_and_account_types_used(dataset):
    assert len({a["bank_id"] for a in dataset["accounts"]}) == len(config.BANKS)
    assert {a["account_type"] for a in dataset["accounts"]} == {"individual", "business", "merchant"}


def test_every_default_scenario_appears(dataset):
    scenarios = {row["scenario"] for row in dataset["evaluation_labels"]}
    assert scenarios == set(SCENARIO_NAMES)


def test_suspicious_share_is_a_minority(dataset):
    labels = dataset["evaluation_labels"]
    share = sum(row["is_suspicious"] for row in labels) / len(labels)
    assert 0.05 <= share <= 0.40, f"suspicious share {share:.2%} is outside the expected band"


def test_legitimate_merchant_is_high_volume_but_not_suspicious(dataset):
    merchants = [a["account_id"] for a in dataset["accounts"] if a["account_type"] == "merchant"]
    assert merchants
    labels = labels_by_account(dataset)
    incoming_counts = Counter(t["receiver_account_id"] for t in dataset["transactions"])
    busiest = max(merchants, key=lambda m: incoming_counts[m])
    assert incoming_counts[busiest] >= 15
    assert all(labels[m]["is_suspicious"] == 0 for m in merchants)


def test_background_noise_between_normal_accounts(dataset):
    labels = labels_by_account(dataset)
    normal_to_normal = [
        t for t in dataset["transactions"]
        if labels[t["sender_account_id"]]["is_suspicious"] == 0
        and labels[t["receiver_account_id"]]["is_suspicious"] == 0
    ]
    assert len(normal_to_normal) > 100
    amounts = [t["amount"] for t in normal_to_normal]
    assert max(amounts) > 10 * min(amounts)  # realistic spread of amounts


def test_normal_accounts_sometimes_pay_suspicious_accounts(dataset):
    labels = labels_by_account(dataset)
    accidental = [
        t for t in dataset["transactions"]
        if labels[t["sender_account_id"]]["is_suspicious"] == 0
        and labels[t["receiver_account_id"]]["is_suspicious"] == 1
    ]
    assert accidental, "normal-to-suspicious payments add realistic noise"


# ----------------------------------------------------------------------
# Suspicious pattern structure (each planted pattern checked on its own)
# ----------------------------------------------------------------------
def test_funnel_collector_receives_from_many_and_forwards_onward():
    data = generate_dataset(seed=11, target_accounts=SINGLE_SCENARIO_TARGET,
                            scenario_mix={"suspicious_funnel": 1.0})
    collectors = pattern_accounts(data, "funnel_collector")
    assert collectors
    for collector in collectors:
        incoming, outgoing = transactions_of(data, collector)
        senders = {t["sender_account_id"] for t in incoming}
        assert len(senders) >= 3
        assert outgoing
        total_in = sum(t["amount"] for t in incoming)
        total_out = sum(t["amount"] for t in outgoing)
        assert total_out <= total_in + 0.01


def test_pass_through_mules_forward_quickly_and_keep_a_small_share():
    data = generate_dataset(seed=12, target_accounts=SINGLE_SCENARIO_TARGET,
                            scenario_mix={"rapid_passthrough": 1.0})
    mules = pattern_accounts(data, "passthrough_mule")
    assert mules
    for mule in mules:
        incoming, outgoing = transactions_of(data, mule)
        assert incoming and outgoing
        assert sum(t["amount"] for t in outgoing) <= sum(t["amount"] for t in incoming) + 0.01
        paired = False
        for inc in incoming:
            t_in = datetime.fromisoformat(inc["timestamp"])
            for out in outgoing:
                gap = (datetime.fromisoformat(out["timestamp"]) - t_in).total_seconds()
                if 0 <= gap <= 40 * 60:
                    paired = True
        assert paired, f"{mule} does not forward money within about 40 minutes"


def test_circular_network_forms_a_closed_ring():
    data = generate_dataset(seed=13, target_accounts=SINGLE_SCENARIO_TARGET,
                            scenario_mix={"circular_network": 1.0})
    members = set(pattern_accounts(data, "circular_member"))
    assert len(members) >= 3
    outgoing_to = defaultdict(set)
    incoming_from = defaultdict(set)
    for t in data["transactions"]:
        if t["sender_account_id"] in members and t["receiver_account_id"] in members:
            outgoing_to[t["sender_account_id"]].add(t["receiver_account_id"])
            incoming_from[t["receiver_account_id"]].add(t["sender_account_id"])
    for member in members:
        assert outgoing_to[member], f"{member} sends nothing inside the ring"
        assert incoming_from[member], f"{member} receives nothing inside the ring"


def test_circular_ring_spans_several_banks():
    data = generate_dataset(seed=13, target_accounts=SINGLE_SCENARIO_TARGET,
                            scenario_mix={"circular_network": 1.0})
    members = set(pattern_accounts(data, "circular_member"))
    bank_of = {a["account_id"]: a["bank_id"] for a in data["accounts"]}
    assert len({bank_of[m] for m in members}) >= 2


def test_mixed_scenario_links_funnel_to_passthrough_network():
    data = generate_dataset(seed=14, target_accounts=SINGLE_SCENARIO_TARGET,
                            scenario_mix={"mixed": 1.0})
    cashouts = set(pattern_accounts(data, "funnel_cashout"))
    mules = pattern_accounts(data, "multi_network_mule")
    assert cashouts and mules
    linked = [t for t in data["transactions"]
              if t["sender_account_id"] in cashouts and t["receiver_account_id"] in mules]
    assert linked, "cash-out account should forward into the pass-through chain"
    labels = labels_by_account(data)
    scenarios = {labels[a]["scenario"] for a in labels}
    assert scenarios == {"mixed"}


def test_normal_banking_scenario_only_produces_normal_accounts():
    data = generate_dataset(seed=15, target_accounts=SINGLE_SCENARIO_TARGET,
                            scenario_mix={"normal_banking": 1.0})
    assert all(row["is_suspicious"] == 0 for row in data["evaluation_labels"])


# ----------------------------------------------------------------------
# Input checks
# ----------------------------------------------------------------------
def test_normalize_mix_scales_to_one():
    mix = normalize_mix({"normal_banking": 2, "mixed": 2})
    assert pytest.approx(sum(mix.values())) == 1.0
    assert pytest.approx(mix["mixed"]) == 0.5


@pytest.mark.parametrize("bad_mix", [
    {},
    {"not_a_scenario": 1},
    {"normal_banking": -1},
    {"normal_banking": 0},
    {"normal_banking": "lots"},
    {"normal_banking": None},
])
def test_normalize_mix_rejects_bad_input(bad_mix):
    with pytest.raises(ValueError):
        normalize_mix(bad_mix)


@pytest.mark.parametrize("target", [5, 10**6, "300", 12.5, True])
def test_builder_rejects_bad_size(target):
    with pytest.raises(ValueError):
        DatasetBuilder(target_accounts=target)


def test_builder_rejects_single_bank():
    with pytest.raises(ValueError):
        DatasetBuilder(target_accounts=20, banks=[config.BANKS[0]])


# ----------------------------------------------------------------------
# Validation catches real problems
# ----------------------------------------------------------------------
def test_validation_detects_duplicates_and_bad_values(dataset):
    broken = copy.deepcopy(dataset)
    broken["transactions"][1]["transaction_id"] = broken["transactions"][0]["transaction_id"]
    broken["transactions"][2]["amount"] = -5
    broken["transactions"][3]["sender_account_id"] = "ACC99999"
    problems = " | ".join(validate_dataset(broken))
    assert "duplicate transaction_id" in problems
    assert "amount must be a positive number" in problems
    assert "unknown sender account ACC99999" in problems


def test_validation_detects_missing_label(dataset):
    broken = copy.deepcopy(dataset)
    broken["evaluation_labels"] = broken["evaluation_labels"][1:]
    assert any("has no evaluation label" in p for p in validate_dataset(broken))


def test_validation_detects_timestamp_outside_period(dataset):
    broken = copy.deepcopy(dataset)
    broken["transactions"][0]["timestamp"] = "2001-01-01T00:00:00"
    assert any("outside the dataset period" in p for p in validate_dataset(broken))


# ----------------------------------------------------------------------
# Storage, export and reproducibility on disk
# ----------------------------------------------------------------------
def test_save_and_read_back_counts(db_path):
    data = generate_dataset(seed=21, target_accounts=120)
    save_dataset(data, db_path)
    summary = dataset_summary(db_path)
    assert summary["generated"] is True
    assert summary["counts"]["accounts"] == len(data["accounts"])
    assert summary["counts"]["transactions"] == len(data["transactions"])
    assert summary["settings"]["seed"] == 21


def test_saving_again_replaces_the_old_dataset(db_path):
    save_dataset(generate_dataset(seed=21, target_accounts=200), db_path)
    smaller = generate_dataset(seed=22, target_accounts=60)
    save_dataset(smaller, db_path)
    summary = dataset_summary(db_path)
    assert summary["counts"]["accounts"] == len(smaller["accounts"])
    assert summary["counts"]["transactions"] == len(smaller["transactions"])


def test_summary_before_generation_is_empty(db_path):
    summary = dataset_summary(db_path)
    assert summary["generated"] is False


def test_csv_export_has_header_and_every_row(db_path):
    data = generate_dataset(seed=23, target_accounts=120)
    save_dataset(data, db_path)
    text = export_csv("transactions", db_path)
    rows = list(csv.reader(io.StringIO(text)))
    assert tuple(rows[0]) == TABLE_COLUMNS["transactions"]
    assert len(rows) - 1 == len(data["transactions"])


def test_csv_export_is_identical_across_two_databases(tmp_path):
    """Same seed and settings, two separate databases: byte-identical CSV."""
    texts = []
    for name in ("first.db", "second.db"):
        path = str(tmp_path / name)
        save_dataset(generate_dataset(seed=31, target_accounts=150), path)
        texts.append(export_csv("transactions", path))
    digests = {hashlib.sha256(t.encode("utf-8")).hexdigest() for t in texts}
    assert len(digests) == 1


def test_fetch_rows_filters_by_account(db_path):
    data = generate_dataset(seed=24, target_accounts=120)
    save_dataset(data, db_path)
    account = data["transactions"][0]["sender_account_id"]
    expected = sum(1 for t in data["transactions"]
                   if account in (t["sender_account_id"], t["receiver_account_id"]))
    result = fetch_rows("transactions", limit=500, account_id=account, db_path=db_path)
    assert result["total"] == expected
    assert all(account in (r["sender_account_id"], r["receiver_account_id"]) for r in result["rows"])


def test_fetch_rows_pages_without_overlap(db_path):
    save_dataset(generate_dataset(seed=25, target_accounts=120), db_path)
    first = fetch_rows("accounts", limit=10, offset=0, db_path=db_path)["rows"]
    second = fetch_rows("accounts", limit=10, offset=10, db_path=db_path)["rows"]
    assert len(first) == 10 and len(second) == 10
    assert not {r["account_id"] for r in first} & {r["account_id"] for r in second}


def test_fetch_rows_rejects_unknown_table(db_path):
    with pytest.raises(ValueError):
        fetch_rows("evaluation_labels", db_path=db_path)


# ----------------------------------------------------------------------
# API and page
# ----------------------------------------------------------------------
def test_dataset_page_shows_simulation_label(client):
    response = client.get("/dataset")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "data-source" in html  # sidebar label says whether the data is synthetic or imported
    assert "Dataset" in html
    assert "SIMULATION AND RISK-ANALYSIS PROTOTYPE" not in html  # banner removed


def test_api_summary_before_generation(client):
    body = client.get("/api/dataset/summary").get_json()
    assert body["generated"] is False


def test_api_generate_creates_dataset(client):
    response = client.post("/api/dataset/generate", json={"size": "small"})
    assert response.status_code == 200
    body = response.get_json()
    assert body["ok"] is True
    assert body["summary"]["generated"] is True
    assert body["summary"]["counts"]["accounts"] >= config.DATASET_SIZES["small"]
    assert body["summary"]["counts"]["transactions"] > 0


def test_api_generate_rejects_unknown_size(client):
    response = client.post("/api/dataset/generate", json={"size": "huge"})
    assert response.status_code == 400


def test_api_generate_rejects_bad_scenario_mix(client):
    response = client.post("/api/dataset/generate", json={"scenario_mix": {"nope": 1}})
    assert response.status_code == 400
    assert "unknown scenario" in response.get_json()["error"]


def test_api_generate_rejects_non_object_body(client):
    response = client.post("/api/dataset/generate", json=["small"])
    assert response.status_code == 400


def test_api_accounts_paging_and_bank_filter(client):
    client.post("/api/dataset/generate", json={"size": "small"})
    page = client.get("/api/dataset/accounts?limit=5&offset=0").get_json()
    assert len(page["rows"]) == 5
    assert page["total"] >= config.DATASET_SIZES["small"]
    bank = page["rows"][0]["bank_id"]
    filtered = client.get(f"/api/dataset/accounts?limit=200&bank_id={bank}").get_json()
    assert filtered["rows"] and all(r["bank_id"] == bank for r in filtered["rows"])


def test_api_transactions_limit_is_enforced(client):
    client.post("/api/dataset/generate", json={"size": "small"})
    body = client.get("/api/dataset/transactions?limit=10000").get_json()
    assert len(body["rows"]) <= 200


def test_api_rejects_non_numeric_paging(client):
    response = client.get("/api/dataset/accounts?limit=abc")
    assert response.status_code == 400


def test_api_export_returns_csv(client):
    client.post("/api/dataset/generate", json={"size": "small"})
    response = client.get("/api/dataset/export/transactions")
    assert response.status_code == 200
    assert response.mimetype == "text/csv"
    assert response.get_data(as_text=True).startswith("transaction_id,")


def test_api_export_requires_generated_dataset(client):
    response = client.get("/api/dataset/export/transactions")
    assert response.status_code == 409


def test_api_export_rejects_unknown_table(client):
    response = client.get("/api/dataset/export/users")
    assert response.status_code == 404
