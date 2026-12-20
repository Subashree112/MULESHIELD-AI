"""
Synthetic multi-bank transaction generator (Phase 2).

IMPORTANT: every bank, customer, account and transaction here is INVENTED.
Nothing represents a real bank, a real person or a real payment.

How it works
------------
1. Scenarios are chosen at random (using the configured proportions) and each
   one adds a small group of accounts and transactions, called a "cluster".
   Normal clusters, legitimate merchants and suspicious networks are all built
   this way.
2. Background "noise" transactions are added between ordinary accounts. This
   includes salary-then-bill-payment flows that look a little like
   pass-through activity, so that suspicious patterns are not trivially obvious.
3. The generator uses random.Random with a fixed seed, so the same seed and
   settings always give exactly the same data.

The ground-truth labels (evaluation_labels) describe what was planted. The
detection engine must never read them; they exist only to measure accuracy.
"""
import math
import random
from datetime import datetime, timedelta

import config

SCENARIO_NAMES = (
    "normal_banking",
    "legitimate_merchant",
    "suspicious_funnel",
    "rapid_passthrough",
    "circular_network",
    "mixed",
)
ACCOUNT_TYPES = ("individual", "business", "merchant")
STATUSES = ("completed", "pending", "failed", "reversed")
STATUS_WEIGHTS = (93, 2, 3, 2)  # mostly completed, some realistic failures
CHANNELS = ("UPI", "IMPS", "NEFT", "RTGS", "CARD")

FIRST_NAMES = (
    "Asha", "Rahul", "Priya", "Arjun", "Meera", "Vikram", "Anita", "Rohan",
    "Kavya", "Suresh", "Lakshmi", "Dinesh", "Nisha", "Karthik", "Divya",
    "Manoj", "Sneha", "Ravi", "Pooja", "Sanjay",
)
LAST_NAMES = (
    "Sharma", "Iyer", "Reddy", "Nair", "Patel", "Menon", "Gupta", "Rao",
    "Krishnan", "Verma", "Pillai", "Joshi", "Das", "Naidu", "Mehta", "Raman",
)
BUSINESS_SUFFIXES = ("Traders", "Enterprises", "Stores", "Services", "Supplies", "Industries")
MERCHANT_NAMES = (
    "Sunrise Grocers", "City Pharmacy Hub", "Metro Electronics",
    "Green Valley Dairy", "Lotus Fashion House", "Quick Fuel Station",
)


def normalize_mix(mix):
    """Check a scenario mix and scale its weights so they add up to 1.

    Raises ValueError with a clear message if the mix is wrong.
    """
    if not mix:
        raise ValueError("scenario mix is empty")
    unknown = sorted(set(mix) - set(SCENARIO_NAMES))
    if unknown:
        raise ValueError(f"unknown scenario(s): {', '.join(unknown)}")
    cleaned = {}
    for name in SCENARIO_NAMES:
        try:
            value = float(mix.get(name, 0.0))
        except (TypeError, ValueError):
            raise ValueError(f"proportion for {name} must be a number")
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"proportion for {name} must be 0 or more")
        cleaned[name] = value
    total = sum(cleaned.values())
    if total <= 0:
        raise ValueError("at least one scenario proportion must be above 0")
    return {name: value / total for name, value in cleaned.items() if value > 0}


def _money(value):
    return round(float(value), 2)


def _record_inflow(bucket, amount, when):
    """bucket is [running_total, latest_time]. Adds one incoming payment."""
    bucket[0] += amount
    if bucket[1] is None or when > bucket[1]:
        bucket[1] = when


