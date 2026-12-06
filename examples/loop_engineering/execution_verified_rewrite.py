"""Execution-Verified Rewrite.

Let a model propose a better version of something you can run (a SQL query,
a function, a prompt with a test set) and accept a candidate only when two
measurements say so:

1. Equivalence: it produces the same output as the original on the same
   input. "Looks right" and "the model says it's equivalent" don't count.
2. Improvement: it is measurably better (faster, cheaper) than the current
   best, by more than measurement noise.

Every attempt, including the wrong and failing ones, goes back to the model
as history, so the next proposal can learn from them. The loop stops when the
budget is spent. If nothing verified wins, the original stands.
"""

from __future__ import annotations

import hashlib
import statistics
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class Attempt:
    candidate: str
    verdict: str  # "error" | "different result" | "not faster" | "improved"
    cost: float | None = None
    detail: str = ""


@dataclass
class Outcome:
    best: str
    baseline_cost: float
    best_cost: float
    attempts: list[Attempt] = field(default_factory=list)

    @property
    def speedup(self) -> float:
        return self.baseline_cost / self.best_cost if self.best_cost else 1.0


def fingerprint(rows: list[tuple], ordered: bool) -> str:
    """Hash of the output. Unordered by default: SQL without ORDER BY may return rows in any order."""
    canonical = rows if ordered else sorted(rows, key=repr)
    return hashlib.sha256(repr(canonical).encode()).hexdigest()


def optimize(
    original: str,
    execute: Callable[[str], list[tuple]],  # runs a candidate on the test input
    cost: Callable[[str], float],  # one measurement (ms, tokens, dollars); noisy is fine
    propose: Callable[[str, list[Attempt]], str],  # the model: (original, history) -> candidate
    budget: int = 5,
    repeats: int = 3,
    min_gain: float = 0.10,  # require 10% better than the current best, to beat noise
    ordered: bool = False,
) -> Outcome:
    def measure(q: str) -> float:
        return statistics.median(cost(q) for _ in range(repeats))

    expected = fingerprint(execute(original), ordered)
    baseline = measure(original)
    outcome = Outcome(original, baseline, baseline)

    for _ in range(budget):
        candidate = propose(original, outcome.attempts)
        try:
            same = fingerprint(execute(candidate), ordered) == expected
        except Exception as exc:  # a candidate that doesn't run is information, not a crash
            outcome.attempts.append(Attempt(candidate, "error", detail=str(exc)))
            continue
        if not same:
            outcome.attempts.append(Attempt(candidate, "different result", detail="output differs from the original"))
            continue
        c = measure(candidate)
        if c < outcome.best_cost * (1 - min_gain):
            outcome.best, outcome.best_cost = candidate, c
            outcome.attempts.append(Attempt(candidate, "improved", c))
        else:
            outcome.attempts.append(Attempt(candidate, "not faster", c, f"{c:.1f} vs best {outcome.best_cost:.1f}"))
    return outcome


def history_for_prompt(attempts: list[Attempt]) -> str:
    """What the model sees next round: what failed and why, not just what worked."""
    return "\n".join(
        f"#{i}: {a.verdict}" + (f" ({a.detail})" if a.detail else "") + f"\n{a.candidate}"
        for i, a in enumerate(attempts, start=1)
    )
