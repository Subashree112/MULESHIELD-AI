"""
MULESHIELD AI - Flask web application entry point.

Run with:  python app.py   (or double-click start.bat on Windows)
Then open: http://127.0.0.1:5000
"""
from flask import Flask, Response, jsonify, render_template, request, session
from werkzeug.utils import secure_filename

import config
import security
from datetime import datetime
from database.db import get_connection, init_db, read_meta
from generator.csv_import import ImportRefused, import_csv
from generator.seed import ensure_first_run_data, seed_standard_dataset
from engine import runs
from evaluation import store as evaluation_store
from generator.storage import (
    EXPORT_TABLES,
    dataset_exists,
    dataset_summary,
    export_csv,
    fetch_rows,
)
from analysis.graph_service import (
    AccountNotFound,
    get_paths,
    get_statistics,
    get_trace,
)
from engine import detection_service, investigation_service, risk_service
from reports import dashboard_summary as dashboard_service
from engine.investigation_service import NetworkNotFound
from cases import report as case_report
from cases import service as case_service
from cases.service import CaseNotFound, CaseValidationError, EvidenceNotFound, InvalidTransition
from evaluation import exports as eval_exports
from evaluation import service as eval_service
from engine.reason_codes import PATTERN_TITLES


def clear_all_caches():
    """Forget in-memory results so the next request reads the newly stored data."""
    detection_service.clear_cache()
    risk_service.clear_cache()
    eval_service.clear_cache()


def _data_source_label(db_path):
    """Short label for the sidebar, so it is always clear whether data is synthetic or imported."""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT source, file_name FROM dataset_imports WHERE is_active = 1").fetchone()
    finally:
        conn.close()
    if row is None:
        return "No dataset loaded"
    if row["source"] == "generated":
        return "Synthetic dataset"
    return "Imported file: " + row["file_name"]


