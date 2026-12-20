"""Cached access to evaluation reports for the web app."""
from collections import OrderedDict

from evaluation.evaluate import evaluate

_CACHE = OrderedDict()
_CACHE_SIZE = 4


def clear_cache():
    _CACHE.clear()


def get_report(db_path, include_experiments=True):
    key = (db_path, bool(include_experiments))
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]
    report = evaluate(db_path, include_experiments=include_experiments)
    _CACHE[key] = report
    while len(_CACHE) > _CACHE_SIZE:
        _CACHE.popitem(last=False)
    return report


def filter_errors(report, kind=None, error_type=None, rule=None):
    """kind: account | transaction. error_type: false_positive | false_negative."""
    scope = report["errors"]
    if kind == "transaction":
        items = list(scope["transaction"])
    else:
        items = list(scope["account"]) if kind == "account" else list(scope["account"]) + list(scope["transaction"])
    if error_type:
        items = [e for e in items if e["kind"] == error_type]
    if rule:
        items = [e for e in items if e.get("rule") == rule]
    return items