class DatasetBuilder:
    """Builds one synthetic dataset in memory. Nothing is saved here."""

    def __init__(self, seed=None, target_accounts=None, scenario_mix=None, banks=None):
        self.seed = config.RANDOM_SEED if seed is None else seed
        if target_accounts is None:
            target_accounts = config.DATASET_SIZES[config.DEFAULT_DATASET_SIZE]
        if not isinstance(target_accounts, int) or isinstance(target_accounts, bool):
            raise ValueError("target_accounts must be a whole number")
        if not (config.MIN_DATASET_ACCOUNTS <= target_accounts <= config.MAX_DATASET_ACCOUNTS):
            raise ValueError(
                f"target_accounts must be between {config.MIN_DATASET_ACCOUNTS} "
                f"and {config.MAX_DATASET_ACCOUNTS}"
            )
        self.target_accounts = target_accounts
        if scenario_mix is None:
            scenario_mix = config.SCENARIO_PROPORTIONS
        self.mix = normalize_mix(scenario_mix)
        self.banks = [dict(b) for b in (banks if banks is not None else config.BANKS)]
        if len(self.banks) < 2:
            raise ValueError("at least two banks are needed")
        self.start = datetime.fromisoformat(config.DATASET_START_DATE)
        self.end = self.start + timedelta(days=config.DATASET_DAYS)
        self.noise_level = max(0.0, float(config.NOISE_LEVEL))

        self.rng = random.Random(self.seed)
        self.customers = []
        self.accounts = []
        self.transactions = []
        self.labels = []
        self._bank_of = {}
        self._normal_ids = []
        self._normal_individuals = []
        self._normal_business = []
        self._suspicious_ids = []
        self._next = {"customer": 0, "account": 0, "transaction": 0}

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------
    def build(self):
        """Create the whole dataset and return it as a dictionary of lists."""
        builders = {
            "normal_banking": self._scenario_normal_banking,
            "legitimate_merchant": self._scenario_legitimate_merchant,
            "suspicious_funnel": self._scenario_suspicious_funnel,
            "rapid_passthrough": self._scenario_rapid_passthrough,
            "circular_network": self._scenario_circular_network,
            "mixed": self._scenario_mixed,
        }
        names = list(self.mix.keys())
        weights = [self.mix[name] for name in names]
        while len(self.accounts) < self.target_accounts:
            scenario = self.rng.choices(names, weights=weights, k=1)[0]
            builders[scenario]()
        self._add_background_noise()
        return self.to_dict()

    def to_dict(self):
        transactions = sorted(
            self.transactions, key=lambda t: (t["timestamp"], t["transaction_id"])
        )
        return {
            "metadata": {
                "seed": self.seed,
                "target_accounts": self.target_accounts,
                "scenario_mix": {k: round(v, 6) for k, v in self.mix.items()},
                "noise_level": self.noise_level,
                "start": config.DATASET_START_DATE,
                "days": config.DATASET_DAYS,
            },
            "banks": [dict(b) for b in self.banks],
            "customers": list(self.customers),
            "accounts": list(self.accounts),
            "transactions": transactions,
            "evaluation_labels": list(self.labels),
        }

    # ------------------------------------------------------------------
    # Small helpers
    # ------------------------------------------------------------------
    def _pick_bank(self, exclude=None):
        choices = [b["bank_id"] for b in self.banks if b["bank_id"] != exclude]
        if not choices:
            choices = [b["bank_id"] for b in self.banks]
        return self.rng.choice(choices)

    def _banks_for_ring(self, size):
        order = [b["bank_id"] for b in self.banks]
        self.rng.shuffle(order)
        return [order[i % len(order)] for i in range(size)]

    def _random_time(self):
        """A random moment in the dataset period, mostly during the day."""
        day = self.rng.randrange(config.DATASET_DAYS)
        if self.rng.random() < 0.95:
            hour = self.rng.randint(8, 21)
        else:
            hour = self.rng.randint(0, 5)  # a few late-night payments
        return self.start + timedelta(
            days=day,
            hours=hour,
            minutes=self.rng.randint(0, 59),
            seconds=self.rng.randint(0, 59),
        )

    def _noise_amount(self):
        """Ordinary payments: most are small, a few are large (heavy tail)."""
        value = self.rng.lognormvariate(math.log(900), 1.1)
        return _money(min(max(value, 10.0), 250000.0))

    def _person_name(self):
        return f"{self.rng.choice(FIRST_NAMES)} {self.rng.choice(LAST_NAMES)}"

    def _business_name(self):
        return f"{self.rng.choice(LAST_NAMES)} {self.rng.choice(BUSINESS_SUFFIXES)}"

    def _new_customer(self, customer_type, name=None):
        self._next["customer"] += 1
        customer_id = f"CUS{self._next['customer']:05d}"
        if name is None:
            name = self._person_name()
        self.customers.append(
            {"customer_id": customer_id, "customer_name": name, "customer_type": customer_type}
        )
        return customer_id

    def _new_account(self, customer_id, bank_id, account_type, scenario, pattern, suspicious):
        self._next["account"] += 1
        account_id = f"ACC{self._next['account']:05d}"
        opened = self.start - timedelta(days=self.rng.randint(180, 1800))
        self.accounts.append(
            {
                "account_id": account_id,
                "customer_id": customer_id,
                "bank_id": bank_id,
                "account_type": account_type,
                "opened_on": opened.date().isoformat(),
            }
        )
        self._bank_of[account_id] = bank_id
        self.labels.append(
            {
                "account_id": account_id,
                "scenario": scenario,
                "pattern": pattern,
                "is_suspicious": 1 if suspicious else 0,
            }
        )
        if suspicious:
            self._suspicious_ids.append(account_id)
        else:
            self._normal_ids.append(account_id)
            if account_type == "individual":
                self._normal_individuals.append(account_id)
            elif account_type == "business":
                self._normal_business.append(account_id)
        return account_id

    def _add_txn(self, sender, receiver, amount, when, channel=None):
        """Record one payment. Returns None if sender and receiver are the same."""
        if sender == receiver:
            return None
        amount = _money(max(amount, 1.0))
        when = min(when, self.end - timedelta(seconds=1))  # stay inside the period
        status = self.rng.choices(STATUSES, weights=STATUS_WEIGHTS, k=1)[0]
        if channel is None:
            channel = "RTGS" if amount >= 200000 else self.rng.choice(CHANNELS)
        self._next["transaction"] += 1
        txn = {
            "transaction_id": f"TXN{self._next['transaction']:08d}",
            "sender_account_id": sender,
            "receiver_account_id": receiver,
            "sender_bank_id": self._bank_of[sender],
            "receiver_bank_id": self._bank_of[receiver],
            "amount": amount,
            "currency": config.DATASET_CURRENCY,
            "timestamp": when.isoformat(timespec="seconds"),
            "status": status,
            "channel": channel,
        }
        self.transactions.append(txn)
        return txn

    # ------------------------------------------------------------------
    # Normal and legitimate scenarios
    # ------------------------------------------------------------------
    def _scenario_normal_banking(self, scenario="normal_banking"):
        """One to three ordinary people, sometimes a small business."""
        for _ in range(self.rng.randint(1, 3)):
            customer = self._new_customer("individual")
            first_bank = self._pick_bank()
            self._new_account(customer, first_bank, "individual", scenario, "normal_individual", False)
            if self.rng.random() < 0.25:  # a second account at another bank
                self._new_account(
                    customer, self._pick_bank(exclude=first_bank), "individual",
                    scenario, "normal_individual", False,
                )
        if self.rng.random() < 0.2:
            customer = self._new_customer("business", self._business_name())
            self._new_account(
                customer, self._pick_bank(), "business", scenario, "legitimate_business", False
            )

    def _merchant_cluster(self, scenario, min_customers, max_customers):
        """A high-volume but LEGITIMATE merchant with many paying customers."""
        customer = self._new_customer("merchant", self.rng.choice(MERCHANT_NAMES))
        merchant = self._new_account(
            customer, self._pick_bank(), "merchant", scenario, "legitimate_merchant", False
        )
        for _ in range(self.rng.randint(min_customers, max_customers)):
            person = self._new_customer("individual")
            payer = self._new_account(
                person, self._pick_bank(), "individual", scenario, "normal_individual", False
            )
            for _ in range(self.rng.randint(1, 4)):
                amount = _money(self.rng.uniform(80, 6000))
                self._add_txn(payer, merchant, amount, self._random_time(), channel="UPI")
        supplier_customer = self._new_customer("business", self._business_name())
        supplier = self._new_account(
            supplier_customer, self._pick_bank(exclude=self._bank_of[merchant]),
            "business", scenario, "legitimate_business", False,
        )
        for _ in range(self.rng.randint(2, 4)):  # regular large supplier payouts
            amount = _money(self.rng.uniform(40000, 150000))
            self._add_txn(merchant, supplier, amount, self._random_time())
        return merchant

    def _scenario_legitimate_merchant(self):
        self._merchant_cluster("legitimate_merchant", 15, 35)

    # ------------------------------------------------------------------
    # Suspicious scenarios (synthetic patterns the detector must find)
    # ------------------------------------------------------------------
    def _funnel_cluster(self, scenario):
        """Many sources send money to one collector, which forwards it on.

        Victims (normal accounts) pay recruited mule accounts. The mules pass
        the money to a collector, and the collector sends it to cash-out accounts
        at another bank.
        Returns the list of cash-out account IDs.
        """
        collector_bank = self._pick_bank()
        collector = self._new_account(
            self._new_customer("individual"), collector_bank, "individual",
            scenario, "funnel_collector", True,
        )
        feeders = [
            self._new_account(
                self._new_customer("individual"), self._pick_bank(), "individual",
                scenario, "funnel_mule", True,
            )
            for _ in range(self.rng.randint(4, 7))
        ]
        cashouts = [
            self._new_account(
                self._new_customer("individual"), self._pick_bank(exclude=collector_bank),
                "individual", scenario, "funnel_cashout", True,
            )
            for _ in range(self.rng.randint(1, 2))
        ]
        victims = [
            self._new_account(
                self._new_customer("individual"), self._pick_bank(), "individual",
                scenario, "normal_individual", False,
            )
            for _ in range(self.rng.randint(6, 12))
        ]

        inflow = {feeder: [0.0, None] for feeder in feeders}
        for victim in victims:
            feeder = self.rng.choice(feeders)
            when = self._random_time()
            amount = _money(self.rng.uniform(2000, 25000))
            self._add_txn(victim, feeder, amount, when)
            _record_inflow(inflow[feeder], amount, when)

        collected = [0.0, None]
        for feeder in feeders:
            total, last = inflow[feeder]
            if total <= 0:
                continue
            when = last + timedelta(hours=self.rng.uniform(1, 48))
            amount = _money(total * self.rng.uniform(0.85, 0.97))
            self._add_txn(feeder, collector, amount, when)
            _record_inflow(collected, amount, when)

        total, last = collected
        for cashout in cashouts:
            if total <= 0:
                break
            when = last + timedelta(hours=self.rng.uniform(6, 72))
            share = _money(total / len(cashouts) * self.rng.uniform(0.9, 0.98))
            self._add_txn(collector, cashout, share, when)
        return cashouts

    def _scenario_suspicious_funnel(self):
        self._funnel_cluster("suspicious_funnel")

    def _passthrough_chain(self, source, scenario, pattern, hops):
        """Money arrives at a source, then hops quickly through mule accounts.

        Each mule keeps only a small share and forwards the rest within minutes.
        Returns the final destination account ID (a normal account).
        """
        previous_bank = self._bank_of[source]
        mules = []
        for _ in range(hops):
            bank = self._pick_bank(exclude=previous_bank)
            mules.append(
                self._new_account(
                    self._new_customer("individual"), bank, "individual",
                    scenario, pattern, True,
                )
            )
            previous_bank = bank
        destination = self._new_account(
            self._new_customer("individual"), self._pick_bank(exclude=previous_bank),
            "individual", scenario, "normal_individual", False,
        )
        path = [source] + mules + [destination]
        for _ in range(self.rng.randint(2, 4)):  # repeated rounds of the same pattern
            current = _money(self.rng.uniform(20000, 200000))
            moment = self._random_time()
            for i in range(len(path) - 1):
                if i > 0:  # each mule keeps a small share
                    current = _money(current * self.rng.uniform(0.94, 0.99))
                self._add_txn(path[i], path[i + 1], current, moment)
                moment += timedelta(minutes=self.rng.uniform(5, 40))
        return destination

    def _scenario_rapid_passthrough(self):
        source = self._new_account(
            self._new_customer("individual"), self._pick_bank(), "individual",
            "rapid_passthrough", "normal_individual", False,
        )
        self._passthrough_chain(
            source, "rapid_passthrough", "passthrough_mule", self.rng.randint(2, 3)
        )

    def _scenario_circular_network(self):
        """Money travels around a closed ring of accounts across several banks."""
        size = self.rng.randint(3, 5)
        members = [
            self._new_account(
                self._new_customer("individual"), bank, "individual",
                "circular_network", "circular_member", True,
            )
            for bank in self._banks_for_ring(size)
        ]
        for _ in range(self.rng.randint(2, 3)):  # repeated laps of the ring
            amount = _money(self.rng.uniform(50000, 400000))
            moment = self._random_time()
            for i in range(size):
                self._add_txn(members[i], members[(i + 1) % size], amount, moment)
                amount = _money(amount * self.rng.uniform(0.97, 0.995))
                moment += timedelta(hours=self.rng.uniform(2, 30))

    def _scenario_mixed(self):
        """Legitimate activity plus a multi-account network that spans banks.

        A funnel's cash-out account forwards money into a pass-through chain.
        Only the suspicious accounts are labelled as such.
        """
        self._scenario_normal_banking(scenario="mixed")
        self._merchant_cluster("mixed", 8, 15)
        cashouts = self._funnel_cluster("mixed")
        self._passthrough_chain(cashouts[0], "mixed", "multi_network_mule", hops=2)

    # ------------------------------------------------------------------
    # Background noise (legitimate activity that makes the data realistic)
    # ------------------------------------------------------------------
    def _add_background_noise(self):
        normal = list(self._normal_ids)
        if len(normal) < 2:
            return
        for account in normal:
            for _ in range(round(self.rng.randint(2, 8) * self.noise_level)):
                peer = self.rng.choice(normal)
                if peer == account:
                    continue
                self._add_txn(account, peer, self._noise_amount(), self._random_time())
            # Occasionally a normal account pays a suspicious account by accident.
            if self._suspicious_ids and self.rng.random() < min(1.0, 0.03 * self.noise_level):
                target = self.rng.choice(self._suspicious_ids)
                self._add_txn(account, target, self._noise_amount(), self._random_time())

        # Legitimate salary-then-bills flows: money arrives and leaves within a
        # day. This looks a little like pass-through activity but is ordinary.
        if self._normal_business:
            for person in list(self._normal_individuals):
                if self.rng.random() >= min(1.0, 0.10 * self.noise_level):
                    continue
                employer = self.rng.choice(self._normal_business)
                salary = _money(self.rng.uniform(25000, 90000))
                moment = self._random_time()
                self._add_txn(employer, person, salary, moment, channel="NEFT")
                left = salary
                for _ in range(self.rng.randint(2, 3)):
                    moment += timedelta(hours=self.rng.uniform(1, 10))
                    payment = _money(left * self.rng.uniform(0.25, 0.45))
                    left = round(left - payment, 2)
                    self._add_txn(person, self.rng.choice(normal), payment, moment)


def generate_dataset(seed=None, target_accounts=None, scenario_mix=None):
    """Convenience function: build a dataset with the project's default settings.

    The seed defaults to config.RANDOM_SEED, so the result is reproducible.
    """
    return DatasetBuilder(seed=seed, target_accounts=target_accounts,
                          scenario_mix=scenario_mix).build()
