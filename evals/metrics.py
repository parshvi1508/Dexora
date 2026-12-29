"""Detection metrics in pure Python. Label 1 = hallucinated; a higher score = riskier answer.

A metric that is undefined for the data (for example recall without positives) is None.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence


def risk_score(result: dict) -> float:
    """1 - (supported + 0.5 * unverified) / total claims. An answer without claims has risk 0."""
    verdicts = [c["verdict"] for c in result["claims"]]
    if not verdicts:
        return 0.0
    good = verdicts.count("supported") + 0.5 * verdicts.count("unverified")
    return 1.0 - good / len(verdicts)


def auroc(labels: Sequence[int], scores: Sequence[float]) -> float | None:
    """Chance that a random positive outranks a random negative. A tie counts as half."""
    positives = sum(labels)
    negatives = len(labels) - positives
    if not positives or not negatives:
        return None
    pairs = sorted(zip(scores, labels))
    wins, below, i = 0.0, 0, 0
    while i < len(pairs):
        j = i
        while j < len(pairs) and pairs[j][0] == pairs[i][0]:
            j += 1
        tied_pos = sum(label for _, label in pairs[i:j])
        tied_neg = j - i - tied_pos
        wins += tied_pos * (below + tied_neg / 2)
        below += tied_neg
        i = j
    return wins / (positives * negatives)


def _ratio(a: float, b: float) -> float | None:
    return a / b if b else None


def classification(labels: Sequence[int], scores: Sequence[float], threshold: float = 0.0) -> dict:
    """Counts and rates when every score strictly above the threshold is flagged."""
    pairs = [(label, score > threshold) for label, score in zip(labels, scores, strict=True)]
    tp, fp = pairs.count((1, True)), pairs.count((0, True))
    fn, tn = pairs.count((1, False)), pairs.count((0, False))
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": _ratio(tp, tp + fp),
        "recall": _ratio(tp, tp + fn),
        "f1": _ratio(2 * tp, 2 * tp + fp + fn),
        "fpr": _ratio(fp, fp + tn),
    }


def bootstrap_ci(
    metric: Callable[[list[int], list[float]], float | None],
    labels: Sequence[int],
    scores: Sequence[float],
    groups: Sequence[object] | None = None,
    samples: int = 1000,
    seed: int = 0,
) -> tuple[float, float] | None:
    """95% percentile bootstrap interval, or None when it cannot be computed.

    With `groups`, whole groups are resampled: answers to the same question are not independent,
    and treating them as such makes the interval too narrow.
    """
    members: dict[object, list[int]] = {}
    for i, group in enumerate(groups if groups is not None else range(len(labels))):
        members.setdefault(group, []).append(i)
    units = list(members.values())
    if len(units) < 2:
        return None
    rng = random.Random(seed)
    values = []
    for _ in range(samples):
        picked = [i for unit in rng.choices(units, k=len(units)) for i in unit]
        value = metric([labels[i] for i in picked], [scores[i] for i in picked])
        if value is not None:
            values.append(value)
    if not values:
        return None
    values.sort()
    return values[math.floor(0.025 * (len(values) - 1))], values[
        math.ceil(0.975 * (len(values) - 1))
    ]
