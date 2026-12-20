"""
Browser tests for the upgrade, with CSRF protection ON, so the page scripts must
send the token correctly for these actions to succeed.

Skipped automatically when Playwright or Chromium is not installed.
"""
import pathlib
import re
import threading

import pytest

from app import create_app

try:
    from playwright import sync_api
except ImportError:  # pragma: no cover
    sync_api = None

SAMPLE_CSV = str(pathlib.Path(__file__).resolve().parent.parent / "static" / "sample" / "transactions_sample.csv")


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    from werkzeug.serving import make_server
    from generator.seed import seed_standard_dataset
    db = str(tmp_path_factory.mktemp("upgrade_ui") / "ui.db")
    seed_standard_dataset(db, seed=42, target_accounts=300)  # each test can run on its own
    app = create_app(db, csrf_enabled=True)
    httpd = make_server("127.0.0.1", 0, app)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


@pytest.fixture(scope="module")
def browser():
    if sync_api is None:
        pytest.skip("Playwright is not installed")
    with sync_api.sync_playwright() as p:
        try:
            instance = p.chromium.launch()
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"Chromium is not available: {exc}")
        yield instance
        instance.close()


def _page(browser):
    # The real policy is enforced here. Only the console and page errors are collected.
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    page = context.new_page()
    problems = []
    page.on("pageerror", lambda e: problems.append(f"page error: {e}"))
    page.on("console", lambda m: problems.append(f"console: {m.text}") if m.type == "error" else None)
    return context, page, problems


def test_csv_import_works_through_the_page_with_csrf_on(browser, server):
    context, page, problems = _page(browser)
    try:
        page.goto(server + "/dataset", wait_until="networkidle")
        page.set_input_files("#import-tx", SAMPLE_CSV)
        page.click("#import-btn")
        page.locator("#import-result", has_text="Imported").wait_for(timeout=20000)
        assert "Imported" in page.text_content("#import-result")
        assert "CSV file" in page.text_content("#import-history")
        assert problems == [], problems
    finally:
        context.close()


def test_save_detection_run_button_works(browser, server):
    context, page, problems = _page(browser)
    try:
        page.goto(server + "/detection", wait_until="networkidle")
        page.click("#save-run-btn")
        page.locator("#save-run-msg", has_text="Saved detection run").wait_for(timeout=30000)
        assert problems == [], problems
    finally:
        context.close()


def test_save_evaluation_run_button_works(browser, server):
    context, page, problems = _page(browser)
    try:
        page.goto(server + "/evaluation", wait_until="networkidle")
        page.click("#save-eval-btn")
        page.locator("#save-eval-msg", has_text="Saved evaluation run").wait_for(timeout=30000)
        assert problems == [], problems
    finally:
        context.close()


def test_analyst_review_saves_from_investigation(browser, server):
    context, page, problems = _page(browser)
    try:
        import json
        import urllib.request
        with urllib.request.urlopen(server + "/api/risk/accounts?statuses=completed&min_score=0&limit=1") as r:
            account = json.loads(r.read())["accounts"][0]["account_id"]
        page.goto(server + "/investigation", wait_until="networkidle")
        page.fill("#account-input", account)
        page.click("#account-form button[type=submit], #account-form .btn")
        page.wait_for_selector(".review-box", timeout=20000)
        page.select_option(".review-box select", "escalated")
        page.fill(".review-box input[type=text]", "Escalated for a second look")
        page.click(".review-box button")
        page.locator(".review-box", has_text="Saved at").wait_for(timeout=20000)
        assert "Saved at" in page.text_content(".review-box")
        assert problems == [], problems
    finally:
        context.close()


def test_dashboard_card_navigates_to_its_detail_page(browser, server):
    context, page, problems = _page(browser)
    try:
        page.goto(server + "/", wait_until="networkidle")
        page.locator("#c-accounts", has_text=re.compile(r"\d")).wait_for(timeout=20000)
        page.click("a.stat[href='/cases']")
        page.wait_for_url("**/cases")
        assert page.url.endswith("/cases")
        assert problems == [], problems
    finally:
        context.close()
