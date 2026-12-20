---
title: Review Backpressure
pillar: loop-engineering
status: emerging
tags: [agents, loops, human-oversight, backpressure, throughput]
related:
  - Loop Termination
  - Human-in-the-Loop
  - Reversible Auto-Decision
  - Maker–Verifier Split
  - Durable LLM Job Queue
example: examples/loop_engineering/review_backpressure.py
contributors: ["@PrajwalAmte"]
last_updated: "2026-12"
description: Cap how much unreviewed work an autonomous loop may have waiting, pause it when the cap or a shared reviewer cap is hit, and resume only after the queue drains, so output never outruns the people checking it.
sidebar:
  order: 7
---

## What It Is

Backpressure, the old control-systems idea where the slow end of a pipeline tells the fast end to wait, applied to agent loops whose output a person reviews. Each loop (a bot that opens pull requests, drafts translations, proposes data fixes) has a limit on how many of its items may be waiting for review. A shared limit covers all loops that feed the same reviewers. A loop may only produce while both are below their limits. Once paused, it resumes only when its queue has drained to a lower mark, so it doesn't flap on and off at the limit. A queue whose oldest item has waited too long also counts as full, and a manual kill switch overrides everything. "Backpressure" is the established term; "Review Backpressure", for this application to human review queues, is this repository's name.

## The Problem It Solves

A loop that runs unattended can produce work much faster than a person can check it. The first week this looks like productivity: twenty pull requests a day instead of three. By the third week the review queue holds hundreds of items. Older items conflict with newer ones and with each other. Reviewers start skimming and approving in seconds, which removes the oversight the queue was supposed to provide. Or they stop opening the queue at all, and the loop keeps adding to a pile nobody reads, spending tokens on work that will be thrown away.

Teams usually meet this as soon as they move from "agent on demand" to "agent on a schedule": nightly dependency bumps, test fixers, translation bots, data-cleaning jobs. [Loop Termination](loop-termination.md) stops one run; nothing stops the next run starting while the last ten are still unreviewed. Ignoring it costs reviewer time, merge conflicts, and the slow slide from "a person checks everything" to "a person approves everything", which is worse than having no review because everyone still believes there is one.

## Example Scenario

*Illustrative scenario: the team, product and details are made up.*

A mobile game studio runs translation loops, one per language, that open pull requests whenever the English strings change. Two translators review them: Maria for French, a contractor for German.

**Without the pattern.** A content update changes 400 strings in one afternoon. The French loop opens 60 pull requests by evening. Maria reviews the first ten carefully, then notices later ones redo strings she has just corrected, because each was generated from the same stale glossary. By Friday 140 are open, several conflict, and she starts approving the short ones unread. A mistranslated purchase button ships.

**With the pattern.** The French loop has a limit of 3 open items and resumes at 1. It opens three pull requests and pauses with "3 items waiting for review". Maria fixes the glossary while reviewing them, and the next items are generated from the corrected glossary. When she spots the glossary problem, she pauses the loop by hand until the fix is merged. The German loop keeps running, but stops when the shared limit for both reviewers is reached.

## How It Works

<pre class="mermaid">
flowchart TD
    A["Loop wants to produce"] --> K{"Killed by hand?"}
    K -->|"yes"| P["Paused (only a person lifts it)"]
    K -->|"no"| W{"Already paused?"}
    W -->|"yes"| D{"Own queue ≤ resume mark<br/>and shared queue below its limit?"}
    D -->|"no"| P2["Stay paused"]
    D -->|"yes"| C
    W -->|"no"| C{"Own queue < limit, shared queue < limit,<br/>oldest item younger than max age?"}
    C -->|"yes"| G["Produce and submit"]
    C -->|"no"| P3["Pause, with the reason"]
    R["Reviewer merges / rejects / closes"] --> Q["Queue shrinks"]
    S["Reconcile with the real queue"] --> Q
</pre>

1. **Ask before producing, not only before submitting.** Work generated while paused is wasted tokens, or a flood when the loop resumes.
2. **One limit per loop and one per reviewer group.** Five loops each under their own limit can still bury the same person.
3. **Pause at the limit, resume at a lower mark.** Hysteresis gives the reviewer a stretch of quiet instead of the loop topping the queue back up after every single merge.
4. **Treat a stale queue as full.** If the oldest item has waited longer than the limit, nobody is reviewing. More items won't help.
5. **Don't count work nobody reviews.** Items that passed every automatic check and merged without a person don't use review capacity. This is also where throughput comes from: the post that names this principle puts it as throughput = review capacity / (1 − auto-merge ratio), so raising the share of safe auto-merges scales output, not reviewing faster.
6. **Reconcile with the source of truth.** Count open items from the real queue (the open PR list, the review table) on a schedule, so a lost webhook can't leave a loop paused forever or let it run past its limit.
7. **Keep a kill switch** that only a person can lift, and log every pause, resume and kill with its reason.

