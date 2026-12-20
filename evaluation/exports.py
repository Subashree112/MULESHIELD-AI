"""Turn an evaluation report into flat rows for CSV download."""
import csv
import io
import json

METRIC_COLUMNS = ["section", "name", "tp", "fp", "fn", "tn", "precision", "recall", "f1",
                  "accuracy", "recall_on_observable"]
ERROR_COLUMNS = ["scope", "kind", "rule", "account_id", "transaction_id", "sender", "receiver",
                 "amount", "scenario", "pattern", "score", "level", "finding_ids", "explanation"]
THRESHOLD_COLUMNS = ["section", "name", "setting", "findings_reported", "account_tp", "account_fp",
                     "account_fn", "account_precision", "account_recall", "account_f1",
                     "transaction_precision", "transaction_recall"]


def _metric_row(section, name, block):
    return {"section": section, "name": name, "tp": block.get("tp"), "fp": block.get("fp"),
            "fn": block.get("fn"), "tn": block.get("tn"), "precision": block.get("precision"),
            "recall": block.get("recall"), "f1": block.get("f1"), "accuracy": block.get("accuracy"),
            "recall_on_observable": block.get("recall_on_observable")}


def metric_rows(report):
    rows = [_metric_row("account, overall", "all planted suspicious accounts", report["account_level"]),
            _metric_row("transaction, overall", "both parties planted suspicious",
                        report["transaction_level"])]
    for rule, block in report["by_rule"].items():
        rows.append(_metric_row("account, rule", rule, block["account_level"]))
        rows.append(_metric_row("transaction, rule", rule, block["transaction_level"]))
    rows.append(_metric_row("networks, account", "accounts in detected networks",
                            report["networks"]["account_level"]))
    for point in report["risk"]["cutoff_curve"]:
        rows.append(_metric_row("risk cut-off", f">= {point['cutoff']}", point))
    return rows


def error_rows(report):
    rows = []
    for e in report["errors"]["account"]:
        rows.append({"scope": "account", "kind": e["kind"], "rule": e["rule"],
                     "account_id": e["account_id"], "transaction_id": "", "sender": "", "receiver": "",
                     "amount": "", "scenario": e["scenario"], "pattern": e["pattern"],
                     "score": e["score"], "level": e["level"],
                     "finding_ids": " ".join(e.get("finding_ids") or e.get("held_back_finding_ids") or []),
                     "explanation": e["explanation"]})
    for e in report["errors"]["transaction"]:
        rows.append({"scope": "transaction", "kind": e["kind"], "rule": "overall",
                     "account_id": "", "transaction_id": e["transaction_id"], "sender": e["sender"],
                     "receiver": e["receiver"], "amount": e["amount"], "scenario": "", "pattern": "",
                     "score": "", "level": "", "finding_ids": "", "explanation": e["explanation"]})
    return rows


def threshold_rows(report):
    rows = []
    for exp in report.get("experiments", []):
        rows.append(_threshold_row("experiment", exp["name"], "", exp))
    for sweep in report.get("sweeps", []):
        for row in sweep["rows"]:
            rows.append(_threshold_row(f"sweep: {sweep['name']}", row["name"], sweep["path"], row))
    return rows


def _threshold_row(section, name, setting, row):
    return {"section": section, "name": name, "setting": setting,
            "findings_reported": row["findings_reported"],
            "account_tp": row["account"]["tp"], "account_fp": row["account"]["fp"],
            "account_fn": row["account"]["fn"], "account_precision": row["account"]["precision"],
            "account_recall": row["account"]["recall"], "account_f1": row["account"]["f1"],
            "transaction_precision": row["transaction"]["precision"],
            "transaction_recall": row["transaction"]["recall"]}


def to_csv(rows, columns):
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in columns})
    return buffer.getvalue()


def to_json(report):
    return json.dumps(report, indent=2, sort_keys=True)
