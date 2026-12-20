"""
MULESHIELD AI build validation.

Runs the pre-release checks that do not need a browser: imports, route registration,
database initialisation, first-run data, CSV import and duplicate refusal, page rendering,
the case workflow, PDF/JSON export, and CSRF and security headers.
Writes the results to docs/validation_results.json.

Run with:  python validate_build.py
The full test suite (including the browser tests) is run separately with pytest.
"""
import json
import pathlib
import platform
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import config  # noqa: E402

REQUIRED_ROUTES = [
    "/", "/dataset", "/graph", "/detection", "/risk", "/evaluation",
    "/investigation", "/timeline", "/cases", "/cases/<case_id>",
    "/api/health", "/api/dashboard/summary", "/api/dataset/generate",
    "/api/graph/data", "/api/risk/accounts", "/api/detection/run",
    "/api/evaluation/report", "/api/investigation/networks", "/api/timeline",
    "/api/cases", "/api/cases/<case_id>", "/api/cases/<case_id>/status",
    "/api/cases/<case_id>/notes", "/api/cases/<case_id>/evidence",
    "/api/cases/<case_id>/report.json", "/api/cases/<case_id>/report.pdf",
]
PAGES = ["/", "/dataset", "/graph", "/detection", "/risk", "/evaluation",
         "/investigation", "/timeline", "/cases"]


def main():
    results = {
        "app_version": config.APP_VERSION,
        "schema_version": config.SCHEMA_VERSION,
        "python": platform.python_version(),
        "platform": platform.system(),
        "checks": {},
    }
    checks = results["checks"]

    from app import create_app
    from database.db import get_connection, init_db, read_meta

    app = create_app(str(pathlib.Path(tempfile.mkdtemp()) / "validate.db"), csrf_enabled=False)
    rules = {r.rule for r in app.url_map.iter_rules()}
    missing = [r for r in REQUIRED_ROUTES if r not in rules]
    checks["imports"] = {"ok": True}
    checks["route_registration"] = {"ok": not missing, "missing": missing, "total_rules": len(rules)}

    db = str(pathlib.Path(tempfile.mkdtemp()) / "init.db")
    init_db(db)
    conn = get_connection(db)
    tables = sorted(r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"))
    conn.close()
    version = read_meta("schema_version", db)
    checks["db_init"] = {"ok": version == config.SCHEMA_VERSION and {"cases", "case_links", "case_events", "accounts"} <= set(tables),
                         "schema_version": version, "tables": tables}

    db = str(pathlib.Path(tempfile.mkdtemp()) / "build.db")
    client = create_app(db, csrf_enabled=False).test_client()  # functional steps; CSRF is checked separately below
    gen = client.post("/api/dataset/generate", json={"accounts": 300})
    checks["dataset_generate"] = {"ok": gen.status_code == 200, "status": gen.status_code}
    if not checks["dataset_generate"]["ok"]:
        results["overall_ok"] = False
        out = ROOT / "docs" / "validation_results.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print("FAIL  dataset_generate: could not generate sample data")
        return 1

    pages = {}
    for url in PAGES:
        resp = client.get(url)
        pages[url] = resp.status_code
    checks["page_render"] = {"ok": all(code == 200 for code in pages.values()), "status_by_page": pages}

    account = client.get("/api/risk/accounts").get_json()["accounts"][0]["account_id"]
    created = client.post("/api/cases", json={"title": "Validation case", "source_type": "account",
                                              "source_id": account})
    cid = created.get_json()["case"]["case_id"] if created.status_code == 201 else None
    steps = {"create": created.status_code == 201}
    if cid:
        steps["status"] = client.post(f"/api/cases/{cid}/status", json={"status": "under_investigation"}).status_code == 200
        steps["note"] = client.post(f"/api/cases/{cid}/notes", json={"note": "Validation note."}).status_code == 201
        steps["evidence"] = client.post(f"/api/cases/{cid}/evidence",
                                        json={"link_type": "account", "ref_id": account}).status_code in (200, 201)
        pdf = client.get(f"/api/cases/{cid}/report.pdf")
        steps["pdf_export"] = pdf.status_code == 200 and pdf.data.startswith(b"%PDF")
        js = client.get(f"/api/cases/{cid}/report.json")
        steps["json_export"] = js.status_code == 200 and isinstance(json.loads(js.data), dict)
    checks["case_workflow"] = {"ok": all(steps.values()) and bool(cid), "steps": steps}

    # First run: an empty database gets sample data and one stored detection run.
    from generator.seed import ensure_first_run_data
    from engine import runs
    first_db = str(pathlib.Path(tempfile.mkdtemp()) / "first_run.db")
    previous_auto = config.AUTO_SEED
    config.AUTO_SEED = True
    try:
        first_status = ensure_first_run_data(first_db)
    finally:
        config.AUTO_SEED = previous_auto
    stored = runs.latest_run(first_db)
    checks["first_run"] = {"ok": first_status == "seeded" and stored is not None and stored["flagged_accounts"] > 0,
                           "status": first_status, "stored_run_id": stored["run_id"] if stored else None}

    # CSV import of the bundled sample file, then the duplicate refusal.
    from generator.csv_import import ImportRefused, import_csv
    sample = (ROOT / "static" / "sample" / "transactions_sample.csv").read_bytes()
    import_db = str(pathlib.Path(tempfile.mkdtemp()) / "import.db")
    init_db(import_db)
    imported = import_csv(sample, "transactions_sample.csv", import_db)
    try:
        import_csv(sample, "transactions_sample.csv", import_db)
        duplicate_refused = False
    except ImportRefused as exc:
        duplicate_refused = exc.status == 409
    checks["csv_import"] = {"ok": imported["transactions"] > 0 and duplicate_refused,
                            "transactions": imported["transactions"], "duplicate_refused": duplicate_refused}

    # Security: changing requests need the token; responses carry the security headers.
    secure_client = create_app(str(pathlib.Path(tempfile.mkdtemp()) / "secure.db"), csrf_enabled=True).test_client()
    without_token = secure_client.post("/api/cases", json={"title": "x", "source_type": "account",
                                                          "source_id": "ACC00001"}).status_code
    headers = secure_client.get("/").headers
    security_ok = without_token == 403 and "Content-Security-Policy" in headers and headers.get("X-Frame-Options") == "DENY"
    checks["security"] = {"ok": security_ok, "unauthenticated_change_status": without_token}

    results["overall_ok"] = all(c["ok"] for c in checks.values())
    out = ROOT / "docs" / "validation_results.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    for name, c in checks.items():
        print(f"{'PASS' if c['ok'] else 'FAIL'}  {name}")
    print(f"overall: {'PASS' if results['overall_ok'] else 'FAIL'}  -> {out}")
    return 0 if results["overall_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
