"""Pure metric functions. They take sets and dictionaries, not databases.

Undefined values (for example precision when nothing was predicted) are returned as
None with a reason, never as 0, so a missing answer is not mistaken for a bad one.
"""


def _round(value, places=4):
    return None if value is None else round(value, places)


def classification_metrics(predicted, actual, universe):
    """Confusion counts and metrics for a yes/no decision over `universe`.

    predicted : items the detector marked positive
    actual    : items that are truly positive (ground truth)
    universe  : every item that was judged
    """
    universe = set(universe)
    predicted = set(predicted)
    actual = set(actual)
    outside = (predicted | actual) - universe
    if outside:
        raise ValueError(f"{len(outside)} item(s) are outside the evaluated universe, "
                         f"for example {sorted(outside)[0]}")

    tp = len(predicted & actual)
    fp = len(predicted - actual)
    fn = len(actual - predicted)
    tn = len(universe - predicted - actual)
    total = len(universe)

    undefined = {}
    precision = _safe_div(tp, tp + fp)
    if precision is None:
        undefined["precision"] = "nothing was predicted positive"
    recall = _safe_div(tp, tp + fn)
    if recall is None:
        undefined["recall"] = "there are no true positives in the ground truth"
    specificity = _safe_div(tn, tn + fp)
    if specificity is None:
        undefined["specificity"] = "there are no true negatives in the ground truth"
    accuracy = _safe_div(tp + tn, total)
    if accuracy is None:
        undefined["accuracy"] = "the universe is empty"

    if precision is None or recall is None:
        f1 = None
        if "f1" not in undefined:
            undefined["f1"] = "precision or recall is undefined"
    elif precision + recall == 0:
        f1 = 0.0
    else:
        f1 = 2 * precision * recall / (precision + recall)

    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "actual_positive": len(actual), "predicted_positive": len(predicted),
        "total": total,
        "precision": _round(precision), "recall": _round(recall), "f1": _round(f1),
        "accuracy": _round(accuracy), "specificity": _round(specificity),
        "undefined": undefined,
    }


def _safe_div(numerator, denominator):
    return None if denominator == 0 else numerator / denominator


def score_cutoff_curve(scores, actual, universe, cutoffs):
    """Precision and recall when an item is predicted positive if its score is at least a cutoff.

    scores   : {item: score}. Items missing from scores count as score 0.
    """
    universe = set(universe)
    curve = []
    for cutoff in sorted(cutoffs):
        predicted = {item for item in universe if scores.get(item, 0.0) >= cutoff}
        row = classification_metrics(predicted, actual, universe)
        row["cutoff"] = cutoff
        curve.append(row)
    return curve


def histogram(values, edges):
    """Counts of values in bins [edges[i], edges[i+1]). The last bin includes its upper edge."""
    counts = [0] * (len(edges) - 1)
    for value in values:
        for i in range(len(edges) - 1):
            last = i == len(edges) - 2
            if edges[i] <= value < edges[i + 1] or (last and value == edges[i + 1]):
                counts[i] += 1
                break
    return counts
