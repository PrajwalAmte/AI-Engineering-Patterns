"""Review Backpressure.

An autonomous loop (a bot that opens pull requests, drafts translations,
proposes record fixes) can produce work far faster than people can review it.
Past a point, more output only makes a longer queue: items go stale, conflict
with each other, and get rubber-stamped or ignored.

Backpressure is the slow end of the system telling the fast end to wait. Each
loop has a cap on its open, unreviewed items, and there is a shared cap for the
reviewers it feeds. A loop may only submit while both are below their caps. Once
a cap is hit the loop stays paused until the queue drains below a lower resume
mark, so it doesn't flap on and off at the limit. An oldest item that has sat
unreviewed too long also pauses the loop: a queue nobody is reading is full,
whatever its length. Auto-merged items never count, because nobody has to
review them. A manual kill switch overrides everything and is only lifted by hand.

The counts are reconciled against the real queue (the open PR list, the review
table), so a missed "closed" event can't leave a loop paused, or unpaused, forever.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field


class Backpressure(Exception):
    """The loop asked to submit while it is paused."""


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str


@dataclass
class LoopLimits:
    limit: int  # pause when this many of the loop's items are open
    resume_below: int  # resume only when open items drop to this many or fewer
    max_age_s: float = float("inf")  # pause when the oldest open item is older than this

    def __post_init__(self) -> None:
        if not 0 <= self.resume_below < self.limit:
            raise ValueError("resume_below must be at least 0 and below limit")


@dataclass
class _Item:
    loop: str
    submitted_at: float


@dataclass
class ReviewGate:
    loops: dict[str, LoopLimits]
    shared_limit: int  # open items across all loops that feed the same reviewers
    clock: Callable[[], float] = time.monotonic
    open_items: dict[str, _Item] = field(default_factory=dict)
    paused: dict[str, str] = field(default_factory=dict)  # loop -> why it is paused
    killed: dict[str, str] = field(default_factory=dict)  # loop -> who stopped it and why
    log: list[tuple[str, str, str]] = field(default_factory=list)  # (loop, event, detail)

    def open_count(self, loop: str | None = None) -> int:
        return sum(1 for item in self.open_items.values() if loop is None or item.loop == loop)

    def may_produce(self, loop: str) -> Decision:
        """Ask before generating, not just before submitting: work made while
        paused is wasted tokens, or worse, a pile that floods in on resume."""
        if loop in self.killed:
            return Decision(False, f"stopped by hand: {self.killed[loop]}")
        limits = self.loops[loop]
        mine = self.open_count(loop)

        if loop in self.paused:
            # Hysteresis: once paused, wait for the queue to really drain.
            if mine > limits.resume_below or self.open_count() >= self.shared_limit:
                return Decision(False, self.paused[loop])
            self._event(loop, "resumed", f"{mine} open")
            del self.paused[loop]

        reason = self._pause_reason(loop, limits, mine)
        if reason:
            self.paused[loop] = reason
            self._event(loop, "paused", reason)
            return Decision(False, reason)
        return Decision(True, f"{mine} of {limits.limit} open")

    def submit(self, loop: str, item_id: str) -> None:
        """The loop's only way into the review queue. Enforced here, not left to the loop."""
        decision = self.may_produce(loop)
        if not decision.allowed:
            raise Backpressure(decision.reason)
        if item_id in self.open_items:
            raise ValueError(f"{item_id} is already open")
        self.open_items[item_id] = _Item(loop, self.clock())
        self._event(loop, "submitted", item_id)

    def submit_auto_merged(self, loop: str, item_id: str) -> None:
        """Work that passed every automatic check and merged without a person
        doesn't use review capacity, so it doesn't count toward any cap."""
        self._event(loop, "auto-merged", item_id)

    def resolve(self, item_id: str, outcome: str) -> None:
        """A person merged, rejected or closed the item."""
        item = self.open_items.pop(item_id, None)
        if item is not None:
            self._event(item.loop, outcome, item_id)

    def reconcile(self, actually_open: Iterable[str]) -> list[str]:
        """Sync with the real queue. Items closed without telling us (a person closed
        the PR in the web UI, a webhook was lost) are dropped from the count."""
        actual = set(actually_open)
        gone = [item_id for item_id in self.open_items if item_id not in actual]
        for item_id in gone:
            self.resolve(item_id, "closed outside the loop")
        return gone

    def kill(self, loop: str, why: str) -> None:
        self.killed[loop] = why
        self._event(loop, "killed", why)

    def unkill(self, loop: str) -> None:
        self.killed.pop(loop, None)
        self._event(loop, "unkilled", "")

    def _pause_reason(self, loop: str, limits: LoopLimits, mine: int) -> str | None:
        if mine >= limits.limit:
            return f"{mine} items waiting for review (limit {limits.limit})"
        total = self.open_count()
        if total >= self.shared_limit:
            return f"reviewers have {total} items open across all loops (limit {self.shared_limit})"
        ages = [self.clock() - item.submitted_at for item in self.open_items.values() if item.loop == loop]
        if ages and max(ages) > limits.max_age_s:
            return f"oldest item has waited {max(ages):.0f}s (limit {limits.max_age_s:.0f}s)"
        return None

    def _event(self, loop: str, event: str, detail: str) -> None:
        self.log.append((loop, event, detail))


def throughput(review_capacity: float, auto_merge_ratio: float) -> float:
    """Items shipped per period when people review `review_capacity` items and the
    rest merge automatically: T = C / (1 - A). Raising A, not C, is what scales."""
    if not 0 <= auto_merge_ratio < 1:
        raise ValueError("auto_merge_ratio must be in [0, 1)")
    return review_capacity / (1 - auto_merge_ratio)
