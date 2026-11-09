"""Frozen Evaluation Set.

A test set is only a test while nobody has tuned against it. Freeze it once:
record the cases (ids, texts and labels), the decision thresholds and a
fingerprint of all of them. Then score it with a looks budget kept on disk.
Relabelling a case or changing a threshold after the freeze, reusing a training
record, or looking more often than budgeted all fail loudly.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


def fingerprint(cases: dict[str, tuple[str, bool]], thresholds: dict[str, float]) -> str:
    # Texts and labels are sealed too: quietly relabelling the cases the model
    # got "wrong" is the most common way a test set gets tuned against.
    blob = json.dumps(
        {"cases": sorted([i, text, label] for i, (text, label) in cases.items()), "thresholds": thresholds},
        sort_keys=True,
    )
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def key(text: str) -> str:
    """Normalised form used to spot the same record under different spellings."""
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


class Leak(Exception):
    """A frozen case shares a record with the training data."""


class TamperedAfterFreeze(Exception):
    """Cases or thresholds differ from what was frozen."""


class LooksBudgetSpent(Exception):
    """The frozen set has been scored as many times as was agreed."""


@dataclass
class Frozen:
    cases: dict[str, tuple[str, bool]]  # id -> (text, expected label)
    thresholds: dict[str, float]
    sealed: str
    max_looks: int = 1


class LooksLedger:
    """Every scoring run, stored on disk and keyed by the seal.

    An in-memory counter resets with every restart or new notebook, which is
    exactly when people re-score. Keep this file somewhere shared and versioned.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def _load(self) -> dict[str, list[dict[str, float]]]:
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    def history(self, seal: str) -> list[dict[str, float]]:
        return self._load().get(seal, [])

    def record(self, seal: str, result: dict[str, float]) -> None:
        data = self._load()
        data.setdefault(seal, []).append(result)
        self.path.write_text(json.dumps(data, indent=2))


def freeze(cases: dict[str, tuple[str, bool]], thresholds: dict[str, float],
           training_texts: list[str], max_looks: int = 1) -> Frozen:
    seen = {key(t) for t in training_texts}
    leaked = sorted(i for i, (text, _) in cases.items() if key(text) in seen)
    if leaked:
        raise Leak(f"{len(leaked)} frozen case(s) also appear in the training data: {leaked[:5]}")
    return Frozen(dict(cases), dict(thresholds), fingerprint(cases, thresholds), max_looks)


def score(frozen: Frozen, predict: Callable[[str], float], ledger: LooksLedger) -> dict[str, float]:
    if fingerprint(frozen.cases, frozen.thresholds) != frozen.sealed:
        raise TamperedAfterFreeze("cases, labels or thresholds changed after the freeze")
    looks = len(ledger.history(frozen.sealed))
    if looks >= frozen.max_looks:
        raise LooksBudgetSpent(f"already scored {looks} time(s); build a new set instead of re-using this one")
    cut = frozen.thresholds["match"]
    tp = fp = fn = tn = 0
    for text, expected in frozen.cases.values():
        said = predict(text) >= cut
        tp += said and expected
        fp += said and not expected
        fn += (not said) and expected
        tn += (not said) and not expected
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    result = {"precision": precision, "recall": recall, "f1": f1, "n": float(len(frozen.cases))}
    ledger.record(frozen.sealed, result)
    return result
