"""Reversible Auto-Decision.

Decide the clear cases automatically and send only the doubtful middle to a
person. Every automatic decision is written to a ledger with the rule that made
it, can be undone in one call, and once undone is never decided automatically
again. Two reads of the same case that disagree go to a person.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import count


@dataclass
class Decision:
    id: int
    case: str
    outcome: str  # "accept" | "reject"
    rule: str
    score: float
    undone: bool = False


@dataclass
class Outcome:
    action: str  # "accept" | "reject" | "review"
    reason: str
    decision: Decision | None = None


@dataclass
class AutoDecider:
    accept_at: float = 0.9
    reject_at: float = 0.1
    max_disagreement: float = 0.2
    apply: Callable[[str, str], None] = lambda case, outcome: None
    revert: Callable[[str, str], None] = lambda case, outcome: None
    ledger: dict[int, Decision] = field(default_factory=dict)
    vetoed: set[str] = field(default_factory=set)
    _ids: count = field(default_factory=lambda: count(1))

    def decide(self, case: str, scores: list[float]) -> Outcome:
        """`scores` is one or more independent reads of the same case (probability it is a match)."""
        if not scores:
            return Outcome("review", "no scores to decide on")
        if case in self.vetoed:
            return Outcome("review", "a person undid an automatic decision on this case")
        if max(scores) - min(scores) > self.max_disagreement:
            return Outcome("review", "the reads disagree with each other")
        score = sum(scores) / len(scores)
        if score >= self.accept_at:
            return self._record(case, "accept", "score >= accept_at", score)
        if score <= self.reject_at:
            return self._record(case, "reject", "score <= reject_at", score)
        return Outcome("review", "score is between the thresholds")

    def _record(self, case: str, outcome: str, rule: str, score: float) -> Outcome:
        # Apply first: if it fails, nothing is recorded, so the ledger never holds
        # a decision that didn't happen (and undo never reverts one).
        self.apply(case, outcome)
        d = Decision(next(self._ids), case, outcome, rule, score)
        self.ledger[d.id] = d
        return Outcome(outcome, rule, d)

    def undo(self, decision_id: int) -> None:
        d = self.ledger[decision_id]
        if d.undone:
            return
        self.revert(d.case, d.outcome)
        d.undone = True
        self.vetoed.add(d.case)  # the reason a person undid it is unknown, so do not repeat it
