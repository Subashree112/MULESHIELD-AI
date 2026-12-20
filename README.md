# MULESHIELD AI

Intelligent cross-bank transaction network investigation.

MULESHIELD AI is a local web application for reviewing money-flow patterns across several banks. It builds a
transaction network, applies transparent detection rules, scores accounts for human review, groups related findings
into networks, and lets an analyst keep investigation cases with evidence, notes and exportable reports.

It runs offline on your own computer. It does not connect to any bank, and it has no login.

> A risk score ranks accounts for review. It is not proof of criminal activity. Do not use the output to accuse,
> freeze or report anyone without a proper process.

---

## Contents

1. [What you can do](#1-what-you-can-do)
2. [Quick start on Windows](#2-quick-start-on-windows)
3. [Quick start on Linux or macOS](#3-quick-start-on-linux-or-macos)
4. [Using the application](#4-using-the-application)
5. [Importing your own CSV file](#5-importing-your-own-csv-file)
6. [How detection works](#6-how-detection-works)
7. [How risk scores work](#7-how-risk-scores-work)
8. [Evaluation](#8-evaluation)
9. [Cases and reports](#9-cases-and-reports)
10. [Database](#10-database)
11. [Settings](#11-settings)
12. [Security](#12-security)
13. [Command-line tools](#13-command-line-tools)
14. [API reference](#14-api-reference)
15. [Project structure](#15-project-structure)
16. [Testing](#16-testing)
17. [Performance](#17-performance)
18. [Limitations](#18-limitations)
19. [Data provenance](#19-data-provenance)
20. [Demo checklist](#20-demo-checklist)

---

## 1. What you can do

| Area | What it does |
|---|---|
| Dashboard | Totals, suspicious accounts and networks, critical alerts, open cases, risk distribution, detection trend, patterns, bank overview and detection quality. Every figure comes from the stored detection run and the database tables. Cards link to the matching page. |
| Dataset | Import a transactions CSV (and optionally an accounts CSV), generate synthetic data, browse accounts and transactions, export tables as CSV, see the import history. |
| Graph | Interactive transaction graph with a minimum-risk filter and account tracing. |
| Detection | Run the rules with the current filters, save the results as a stored run, and open each finding with its evidence. |
| Risk | Ranked accounts with a 0 to 100 score, each component explained, and the caveats for that score. |
| Investigation | Search networks and accounts, filter by bank, risk, status and date, read the rule evidence, open a case, and record an analyst review status with a note. |
| Timeline | Chronological transactions connected to findings, filterable by account and dates. |
| Evaluation | Precision, recall, F1, accuracy and the confusion counts, when ground-truth labels exist. Repeatable evaluation runs are saved. |
| Cases | Create cases from accounts or networks, change status and severity, add notes, attach evidence, follow the activity log, and export JSON or PDF reports. |

## 2. Quick start on Windows

You need Windows 10 or 11 and Python 3.12 from <https://www.python.org/downloads/>. During installation, tick
**Add python.exe to PATH**.

1. Extract the ZIP file to a folder you can write to (for example `Documents\MULESHIELD_AI`).
2. Double-click **`setup.bat`** once. It creates a private Python environment in a `venv` folder, installs the packages
   (this needs internet once), and prepares the database. If the database is empty, it loads the sample synthetic
   dataset and runs detection once. An existing database is never overwritten.
3. Double-click **`start.bat`**. Your browser opens at <http://127.0.0.1:5000>.
4. Keep the start window open while you use the app. Close it to stop the server.

If something fails, the window stays open and shows the reason. Fix that, then run the script again.
To run the automated tests too, open a Command Prompt in the folder and run `setup.bat /test`.

> The Windows scripts were written and reviewed without running them on Windows. See
> [Limitations](#18-limitations).

## 3. Quick start on Linux or macOS

```bash
cd MULESHIELD_AI
python3.12 -m venv venv
. venv/bin/activate
pip install -r requirements.txt
python manage.py init        # create the database and load sample data if it is empty
python app.py                # then open http://127.0.0.1:5000
```

For the browser tests, also run `pip install -r requirements-dev.txt` and `python -m playwright install chromium`.

## 4. Using the application

**First run.** An empty database receives the standard synthetic dataset (about 300 accounts over `DATASET_DAYS` = 90 days,
seeded with `RANDOM_SEED` = 42 in `config.py`) and one saved detection run. The dashboard is populated immediately. Nothing needs to be configured.

**Typical review.**
1. Open **Dashboard**. Note the suspicious accounts, networks and open cases. Click any card to open its page.
2. Open **Investigation**. Pick a network on the left. Read the findings and the transactions behind them.
3. Open an account. Read the score explanation, then click **Open a case from this account** to start a case.
4. Set the **Analyst review** status (new, under review, cleared or escalated) and add a note.
5. Open **Cases** to track the case, add notes, attach more evidence, and download the PDF or JSON report.

**Saving results.** Detection runs and evaluation runs are kept in the database. The dashboard shows the most recent
detection run and says which run it is. **Detection → Save as new run** and **Evaluation → Save evaluation run** add
a new entry, so you can compare runs over time.

## 5. Importing your own CSV file

Go to **Dataset → Import transactions**.

**Transactions file (required).** Header row with these columns, in any order:

| Column | Example | Rules |
|---|---|---|
| `transaction_id` | `TX000123` | Unique within the file, up to 40 characters |
| `sender_account_id` | `ACC00001` | Up to 40 characters |
| `receiver_account_id` | `ACC00002` | Up to 40 characters, must differ from the sender |
| `sender_bank_id` | `BNK01` | Any text |
| `receiver_bank_id` | `BNK02` | Any text |
| `amount` | `15000.50` | Positive number, up to 1,000,000,000,000 |
| `currency` | `INR` | Three letters |
| `timestamp` | `2026-01-05T10:15:00` | ISO format (a space instead of `T` also works) |
| `status` | `completed` | One of `completed`, `pending`, `failed`, `reversed` |
| `channel` | `UPI` | Up to 30 characters |

**Accounts file (optional).** Columns `account_id`, `bank_id`, `account_type`. The type must be `individual`,
`business` or `merchant`. Accounts that are not listed are treated as `individual`, and the import result says so.

**What happens on import**

- A missing or misspelt required column refuses the whole file, and the message names the missing columns.
- A bad row is rejected on its own, with its line number and reason. The good rows are still imported.
- A file with no valid rows is refused, and the reasons are listed.
- A file identical to the active dataset is refused as a duplicate. Nothing changes.
- A file must be UTF-8 CSV and no larger than the upload limit (10 MB by default).
- The import replaces the active transaction data, then runs detection and stores the results. **Cases are kept.**
  Each import stays in the import history, but its transaction rows are replaced, so only the active dataset is
  queryable.

A sample file is linked from the Dataset page.

## 6. How detection works

Only `completed` transactions are analysed by default. Every threshold is in `config.py`, and each stored run keeps a
copy of the values it used.

- **Funnel.** An account receives from at least 4 different senders, forwards 80% to 120% of the money, and sends to at
  most 2 destinations. Forwarding within 96 hours raises confidence.
- **Rapid pass-through.** Payments of at least INR 1,000 are forwarded within 60 minutes, with 85% to 105% of the amount,
  at least twice.
- **Circular flow.** Loops of 3 to 5 accounts. Every hop is at least INR 20,000, follows within 72 hours of the previous
  hop, the whole loop finishes within 14 days, the amount shrinks by at most 20%, and at least two banks are involved.
- **Merchant protection.** Merchant and business accounts with at least 15 counterparties and 20 active days are held
  back, unless a closed loop or repeated rapid pass-through supports them. A busy but ordinary merchant is not reported
  as a funnel.
- **Networks.** Findings that share accounts are grouped. A network needs at least 3 accounts.
- **Confidence** is how strongly a rule's conditions were met (0 to 0.95). It is not a probability.

The detection code never reads the ground-truth labels. A test checks that `engine/` does not import `evaluation/`.

## 7. How risk scores work

Each flagged account gets a score from 0 to 100, made of seven components. The weights are in `config.RISK` and add up to 100:

| Component | Max points | Meaning |
|---|---|---|
| Funnel evidence | 20 | Best funnel confidence, counting new transactions only |
| Pass-through evidence | 20 | Best rapid pass-through confidence |
| Circular flow evidence | 25 | Best closed-loop confidence |
| Network | 10 | Other flagged accounts in the same network (full at 5) |
| Money flow | 10 | Share of the account's money tied to findings (full at 50%) |
| Volume | 5 | Flagged money on a log scale (full at INR 10 lakh) |
| Repetition | 10 | Further findings that add new transactions (full at 3) |

Levels: low (0), medium (25 and up), high (50 and up), critical (75 and up). Critical needs at least two separate
findings, so one finding never makes an account critical. Busy merchant and business accounts are capped at 49 unless
an override pattern is present.

Every stored account keeps all seven components with their points, the caveats, and the networks and patterns it is in.

## 8. Evaluation

Evaluation compares the detector's output with the planted labels written by the synthetic generator. Those labels
are used only for measurement.

- **Generated datasets** have labels, so precision, recall, F1, accuracy, false-positive rate and the confusion counts
  are calculated and shown.
- **Imported CSV files** have no labels. The app says so, shows no precision or recall, and does not invent them.
  Detection results and risk scores are still shown.
- **Threshold sweeps and named experiments** run on copies of the settings. The live settings are never changed.

## 9. Cases and reports

A case records a snapshot of the risk and findings at the moment it was opened, so later changes to the data do not
rewrite its history. Evidence can be an account, finding, transaction or network that exists in the current data.
Unknown evidence is refused. Duplicate evidence is not added twice.

Status changes follow fixed rules:

| From | To |
|---|---|
| open | under investigation, escalated, closed |
| under investigation | open, escalated, closed |
| escalated | open, under investigation, closed |
| closed | open (reopen) |

An illegal change returns an error and the reason. Every change, note and evidence addition is written to the activity log.

Reports are exported as **JSON** and **PDF**. Both include the synthetic-data notice and the statement that a score is an indicator for review, not proof.

## 10. Database

SQLite, in one file. The default path is `data/muleshield.db`. Set `MULESHIELD_DB_PATH` to use another location.

| Table | Purpose |
|---|---|
| `banks`, `customers`, `accounts`, `transactions` | The active dataset |
| `evaluation_labels` | Ground-truth labels for generated data only (used by evaluation) |
| `app_meta` | Schema version and dataset settings |
| `dataset_imports` | Import history: source, file name, file hash, counts, rejected rows, active flag |
| `detection_runs` | One row per saved run: time, the configuration used, totals |
| `detection_alerts` | Findings per account, with pattern, confidence, severity, transaction IDs, reason codes and network |
| `detection_accounts` | Scored accounts per run: score, level, networks, patterns, explanation and caveats |
| `detection_risk_factors` | The seven score components for each account in each run |
| `detection_networks` | Networks per run: accounts, patterns, volume, confidence and summary |
| `analyst_reviews` | Review status and note per account. Kept across detection runs. |
| `evaluation_runs` | Saved evaluation results, or a record that labels were not available |
| `cases`, `case_links`, `case_events` | Investigation cases, evidence and activity |

Schema changes use `CREATE TABLE IF NOT EXISTS`. Opening an older database adds the new tables and keeps every
existing row. The upgrade from schema 1 to schema 2 is covered by a test. The schema 2 to 3 step only adds tables, and it is
checked by the database initialisation tests.

Nothing deletes data automatically. The only destructive command is `manage.py reset --yes`, which copies the
database to a timestamped backup first.

## 11. Settings

Copy `.env.example` to `.env` to change a setting. Every line in it is optional, and real environment variables
take priority.

| Setting | Default | Meaning |
|---|---|---|
| `MULESHIELD_DB_PATH` | `data/muleshield.db` | Database file location |
| `MULESHIELD_SECRET_KEY` | created automatically | Signs the browser session. If unset, a random key is saved beside the database once. |
| `MULESHIELD_CSRF` | `1` | Requires a token on every change. Keep it on. |
| `MULESHIELD_MAX_UPLOAD_MB` | `10` | Largest CSV upload, 1 to 100 MB |
| `MULESHIELD_AUTO_SEED` | `1` | Load sample data into an empty database |

Detection thresholds, risk weights and dataset sizes are in `config.py`.

## 12. Security

- **Local only.** The server listens on `127.0.0.1`. Debug mode is off.
- **Changes need a token.** Every request that changes data must carry a CSRF token from the session. The browser
  script adds it automatically. A missing or wrong token gets a 403 response.
- **Session cookie** is HTTP-only with a `Lax` same-site setting.
- **Headers on every page:** a Content-Security-Policy that allows scripts and styles from this application only,
  `X-Frame-Options: DENY`, `nosniff`, and `same-origin` referrers. API responses are `no-store`.
- **Uploads** have a size limit (`MULESHIELD_MAX_UPLOAD_MB`). The file name is cleaned with `secure_filename`.
- **Input** is validated on the server, and database queries use bound parameters.
- **Output** is written as text in the browser (`textContent`), so file contents are never run as code.
- **Errors** return short messages. Tracebacks go to the server log only.

**What is not covered.** There is no login, no roles, no audit log that resists tampering, no encryption at rest and
no formal penetration test. This is a single-user local tool. It is not certified for banking security and must
not be exposed to a network or used with real customer data without a proper security review.

## 13. Command-line tools

Run from the project folder with the environment active:

```bash
python manage.py init                       # create the database; load sample data if it is empty
python manage.py status                     # what is stored
python manage.py seed --accounts 300 --replace   # replace the dataset with generated data
python manage.py import transactions.csv --accounts accounts.csv
python manage.py detect                     # run detection again and store the results
python manage.py reset --yes                # back up the database, then start with an empty one
```

`seed` needs `--replace`, and `reset` needs `--yes`, so nothing is replaced by accident. `init` never overwrites data.

## 14. API reference

All responses are JSON. Errors have the form `{"error": "..."}`: 400 for bad input, 403 for a missing CSRF token,
404 for not found, 409 for a conflict (such as a duplicate import or an illegal status change), 413 for an upload that
is too large, and 500 for an unexpected server error (details only in the server log).

Changing requests (POST, PATCH) must send the token in the `X-CSRF-Token` header.

**Dataset**

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/dataset/summary` | Counts, date range, settings and source |
| POST | `/api/dataset/generate` | Body `{"size": "small"\|"standard"\|"large"}` or `{"accounts": 10..5000}`, optional `scenario_mix`. Replaces the dataset and saves a detection run. |
| POST | `/api/dataset/import` | Multipart form: `transactions` (required CSV), `accounts` (optional CSV). Returns 201 with the import result. |
| GET | `/api/dataset/imports` | Import history |
| GET | `/api/dataset/accounts`, `/api/dataset/transactions` | Paged browsing |
| GET | `/api/dataset/export/<table>` | CSV download of a table |

**Detection and risk**

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/detection/run`, `/api/detection/findings`, `/api/detection/networks`, `/api/detection/account/<id>`, `/api/detection/config` | Live results with filters |
| GET, POST | `/api/detection/runs` | List saved runs, or save a new run (201) |
| GET | `/api/risk/summary`, `/api/risk/accounts`, `/api/risk/accounts/<id>`, `/api/risk/config` | Live risk results |
| GET, POST | `/api/risk/accounts/<id>/review` | Analyst review status and note. Status: `new`, `under_review`, `cleared`, `escalated`. |

**Dashboard, graph, timeline**

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/dashboard/summary` | Everything the dashboard shows, from the stored run |
| GET | `/api/graph/data`, `/api/graph/stats`, `/api/graph/trace`, `/api/graph/paths` | Graph views |
| GET | `/api/timeline` | Transactions connected to findings, filtered by account and date |
| GET | `/api/investigation/networks`, `/api/investigation/networks/<id>`, `/api/investigation/accounts/<id>` | Investigation views |

**Evaluation**

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/evaluation/status` | Whether ground-truth labels exist for the active dataset |
| GET | `/api/evaluation/report`, `/report.json`, `/report.csv` | Full evaluation (400 when no labels exist) |
| GET | `/api/evaluation/errors`, `/errors.csv`, `/thresholds`, `/thresholds.csv`, `/config` | Evaluation detail |
| GET, POST | `/api/evaluation/runs` | List saved runs, or save a new run (201) |

**Cases**

| Method | Path | Purpose |
|---|---|---|
| GET, POST | `/api/cases` | List (with search and filters), or create from an account or network (201) |
| GET, PATCH | `/api/cases/<id>` | Read, or change title, description or severity |
| GET | `/api/cases/summary` | Counts, open and critical cases, recent activity |
| POST | `/api/cases/<id>/status` | Body `{"status": "..."}` |
| POST | `/api/cases/<id>/notes` | Body `{"note": "..."}` (201) |
| POST | `/api/cases/<id>/evidence` | Body `{"link_type": "...", "ref_id": "..."}` (201) |
| GET | `/api/cases/<id>/report.json`, `/report.pdf` | Exports |

**Health:** `GET /api/health` reports the database and schema status.

## 15. Project structure

```
app.py                 Flask application: routes, security headers, CSRF check, first-run hook
config.py              All settings, with environment overrides and .env support
security.py            Session secret and CSRF token helpers
manage.py              Command-line tools (init, seed, import, detect, reset, status)
analysis/              Graph building, filters and visual data
engine/                Detection rules, networks, merchant protection, risk scoring, stored runs (runs.py)
evaluation/            Ground truth, metrics, experiments, exports, stored evaluation runs (store.py)
generator/             Synthetic generator, storage, CSV import (csv_import.py), first-run seeding (seed.py)
reports/               Dashboard summary (reads the stored run)
cases/                 Case service, validation, JSON and PDF reports
database/              Connection helpers and schema (dataset, case and schema-3 tables)
templates/             Pages (dashboard, dataset, graph, detection, risk, evaluation, investigation, timeline, cases, case)
static/css/            Theme tokens (style.css) and page styles
static/js/             Page scripts. csrf.js (loaded first), ui.js and theme.js are shared helpers.
static/sample/         Sample transactions and accounts CSV files for import
tests/                 Automated tests
validate_build.py      Build check: imports, routes, database, first run, import, security, pages, case workflow, exports
docs/                  Validation results and screenshots
setup.bat, start.bat   Windows setup and launch
requirements.txt       Pinned runtime packages
requirements-dev.txt   Adds Playwright for browser tests
.env.example           Optional settings
```

## 16. Testing

```bash
python -m pytest -q                     # full suite (browser tests run when Chromium is available)
python validate_build.py                # build check; writes docs/validation_results.json
python -m pytest -q tests/test_upgrade_data.py tests/test_upgrade_security.py
PYTHONHASHSEED=0 python -m pytest -q    # results should not depend on the hash seed
```

`tests/conftest.py` switches CSRF checking off for the existing tests, which call the JSON API directly. The security
tests switch it back on. The browser tests run with CSRF on, so the page scripts are tested with the real protection.

## 17. Performance

No timing benchmark is included in this build. The application caps generated and imported datasets at 5,000 accounts
(`MAX_DATASET_ACCOUNTS` in `config.py`), and it has been run and tested at the standard size. Measure timings on your own
machine before relying on them at larger sizes.

## 18. Limitations

- **Synthetic data.** The generator plants patterns on purpose. Real behaviour is more varied, so results on the
  synthetic data do not show real-world accuracy.
- **Recall.** On the standard generated dataset (seed 42), precision was 100% and recall 54.3%, measured when the
  build was validated. Thresholds were not tuned to change these numbers.
- **Dashboard filters.** The dashboard shows the stored run without filters. Filters exist on the Investigation,
  Timeline, Risk, Graph and Cases pages.
- **Imports replace the active transaction data.** Earlier imports keep their history entry, but their rows are
  removed when a new dataset is loaded. Only one dataset is active at a time.
- **Imported files have no labels.** Precision and recall are not calculated for them.
- **Single user, no login.** There are no roles, no tamper-evident audit trail, and no encryption at rest.
- **Database layer.** The app uses SQLite through Python's built-in `sqlite3` module, not an ORM. This keeps the
  existing code and tests working. Moving to SQLAlchemy would be a large change with no functional gain at this size.
- **Windows.** `setup.bat` and `start.bat` have not been run on Windows in this project's build environment.
- **Scale.** 5,000 accounts is the cap. Timings at that size were not measured for this build.
- **Browsers.** Tested with Chromium at 1280 px and 390 px widths. Other browsers and real phones were not tested.

## 19. Data provenance

Every account, customer and transaction in the bundled data is generated by `generator/`. The sidebar shows which dataset is active: "Synthetic dataset" for generated data, or
"Imported file: <name>" for a CSV you loaded. Do not load real personal or financial data into this prototype
unless you have the permission and controls that such data requires.

## 20. Demo checklist

1. Run `setup.bat` (Windows) or the Linux steps in section 3. Confirm it finishes without errors.
2. Run `start.bat`, or `python app.py`. The browser opens the dashboard.
3. **Dashboard:** the cards show numbers from the saved run, and the sidebar says "Synthetic dataset".
4. Click the **Suspicious networks** card. You land on Investigation.
5. Pick a network. Click an account, then **Open a case from this account**.
6. Set the review status to **Escalated** and add a note. Confirm the message "Saved at ...".
7. Open **Cases**. Find the new case. Add a note, change its status to **Under investigation**, and try an invalid
   change (for example, closed to escalated) to see the refusal.
8. Download the **PDF** and **JSON** reports. Confirm the limitation text is in both.
9. **Dataset:** download the sample transactions file, then import it. Import it again to see the duplicate refusal.
10. **Detection:** click **Save as new run**. **Evaluation:** click **Save evaluation run**.
11. Close the server, start it again, and confirm the case, the review status and the saved runs are still there.
12. Run `python validate_build.py` and `python -m pytest -q`.
"# MULESHIELD-AI" 