def create_app(db_path=None, csrf_enabled=None):
    """Application factory.

    Building the app inside a function lets tests create a fresh app that
    uses a temporary database.
    """
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path  # None means the real project database
    app.secret_key = security.resolve_secret_key(db_path)
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=config.MAX_UPLOAD_MB * 1024 * 1024,
        CSRF_ENABLED=config.CSRF_ENABLED if csrf_enabled is None else bool(csrf_enabled),
    )

    # Create the database file and foundation tables on startup.
    init_db(db_path)

    @app.route("/")
    def index():
        """Phase 7 dashboard: summary cards and charts, all from the current dataset."""
        return render_template(
            "index.html",
            app_name=config.APP_NAME,
            tagline=config.APP_TAGLINE,
            version=config.APP_VERSION,
            notice=config.SIMULATION_NOTICE,
        )

    @app.route("/api/dashboard/summary")
    def api_dashboard_summary():
        try:
            return jsonify(dashboard_service.dashboard_summary(app.config["DB_PATH"]))
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/health")
    def health():
        """Simple status check. The dashboard calls this to show system status."""
        schema = read_meta("schema_version", app.config["DB_PATH"])
        return jsonify(
            {
                "status": "ok" if schema == config.SCHEMA_VERSION else "error",
                "app": config.APP_NAME,
                "version": config.APP_VERSION,
                "database": "connected" if schema is not None else "missing",
                "schema_version": schema,
                "mode": "simulation",
            }
        )

    # ------------------------------------------------------------------
    # Phase 2: synthetic dataset pages and API
    # ------------------------------------------------------------------
    db = app.config["DB_PATH"]

    def error(message, status):
        return jsonify({"error": message}), status

    def int_arg(name, default, low, high):
        try:
            value = int(request.args.get(name, default))
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be a whole number")
        return max(low, min(high, value))

    @app.route("/dataset")
    def dataset_page():
        return render_template(
            "dataset.html",
            app_name=config.APP_NAME,
            notice=config.SIMULATION_NOTICE,
            export_tables=EXPORT_TABLES,
        )

    @app.route("/api/dataset/summary")
    def api_dataset_summary():
        return jsonify(dataset_summary(db))

    @app.route("/api/dataset/generate", methods=["POST"])
    def api_dataset_generate():
        """Generate and save a new dataset. Body (all optional):
        {"size": "small|standard|large"} or {"accounts": 150},
        and {"scenario_mix": {"normal_banking": 0.5, ...}}.
        The seed always comes from config.py so results are reproducible.
        """
        payload = request.get_json(silent=True) or {}
        if not isinstance(payload, dict):
            return error("request body must be a JSON object", 400)
        accounts = payload.get("accounts")
        if accounts is None:
            size = payload.get("size", config.DEFAULT_DATASET_SIZE)
            if size not in config.DATASET_SIZES:
                return error(f"size must be one of: {', '.join(config.DATASET_SIZES)}", 400)
            target = config.DATASET_SIZES[size]
        else:
            if isinstance(accounts, bool) or not isinstance(accounts, int):
                return error("accounts must be a whole number", 400)
            target = accounts
        mix = payload.get("scenario_mix")
        if mix is not None and not isinstance(mix, dict):
            return error("scenario_mix must be a JSON object", 400)
        try:
            stored = seed_standard_dataset(db, target_accounts=target, scenario_mix=mix)
        except ValueError as exc:
            return error(str(exc), 400)
        clear_all_caches()
        return jsonify({"ok": True, "summary": dataset_summary(db), "stored": stored})

    @app.route("/api/dataset/accounts")
    def api_dataset_accounts():
        try:
            limit = int_arg("limit", 25, 1, 200)
            offset = int_arg("offset", 0, 0, 10_000_000)
        except ValueError as exc:
            return error(str(exc), 400)
        return jsonify(fetch_rows("accounts", limit=limit, offset=offset,
                                  bank_id=request.args.get("bank_id") or None,
                                  db_path=db))

    @app.route("/api/dataset/transactions")
    def api_dataset_transactions():
        try:
            limit = int_arg("limit", 25, 1, 200)
            offset = int_arg("offset", 0, 0, 10_000_000)
        except ValueError as exc:
            return error(str(exc), 400)
        return jsonify(fetch_rows("transactions", limit=limit, offset=offset,
                                  account_id=request.args.get("account_id") or None,
                                  db_path=db))

    @app.route("/api/dataset/export/<table>")
    def api_dataset_export(table):
        if table not in EXPORT_TABLES:
            return error(f"unknown table; choose from: {', '.join(EXPORT_TABLES)}", 404)
        if not dataset_exists(db):
            return error("generate a dataset first", 409)
        return Response(
            export_csv(table, db),
            mimetype="text/csv",
            headers={"Content-Disposition": f"attachment; filename={table}.csv"},
        )

    # ------------------------------------------------------------------
    # Phase 3: transaction graph pages and API
    # All graph endpoints accept the same filter parameters:
    # bank_id, account_id, hops, min_amount, max_amount, start_date,
    # end_date, statuses (comma-separated).
    # ------------------------------------------------------------------
    @app.route("/graph")
    def graph_page():
        return render_template(
            "graph.html",
            app_name=config.APP_NAME,
            notice=config.SIMULATION_NOTICE,
        )

    @app.route("/api/graph/stats")
    def api_graph_stats():
        try:
            return jsonify(get_statistics(request.args, db))
        except ValueError as exc:
            return error(str(exc), 400)

    @app.route("/api/graph/data")
    def api_graph_data():
        try:
            max_nodes = int_arg("max_nodes", 200, 1, 500)
            return jsonify(investigation_service.graph_view(request.args, max_nodes, db))
        except ValueError as exc:
            return error(str(exc), 400)

    @app.route("/api/graph/trace")
    def api_graph_trace():
        try:
            max_hops = int_arg("max_hops", 3, 1, 4)
            raw_min = request.args.get("min_hop_amount", "0") or "0"
            min_hop_amount = float(raw_min)
            return jsonify(get_trace(
                request.args,
                request.args.get("account_id"),
                request.args.get("direction", "out"),
                max_hops,
                min_hop_amount,
                db,
            ))
        except AccountNotFound as exc:
            return error(str(exc), 404)
        except (ValueError, TypeError) as exc:
            return error(str(exc), 400)

    @app.route("/api/graph/paths")
    def api_graph_paths():
        try:
            max_hops = int_arg("max_hops", 4, 1, 4)
            max_paths = int_arg("max_paths", 20, 1, 100)
            return jsonify(get_paths(
                request.args,
                request.args.get("source"),
                request.args.get("target"),
                max_hops,
                max_paths,
                db,
            ))
        except AccountNotFound as exc:
            return error(str(exc), 404)
        except ValueError as exc:
            return error(str(exc), 400)

    # ------------------------------------------------------------------
    # Phase 4: suspicious pattern detection page and API
    # Filters are the same as the graph endpoints, plus:
    # pattern (funnel|pass_through|circular_flow), min_confidence (0-0.95),
    # include_held_back (true|false).
    # ------------------------------------------------------------------
    @app.route("/detection")
    def detection_page():
        return render_template(
            "detection.html",
            app_name=config.APP_NAME,
            notice=config.SIMULATION_NOTICE,
        )

    @app.route("/api/detection/config")
    def api_detection_config():
        return jsonify(detection_service.detection_config())

    @app.route("/api/detection/run")
    def api_detection_run():
        try:
            return jsonify(detection_service.get_detection(request.args, db)["summary"])
        except ValueError as exc:
            return error(str(exc), 400)

    @app.route("/api/detection/findings")
    def api_detection_findings():
        try:
            pattern = request.args.get("pattern") or None
            if pattern and pattern not in PATTERN_TITLES:
                return error(f"pattern must be one of: {', '.join(PATTERN_TITLES)}", 400)
            raw_conf = request.args.get("min_confidence", "0") or "0"
            min_confidence = float(raw_conf)
            include_held = request.args.get("include_held_back", "false").lower() == "true"
            result = detection_service.get_detection(request.args, db)
            findings = detection_service.filter_findings(
                result, pattern, min_confidence, include_held)
            return jsonify({"count": len(findings), "findings": findings,
                            "filters": result["filters"]})
        except (ValueError, TypeError) as exc:
            return error(str(exc), 400)

    @app.route("/api/detection/networks")
    def api_detection_networks():
        try:
            result = detection_service.get_detection(request.args, db)
            return jsonify({"count": len(result["networks"]), "networks": result["networks"],
                            "filters": result["filters"]})
        except ValueError as exc:
            return error(str(exc), 400)

    @app.route("/api/detection/account/<account_id>")
    def api_detection_account(account_id):
        try:
            return jsonify(detection_service.account_view(request.args, account_id, db))
        except AccountNotFound as exc:
            return error(str(exc), 404)
        except ValueError as exc:
            return error(str(exc), 400)

    # ------------------------------------------------------------------
    # Phase 5: explainable risk scores and the Risk Overview page.
    # Filters: the graph filters, plus level (low|medium|high|critical),
    # min_score (0-100), pattern (funnel|pass_through|circular_flow), search (account id),
    # limit and offset for the list.
    # ------------------------------------------------------------------
    @app.route("/risk")
    def risk_page():
        return render_template("risk.html", app_name=config.APP_NAME,
                               notice=config.SIMULATION_NOTICE)

    @app.route("/api/risk/config")
    def api_risk_config():
        return jsonify(risk_service.risk_config())

    @app.route("/api/risk/summary")
    def api_risk_summary():
        try:
            risk = risk_service.get_risk(request.args, db)
            return jsonify({"summary": risk["summary"], "filters": risk["filters"],
                            "notice": risk["notice"]})
        except ValueError as exc:
            return error(str(exc), 400)

    @app.route("/api/risk/accounts")
    def api_risk_accounts():
        try:
            level = request.args.get("level") or None
            if level and level not in risk_service.LEVELS:
                return error(f"level must be one of: {', '.join(risk_service.LEVELS)}", 400)
            pattern = request.args.get("pattern") or None
            if pattern and pattern not in PATTERN_TITLES:
                return error(f"pattern must be one of: {', '.join(PATTERN_TITLES)}", 400)
            min_score = float(request.args.get("min_score", "0") or "0")
            if not 0 <= min_score <= 100:
                return error("min_score must be between 0 and 100", 400)
            limit = int(request.args.get("limit", "50") or "50")
            offset = int(request.args.get("offset", "0") or "0")
            if not 1 <= limit <= 500 or offset < 0:
                return error("limit must be 1-500 and offset must be 0 or more", 400)
            risk = risk_service.get_risk(request.args, db)
            matches = risk_service.filter_profiles(
                risk, level=level, min_score=min_score, pattern=pattern,
                search=request.args.get("search"))
            page = matches[offset:offset + limit]
            nodes = risk["graph"].nodes
            rows = []
            for p in page:
                node = nodes[p["account_id"]]
                rows.append({**_risk_row(p), "bank_name": node["bank_name"],
                             "transaction_count": node["transaction_count"]})
            return jsonify({"count": len(matches), "limit": limit, "offset": offset,
                            "accounts": rows, "filters": risk["filters"]})
        except (ValueError, TypeError) as exc:
            return error(str(exc), 400)

    @app.route("/api/risk/accounts/<account_id>")
    def api_risk_account(account_id):
        try:
            return jsonify(risk_service.get_profile(request.args, account_id, db))
        except AccountNotFound as exc:
            return error(str(exc), 404)
        except ValueError as exc:
            return error(str(exc), 400)

    # ------------------------------------------------------------------
    # Phase 6: detection accuracy evaluation. Compares detector output with the
    # synthetic ground-truth labels. Evaluation only: nothing here changes detection.
    # The whole dataset is evaluated (no graph filters), so the numbers are comparable.
    # ------------------------------------------------------------------
    @app.route("/evaluation")
    def evaluation_page():
        return render_template("evaluation.html", app_name=config.APP_NAME,
                               notice=config.SIMULATION_NOTICE)

    def _eval_report():
        include = request.args.get("experiments", "true").lower() != "false"
        return eval_service.get_report(db, include_experiments=include)

    def _attachment(body, mimetype, filename):
        return Response(body, mimetype=mimetype,
                        headers={"Content-Disposition": f"attachment; filename={filename}"})

    @app.route("/api/evaluation/config")
    def api_evaluation_config():
        from evaluation.evaluate import LIMITATIONS
        return jsonify({"settings": config.EVALUATION, "limitations": LIMITATIONS,
                        "detection_settings_source": "config.DETECTION (never changed by evaluation)"})

    @app.route("/api/evaluation/report")
    def api_evaluation_report():
        try:
            return jsonify(_eval_report())
        except ValueError as exc:
            return error(str(exc), 400)

    @app.route("/api/evaluation/report.json")
    def api_evaluation_report_json():
        try:
            return _attachment(eval_exports.to_json(_eval_report()), "application/json",
                               "muleshield_evaluation_report.json")
        except ValueError as exc:
            return error(str(exc), 400)

    @app.route("/api/evaluation/report.csv")
    def api_evaluation_report_csv():
        try:
            rows = eval_exports.metric_rows(_eval_report())
            return _attachment(eval_exports.to_csv(rows, eval_exports.METRIC_COLUMNS), "text/csv",
                               "muleshield_evaluation_metrics.csv")
        except ValueError as exc:
            return error(str(exc), 400)

    @app.route("/api/evaluation/errors")
    def api_evaluation_errors():
        try:
            kind = request.args.get("kind") or None
            if kind not in (None, "account", "transaction"):
                return error("kind must be account or transaction", 400)
            error_type = request.args.get("type") or None
            if error_type not in (None, "false_positive", "false_negative"):
                return error("type must be false_positive or false_negative", 400)
            rule = request.args.get("rule") or None
            if rule not in (None, "funnel", "pass_through", "circular_flow"):
                return error("rule must be funnel, pass_through or circular_flow", 400)
            limit = int(request.args.get("limit", "50") or "50")
            offset = int(request.args.get("offset", "0") or "0")
            if not 1 <= limit <= 500 or offset < 0:
                return error("limit must be 1-500 and offset must be 0 or more", 400)
            items = eval_service.filter_errors(_eval_report(), kind, error_type, rule)
            return jsonify({"count": len(items), "limit": limit, "offset": offset,
                            "errors": items[offset:offset + limit]})
        except (ValueError, TypeError) as exc:
            return error(str(exc), 400)

    @app.route("/api/evaluation/errors.csv")
    def api_evaluation_errors_csv():
        try:
            rows = eval_exports.error_rows(_eval_report())
            return _attachment(eval_exports.to_csv(rows, eval_exports.ERROR_COLUMNS), "text/csv",
                               "muleshield_evaluation_errors.csv")
        except ValueError as exc:
            return error(str(exc), 400)

    @app.route("/api/evaluation/thresholds")
    def api_evaluation_thresholds():
        try:
            report = _eval_report()
            return jsonify({"experiments": report.get("experiments", []),
                            "sweeps": report.get("sweeps", [])})
        except ValueError as exc:
            return error(str(exc), 400)

    @app.route("/api/evaluation/thresholds.csv")
    def api_evaluation_thresholds_csv():
        try:
            rows = eval_exports.threshold_rows(_eval_report())
            return _attachment(eval_exports.to_csv(rows, eval_exports.THRESHOLD_COLUMNS), "text/csv",
                               "muleshield_threshold_comparison.csv")
        except ValueError as exc:
            return error(str(exc), 400)

    # ------------------------------------------------------------------
    # Phase 7: investigation views and timeline.
    # Graph filters apply, plus: min_risk (low|medium|high|critical), for networks and timeline:
    # network_id, account_id, pattern (funnel|pass_through|circular_flow).
    # ------------------------------------------------------------------
    @app.route("/investigation")
    def investigation_page():
        return render_template("investigation.html", app_name=config.APP_NAME,
                               notice=config.SIMULATION_NOTICE)

    @app.route("/timeline")
    def timeline_page():
        return render_template("timeline.html", app_name=config.APP_NAME,
                               notice=config.SIMULATION_NOTICE)

    @app.route("/api/investigation/networks")
    def api_investigation_networks():
        try:
            return jsonify(investigation_service.network_list(request.args, db))
        except ValueError as exc:
            return error(str(exc), 400)

    @app.route("/api/investigation/networks/<network_id>")
    def api_investigation_network(network_id):
        try:
            return jsonify(investigation_service.network_detail(request.args, network_id, db))
        except NetworkNotFound as exc:
            return error(str(exc), 404)
        except ValueError as exc:
            return error(str(exc), 400)

    @app.route("/api/investigation/accounts/<account_id>")
    def api_investigation_account(account_id):
        try:
            return jsonify(investigation_service.account_investigation(request.args, account_id, db))
        except AccountNotFound as exc:
            return error(str(exc), 404)
        except ValueError as exc:
            return error(str(exc), 400)

    @app.route("/api/timeline")
    def api_timeline():
        try:
            limit = int_arg("limit", 100, 1, 500)
            offset = int_arg("offset", 0, 0, 10_000_000)
            pattern = request.args.get("pattern") or None
            if pattern and pattern not in PATTERN_TITLES:
                return error(f"pattern must be one of: {', '.join(PATTERN_TITLES)}", 400)
            account = (request.args.get("account_id") or "").strip().upper() or None
            return jsonify(investigation_service.timeline(
                request.args, db,
                account_id=account,
                network_id=request.args.get("network_id") or None,
                pattern=pattern,
                min_risk=investigation_service._min_risk(request.args),
                limit=limit, offset=offset))
        except NetworkNotFound as exc:
            return error(str(exc), 404)
        except ValueError as exc:
            return error(str(exc), 400)



    # ------------------------------------------------------------------
    # Phase 8: investigation cases, evidence, notes, reports.
    # Evidence is copied from the current detector and risk output; it is never typed in.
    # ------------------------------------------------------------------
    case_problems = (CaseNotFound, CaseValidationError, EvidenceNotFound, InvalidTransition,
                     AccountNotFound, NetworkNotFound)

    def case_problem(exc):
        if isinstance(exc, InvalidTransition):
            code = 409
        elif isinstance(exc, (CaseNotFound, EvidenceNotFound, AccountNotFound, NetworkNotFound)):
            code = 404
        else:
            code = 400
        return jsonify({"error": str(exc)}), code

    def json_body():
        body = request.get_json(silent=True)
        if body is None:
            raise CaseValidationError("Send the request body as JSON.")
        return body

    @app.route("/cases")
    def cases_page():
        return render_template("cases.html", app_name=config.APP_NAME, notice=config.SIMULATION_NOTICE)

    @app.route("/cases/<case_id>")
    def case_page(case_id):
        return render_template("case.html", app_name=config.APP_NAME, notice=config.SIMULATION_NOTICE,
                               case_id=case_id)

    @app.route("/api/cases/summary")
    def api_cases_summary():
        return jsonify(case_service.case_summary(db))

    @app.route("/api/cases", methods=["GET", "POST"])
    def api_cases():
        try:
            if request.method == "POST":
                return jsonify(case_service.create_case(json_body(), db)), 201
            return jsonify(case_service.list_cases(request.args, db))
        except case_problems as exc:
            return case_problem(exc)

    @app.route("/api/cases/<case_id>", methods=["GET", "PATCH"])
    def api_case(case_id):
        try:
            if request.method == "PATCH":
                return jsonify(case_service.update_case(case_id, json_body(), db))
            return jsonify(case_service.get_case(case_id, db))
        except case_problems as exc:
            return case_problem(exc)

    @app.route("/api/cases/<case_id>/status", methods=["POST"])
    def api_case_status(case_id):
        try:
            return jsonify(case_service.update_status(case_id, json_body().get("status"), db))
        except case_problems as exc:
            return case_problem(exc)

    @app.route("/api/cases/<case_id>/notes", methods=["POST"])
    def api_case_notes(case_id):
        try:
            return jsonify(case_service.add_note(case_id, json_body().get("note"), db)), 201
        except case_problems as exc:
            return case_problem(exc)

    @app.route("/api/cases/<case_id>/evidence", methods=["POST"])
    def api_case_evidence(case_id):
        try:
            body = json_body()
            return jsonify(case_service.attach_evidence(case_id, body.get("link_type"), body.get("ref_id"), db)), 201
        except case_problems as exc:
            return case_problem(exc)

    @app.route("/api/cases/<case_id>/report.json")
    def api_case_report_json(case_id):
        try:
            data = case_report.report_json_bytes(case_id, db)
        except case_problems as exc:
            return case_problem(exc)
        return Response(data, mimetype="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{case_id}-report.json"'})

    @app.route("/api/cases/<case_id>/report.pdf")
    def api_case_report_pdf(case_id):
        try:
            data = case_report.report_pdf_bytes(case_id, db)
        except case_problems as exc:
            return case_problem(exc)
        return Response(data, mimetype="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{case_id}-report.pdf"'})

    @app.context_processor
    def inject_page_context():
        return {"csrf_token_value": security.current_token(session),
                "data_source": _data_source_label(db)}

    @app.before_request
    def check_csrf():
        if not app.config["CSRF_ENABLED"] or request.method in security.SAFE_METHODS:
            return None
        supplied = request.headers.get(security.CSRF_HEADER) or request.form.get(security.CSRF_FIELD)
        if not security.token_is_valid(session, supplied):
            return jsonify({"error": "Security check failed. Reload the page and try again."}), 403
        return None

    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'; "
            "base-uri 'self'; form-action 'self'")
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(413)
    def too_large(exc):
        limit = config.MAX_UPLOAD_MB
        if request.path.startswith("/api/"):
            return jsonify({"error": f"The file is larger than {limit} MB."}), 413
        return f"The file is larger than {limit} MB.", 413

    REVIEW_STATUSES = ("new", "under_review", "cleared", "escalated")

    @app.route("/api/dataset/imports")
    def api_dataset_imports():
        conn = get_connection(db)
        try:
            rows = [dict(r) for r in conn.execute(
                "SELECT import_id, created_at, source, file_name, account_count, transaction_count, "
                "rejected_rows, is_active FROM dataset_imports ORDER BY import_id DESC LIMIT 50")]
        finally:
            conn.close()
        return jsonify({"imports": rows})

    @app.route("/api/dataset/import", methods=["POST"])
    def api_dataset_import():
        """Import a transactions CSV (field "transactions") and optional accounts CSV (field "accounts")."""
        limit = config.MAX_UPLOAD_MB * 1024 * 1024
        upload = request.files.get("transactions")
        if upload is None or not upload.filename:
            return error("Choose a transactions CSV file to upload.", 400)
        if not upload.filename.lower().endswith(".csv"):
            return error("Only .csv files can be imported.", 400)
        raw_transactions = upload.read(limit + 1)
        accounts_upload = request.files.get("accounts")
        raw_accounts = None
        if accounts_upload is not None and accounts_upload.filename:
            if not accounts_upload.filename.lower().endswith(".csv"):
                return error("The accounts file must be a .csv file.", 400)
            raw_accounts = accounts_upload.read(limit + 1)
        if len(raw_transactions) > limit or (raw_accounts and len(raw_accounts) > limit):
            return error(f"The file is larger than {config.MAX_UPLOAD_MB} MB.", 413)
        file_name = secure_filename(upload.filename) or "upload.csv"
        try:
            result = import_csv(raw_transactions, file_name, db, accounts_bytes=raw_accounts)
        except ImportRefused as exc:
            return jsonify({"error": str(exc), "rejected_examples": exc.rejected}), exc.status
        run = runs.run_detection(db, dataset_import_id=result["import_id"])
        evaluation_id = evaluation_store.record_evaluation(db, detection_run_id=run["run_id"])
        clear_all_caches()
        return jsonify({"ok": True, "import": result, "run": run,
                        "evaluation_run_id": evaluation_id}), 201

    @app.route("/api/detection/runs", methods=["GET", "POST"])
    def api_detection_runs():
        if request.method == "POST":
            conn = get_connection(db)
            try:
                row = conn.execute("SELECT import_id FROM dataset_imports WHERE is_active = 1").fetchone()
            finally:
                conn.close()
            if not dataset_exists(db):
                return error("No dataset is loaded. Generate or import one first.", 409)
            run = runs.run_detection(db, dataset_import_id=row["import_id"] if row else None)
            return jsonify({"ok": True, "run": run}), 201
        conn = get_connection(db)
        try:
            rows = [dict(r) for r in conn.execute(
                "SELECT run_id, created_at, dataset_import_id, flagged_accounts, network_count, "
                "finding_count, flagged_transactions, flagged_volume FROM detection_runs "
                "ORDER BY run_id DESC LIMIT 50")]
        finally:
            conn.close()
        return jsonify({"runs": rows})

    @app.route("/api/evaluation/status")
    def api_evaluation_status():
        """Tells the page whether scoring is possible before it asks for the full report."""
        if not dataset_exists(db):
            return jsonify({"labels_available": False,
                            "message": "No dataset is loaded. Generate one or import a CSV file first."})
        if evaluation_store.labels_available(db):
            return jsonify({"labels_available": True, "message": ""})
        return jsonify({"labels_available": False,
                        "message": "This dataset has no ground-truth labels. Precision, recall and the "
                                   "other scores are only calculated for generated synthetic data, "
                                   "because the labels are what they are measured against. Detection "
                                   "results and risk scores are still shown."})

    @app.route("/api/evaluation/runs", methods=["GET", "POST"])
    def api_evaluation_runs():
        if request.method == "POST":
            if not dataset_exists(db):
                return error("No dataset is loaded. Generate or import one first.", 409)
            latest = runs.latest_run(db)
            if latest is None:
                latest_id = runs.run_detection(db)["run_id"]
            else:
                latest_id = latest["run_id"]
            evaluation_id = evaluation_store.record_evaluation(db, detection_run_id=latest_id)
            return jsonify({"ok": True, "evaluation": evaluation_store.latest_evaluation(db),
                            "evaluation_run_id": evaluation_id}), 201
        conn = get_connection(db)
        try:
            rows = [dict(r) for r in conn.execute(
                "SELECT run_id, created_at, detection_run_id, labels_available FROM evaluation_runs "
                "ORDER BY run_id DESC LIMIT 50")]
        finally:
            conn.close()
        return jsonify({"runs": rows})

    @app.route("/api/risk/accounts/<account_id>/review", methods=["GET", "POST"])
    def api_account_review(account_id):
        account_id = (account_id or "").strip().upper()
        conn = get_connection(db)
        try:
            if conn.execute("SELECT 1 FROM accounts WHERE account_id = ?", (account_id,)).fetchone() is None:
                return error("That account is not in the current dataset.", 404)
            if request.method == "GET":
                row = conn.execute("SELECT status, note, updated_at FROM analyst_reviews "
                                   "WHERE account_id = ?", (account_id,)).fetchone()
                return jsonify({"account_id": account_id,
                                "status": row["status"] if row else "new",
                                "note": row["note"] if row else "",
                                "updated_at": row["updated_at"] if row else None})
            body = request.get_json(silent=True)
            if not isinstance(body, dict):
                return error("request body must be a JSON object", 400)
            status = str(body.get("status", "")).strip()
            if status not in REVIEW_STATUSES:
                return error(f"status must be one of: {', '.join(REVIEW_STATUSES)}", 400)
            note = str(body.get("note", "")).strip()
            if len(note) > 1000:
                return error("note must be 1000 characters or fewer", 400)
            stamp = datetime.now().isoformat(timespec="seconds")
            with conn:
                conn.execute(
                    """INSERT INTO analyst_reviews (account_id, status, note, updated_at)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT(account_id) DO UPDATE SET status = excluded.status,
                           note = excluded.note, updated_at = excluded.updated_at""",
                    (account_id, status, note, stamp))
            return jsonify({"account_id": account_id, "status": status, "note": note,
                            "updated_at": stamp})
        finally:
            conn.close()

    @app.errorhandler(404)
    def not_found(exc):
        # API callers always get JSON; page URLs keep Flask's normal 404 page.
        if request.path.startswith("/api/"):
            return jsonify({"error": "Not found."}), 404
        return exc

    @app.errorhandler(500)
    def internal_error(exc):
        # The traceback goes to the server log only, never to the response.
        if request.path.startswith("/api/"):
            return jsonify({"error": "Unexpected server error. See the server log."}), 500
        return "Unexpected server error. See the server log.", 500

    return app


def _risk_row(profile):
    """Short form of a profile, for the ranked list."""
    return {
        "rank": profile["rank"],
        "account_id": profile["account_id"],
        "account_type": profile["account_type"],
        "score": profile["score"],
        "level": profile["level"],
        "patterns": sorted({c["pattern_type"] for c in profile["counted_findings"]}),
        "finding_count": len(profile["finding_ids"]),
        "flagged_volume": profile["flagged_volume"],
        "is_merchant_profile": profile["is_merchant_profile"],
        "adjustments": [a["type"] for a in profile["adjustments"]],
    }


if __name__ == "__main__":
    # Only the real start-up touches the project database. Importing this file
    # (for example in tests) does not.
    app = create_app()
    # First run only: an empty database gets the synthetic dataset and one stored detection run.
    # An existing database is never overwritten here.
    status = ensure_first_run_data()
    print(f"Database: {config.DATABASE_PATH} ({status})")
    print(f"Open http://{config.HOST}:{config.PORT} in your browser. Press Ctrl+C to stop.")
    # debug is off so the app behaves the same for everyone.
    app.run(host=config.HOST, port=config.PORT, debug=False)