## When to Use It

- Scheduled or event-driven agents whose output waits for a person: pull requests, content drafts, data corrections, outreach drafts.
- Several loops feeding one small group of reviewers.
- Any loop where items go stale or conflict when they wait (code against a moving branch, translations against a changing glossary).

## When NOT to Use It

- **Nothing waits for a person.** If every output is checked automatically and applied, the limit is on downstream systems (CI capacity, rate limits), not on review; use ordinary queue limits there.
- **On-demand agents** that run once when a person asks and wait for that person anyway. The person is already the backpressure.
- **Output that is cheap to drop.** If unreviewed items can simply expire unread with no cost, a time-to-live on items may be enough.

## Trade-offs

- **Idle loops.** A paused loop does nothing, even when it has useful work. That is the point, but it means the limit sets your maximum output, and a reviewer's holiday stops the loop. Plan cover, or raise the auto-merge share.
- **Choosing the numbers.** Limits too low and the loop is mostly paused; too high and the queue is a backlog again. Start small (a few items per loop), and tune from how long items actually wait.
- **Priority inside the limit.** With only three slots, the loop must pick which three items to produce. Without a priority order it produces whatever came first, not what matters most.
- **One more piece of state** to keep correct. The reconcile step is not optional, and it needs read access to the real queue.

## Failure Modes

**Counter drift.** The gate counts items itself and misses closes made in the web UI. The loop stays paused for days with an empty queue, or never pauses because closes were double-counted. Reconcile against the real queue on a schedule.

**Limits on the wrong unit.** One "item" is a one-line fix in one loop and a 2,000-line refactor in another. A count limit then lets the big loop bury the reviewer. Cap by estimated review effort (lines changed, strings touched), not only by count, for loops whose items vary widely.

**Rubber-stamping inside the limit.** A low limit keeps the queue short, but if items are approved in seconds the queue is short for the wrong reason. Track rejection rates and time-to-review per loop; a rejection rate near zero with very fast reviews is a warning, not a success.

**Auto-merge widened to beat the limit.** Under pressure to raise output, someone marks more kinds of change as safe to auto-merge. Changes to what may auto-merge need the same review as code changes.

**Paused loop keeps spending.** The loop checks the gate only at submit time and still runs its expensive generation steps. Check before producing.

## Implementation Example

A gate with per-loop and shared limits, a resume mark, a maximum age for the oldest item, auto-merged items that don't count, reconciliation against the real queue, a kill switch, and the throughput formula. The tests cover refusal at the limit, no flapping before the resume mark, the shared reviewer limit, a stale queue, reconciliation after closes the gate never heard about, and the kill switch.

```bash
cd examples && pytest loop_engineering/test_review_backpressure.py
```

<!-- example: examples/loop_engineering/review_backpressure.py -->
```python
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
```
<!-- /example -->

## Tool Landscape

| Tool | Notes |
|---|---|
| Dependabot, Renovate | `open-pull-requests-limit` (Dependabot) and `prConcurrentLimit` (Renovate) cap a bot's open pull requests: the same idea for dependency bots |
| GitHub / GitLab merge queues | Control what merges and when; pair with a cap on what is opened |
| Temporal, Inngest, Celery | Concurrency limits and pausable schedules for the loop itself |
| Label Studio, Argilla, in-house review tables | The review queue to count from and reconcile against |

## Related Patterns

- [Loop Termination](loop-termination.md) stops a single run. This pattern decides whether the next run may start producing.
- [Human-in-the-Loop](../governance/human-in-the-loop.md) puts a person on individual actions. This pattern protects that person's capacity.
- [Reversible Auto-Decision](../governance/reversible-auto-decision.md) is how the auto-merge share grows safely.
- [Maker–Verifier Split](maker-verifier-split.md) catches bad work before it reaches the human queue, so reviewers see fewer, better items.
- [Durable LLM Job Queue](../reliability/durable-llm-job-queue.md) runs the work. This pattern limits how much finished work waits for people.

## Further Reading

- [Principles of Loop Engineering](https://jonathannen.com/principles-of-loop-engineering/), Jon Williams. Backpressure as the first principle for loops that open pull requests, with the throughput formula.
- [The Reactive Manifesto glossary: Back-Pressure](https://www.reactivemanifesto.org/glossary), the general definition from stream processing.
- [Configuration options for Dependabot: open-pull-requests-limit](https://docs.github.com/en/code-security/dependabot/working-with-dependabot/dependabot-options-reference), a production example of capping a bot's open PRs.
