"""
Browser tests for every page (Phases 1-8), at desktop and phone widths.

They start a real server on a free port with a fresh temporary database, open each page in
headless Chromium, and fail on JavaScript errors, failed requests, or horizontal page overflow.
They also run the main user flows: opening an investigation, creating a case, changing its
status, adding a note and downloading the reports.

Skipped automatically if Playwright or a Chromium build is not available. Install with:
    pip install -r requirements-dev.txt
    python -m playwright install chromium     (not needed if a Chromium is already installed)

Run with:  python -m pytest -v tests/test_ui_pages.py
"""
import threading

import pytest

from app import create_app

sync_api = pytest.importorskip("playwright.sync_api")

PAGES = ["/", "/dataset", "/graph", "/detection", "/risk", "/evaluation",
         "/investigation", "/timeline", "/cases"]
WIDTHS = [(1280, 860), (390, 844)]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    from werkzeug.serving import make_server
    db = str(tmp_path_factory.mktemp("ui") / "ui.db")
    app = create_app(db)
    client = app.test_client()
    assert client.post("/api/dataset/generate", json={"accounts": 300}).status_code == 200
    httpd = make_server("127.0.0.1", 0, app)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as exc:  # no Chromium available on this machine
            pytest.skip(f"Chromium is not available: {exc}")
        yield browser
        browser.close()


def _new_page(browser, width, height, enforce_csp=False):
    # bypass_csp lets Playwright run its own wait predicates. The app's policy is still
    # enforced by the separate CSP test below, which does not bypass it.
    context = browser.new_context(viewport={"width": width, "height": height},
                                  bypass_csp=not enforce_csp)
    page = context.new_page()
    problems = []
    page.on("pageerror", lambda e: problems.append(f"page error: {e}"))
    page.on("console", lambda m: problems.append(f"console error: {m.text}") if m.type == "error" else None)
    page.on("requestfailed", lambda r: problems.append(f"request failed: {r.url}"))
    return context, page, problems


@pytest.mark.parametrize("width,height", WIDTHS)
@pytest.mark.parametrize("path", PAGES)
def test_page_has_no_js_errors_and_no_horizontal_overflow(browser, server, path, width, height):
    context, page, problems = _new_page(browser, width, height)
    try:
        page.goto(server + path, wait_until="networkidle")
        page.wait_for_timeout(600)
        overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert overflow <= 1, f"{path} overflows by {overflow}px at {width}px wide"
        assert problems == [], f"{path}: {problems}"
    finally:
        context.close()


def test_dashboard_cards_show_real_numbers(browser, server):
    context, page, problems = _new_page(browser, 1280, 860)
    try:
        page.goto(server + "/", wait_until="networkidle")
        page.wait_for_function("document.getElementById('c-accounts').textContent !== '-'")
        assert page.text_content("#c-accounts") not in ("", "-")
        assert page.text_content("#e-precision").endswith("%")
        assert problems == []
    finally:
        context.close()


def test_investigation_to_case_to_report_flow(browser, server):
    context, page, problems = _new_page(browser, 1280, 900)
    try:
        page.goto(server + "/investigation", wait_until="networkidle")
        page.click(".net-item")
        page.click("text=Open a case from this network")
        page.wait_for_selector("#detail-body .action-row a")
        href = page.get_attribute("#detail-body .action-row a", "href")
        assert href.startswith("/cases/CASE-")

        page.goto(server + href, wait_until="networkidle")
        page.wait_for_selector("#case-facts")
        page.click("text=Start investigation")
        page.wait_for_function("document.querySelector('#case-facts dd:nth-of-type(2)').textContent.includes('under investigation')")

        page.fill("#n-text", "Checked the loop against the dataset.")
        page.click("#note-form button")
        page.wait_for_selector("#note-list >> text=Checked the loop against the dataset.")

        page.fill("#v-ref", "F-0001")
        page.select_option("#v-type", "finding")
        page.click("#evidence-form button")
        page.wait_for_selector("#evidence-msg >> text=Evidence attached.")

        pdf = page.evaluate("fetch(document.getElementById('report-pdf').href).then(r => [r.status, r.headers.get('content-type')])")
        assert pdf == [200, "application/pdf"]
        json_report = page.evaluate("fetch(document.getElementById('report-json').href).then(r => [r.status, r.headers.get('content-type')])")
        assert json_report[0] == 200 and "json" in json_report[1]
        assert problems == []
    finally:
        context.close()


def test_timeline_filter_and_investigation_deep_link(browser, server):
    context, page, problems = _new_page(browser, 1280, 860)
    try:
        page.goto(server + "/timeline", wait_until="networkidle")
        page.wait_for_selector("#timeline-table tbody tr")
        all_rows = page.locator("#timeline-table tbody tr").count()
        page.select_option("#f-pattern", "circular_flow")
        page.click("#filter-form button[type=submit]")
        page.wait_for_timeout(700)
        filtered_rows = page.locator("#timeline-table tbody tr").count()
        assert 1 <= filtered_rows <= all_rows
        evidence_cells = page.eval_on_selector_all(
            "#timeline-table tbody tr", "rows => rows.map(r => r.cells[8].textContent)")
        assert evidence_cells and all("Circular flow" in text for text in evidence_cells)
        page.goto(server + "/investigation?account=ACC00253", wait_until="networkidle")
        page.wait_for_selector("#detail-body h2")
        assert problems == []
    finally:
        context.close()


PAGES_FOR_CSP = ["/", "/dataset", "/graph", "/detection", "/risk", "/evaluation",
                 "/investigation", "/timeline", "/cases"]


def test_pages_obey_the_content_security_policy(browser, server):
    """Loads every page with the real policy enforced and fails on any CSP violation."""
    context, page, problems = _new_page(browser, 1280, 860, enforce_csp=True)
    try:
        for path in PAGES_FOR_CSP:
            page.goto(server + path, wait_until="networkidle")
            page.wait_for_timeout(400)
        violations = [p for p in problems if "Content Security Policy" in p]
        assert violations == [], violations
    finally:
        context.close()
