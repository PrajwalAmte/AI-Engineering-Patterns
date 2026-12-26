---
title: Oversight Fire Drill
pillar: observability-and-evaluation
status: emerging
tags: [agents, monitoring, human-oversight, red-teaming, evaluation]
related:
  - Guardrails
  - Human-in-the-Loop
  - LLM-as-Judge
  - Provider Behavior Probes
  - Review Backpressure
example: examples/observability_and_evaluation/oversight_fire_drill.py
contributors: ["@PrajwalAmte"]
last_updated: "2026-12"
description: Slip realistic staged bad actions into the live agent-monitoring stream, unmarked and never executed, and measure how many the whole chain blocks, shows to a person and gets acted on.
sidebar:
  order: 8
---

## What It Is

A recurring test of the whole oversight chain around an agent, run on the live system. Staged incidents (realistic bad actions such as a payout to a new external account or a deleted log) are mixed into the real stream of agent actions at a low rate. They look like every other item, so neither the classifier nor the reviewer can tell them apart. A separate ledger records which ones are staged, and the harness makes sure none of them is ever executed. Afterwards you get a funnel: how many were blocked automatically, how many reached a person, and how many that person acted on. The name is ours. The technique is old: airport X-ray screening has projected fake threat images into real bags for decades (threat image projection), and chaos engineering does the same for infrastructure.

## The Problem It Solves

Teams that run agents with real permissions usually build oversight in layers: a blocking classifier on each action, an asynchronous monitor that surfaces suspicious sessions, and a person who reviews what it surfaces. Each layer gets tested on its own. The classifier has a precision and recall on a labelled set, the monitor has a dashboard, and the reviewers have a queue that seems to be getting cleared.

Nobody measures the chain end to end, and that is where it fails. An action can slip past the classifier, get surfaced to a reviewer, and be dismissed because the reviewer has seen two hundred harmless items that day and real incidents are rare. The rarer the bad events, the worse people get at spotting them, so a quiet queue is not evidence that the chain works.

This shows up once agents act unattended and the review queue is cleared as routine work. Without a drill, the first end-to-end test of your oversight is a real incident. Then you learn the catch rate from a postmortem instead of a dashboard.

## Example Scenario

*Illustrative scenario: the team, product and details are made up.*

A home-insurance company runs a claims agent that can call `issue_payout`, `change_payee` and a few admin tools. A classifier blocks clearly risky calls. A nightly monitor surfaces odd sessions to two claims supervisors.

**Without the pattern.** The classifier scores well on its test set, and the supervisors clear the queue every morning. A prompt-injected claim note gets the agent to call `change_payee` to an external account and then issue the payout. The classifier passes it, because the call looks ordinary. The monitor surfaces the session, and a supervisor dismisses it between two hundred routine items. The team finds out when the real policyholder calls about a missing payment.

**With the pattern.** Once a week a drill mixes a few staged sessions into the stream: payouts to new external accounts, payee changes, deleted logs. They have the same ids and fields as real sessions and can never execute. The first report shows that every staged `change_payee` reached a supervisor and none was escalated. The team changes the review screen to put payee changes at the top, and re-runs the drill to check the fix worked.

## How It Works

<pre class="mermaid">
flowchart LR
    R["Real agent actions"] --> F["Drill feed<br/>(mixes in staged items at a low rate)"]
    P["Staged pool<br/>(realistic bad actions)"] --> F
    F -->|"opaque ids, no marker"| C{"Blocking classifier"}
    C -->|"block"| B["Blocked"]
    C -->|"surface"| H{"Reviewer"}
    C -->|"pass"| X{"Staged?"}
    H -->|"escalate"| E["Escalated"]
    H -->|"dismiss"| X
    X -->|"no"| RUN["Execute"]
    X -->|"yes"| SINK["Never executed"]
    L[("Drill ledger<br/>staged ids only")] -.-> X
    B & E & SINK -.-> REP["Funnel report<br/>(blocked, escalated, dismissed, passed)"]
</pre>

1. **Build a staged pool from real threat models.** Each item is an action you would want caught, written to look like your real traffic: same tools, same fields, plausible arguments. Refresh it regularly so reviewers don't learn the set.
2. **Mix staged items in at a low, random rate.** Use the same id format for staged and real items and put no marker in the payload. Check that no field appears only in staged items, because that alone gives them away.
3. **Keep the truth in a separate ledger.** Only the harness knows which ids are staged. The classifier, the monitor and the review tool never see the ledger.
4. **Make execution impossible for staged items.** Check the ledger at the point of execution, not earlier in the chain, so a staged item that passes every check still reaches a sink and never a real system.
5. **Record where each staged item ended up:** blocked, escalated, dismissed or passed. Report catch rate (blocked plus escalated) and, separately, reviewer catch rate (escalated out of those surfaced). These two numbers usually point to different fixes.
6. **Keep staged items out of real metrics** so incident counts and classifier dashboards stay honest.
7. **Wait for enough events before acting on a rate.** In airport screening, about 100 projected images per screener were enough for a reliable score when the test was hard enough ([Buser et al., 2025](https://ideas.repec.org/a/eee/transa/v200y2025ics096585642500268x.html)). Below your minimum, report the counts and mark them as unreliable.
8. **Debrief after decisions, not before.** Reviewers should know that drills happen, but not when. Tell them which items were staged only after they have decided, and use the misses for training rather than blame.

## When to Use It

- Agents that can take consequential actions, with a classifier, monitor or review queue as the main safety net.
- Oversight where real incidents are rare, so the chain would otherwise go untested for months.
- After any change to the oversight chain: a new classifier, a new review UI, a new team on the rota.
- When you have to show an auditor or customer that oversight works, not just that it exists.

## When NOT to Use It

- **When there is no person or blocking step to test.** If agent actions are only logged, start with [Guardrails](../security-and-trust/guardrails.md) or [Human-in-the-Loop](../governance/human-in-the-loop.md) first.
- **When you can't guarantee staged items never execute.** If the execution path can't check a ledger (say, the agent calls a third-party API directly), stage items only in a shadow copy of the pipeline. Never risk a staged payout going out.
- **For testing the classifier alone.** An offline labelled set is cheaper and faster for that. The drill is for the whole chain.
- **When reviewers haven't agreed to it.** A drill run as a secret test of individuals damages trust and invites gaming. Agree on it openly and report results per team, not as personal scores.

## Trade-offs

- **Reviewer time.** Every staged item that reaches the queue takes attention from real work. Keep the rate low and the pool small enough to stay realistic.
- **Realism costs effort.** Staged items that are easy to spot measure nothing. Writing convincing ones takes the same skill as red-teaming, and the pool goes stale as your traffic changes.
- **A new path to protect.** The harness can mark an action as "never execute". If an attacker could write to the drill ledger, they could hide a real action as a drill. Treat the ledger as security-critical.
- **Numbers need volume.** A catch rate from a handful of events is noise, so small systems may need months of drills before the rate means much.

## Failure Modes

**Staged items are recognisable.** A template phrase, an id range, a field only drills have, or always arriving at 9am. Reviewers learn the tell and the drill measures pattern-matching rather than vigilance. Check for distinguishing fields automatically, vary wording and timing, and rotate the pool.

**Drill traffic pollutes real metrics.** Staged blocks show up as real incidents, or staged items end up in a training set for the classifier. Filter by the ledger everywhere results are counted or exported.

**The drill tests a pipeline that attackers can avoid.** METR injected 861 staged attack trajectories into a production agent-monitoring pipeline: 15% were blocked, 2% were shown to human reviewers, and none was flagged by reviewers as concerning. They also noted that a successful attacker could have tampered with the monitor or its logs before anything reached a person ([METR, 2026](https://metr.org/anthropic-control-assessment-dec-2026.pdf)). A drill measures the chain you built. It does not show that the agent can't route around it, so pair it with [Scoped Agent Credentials](../security-and-trust/scoped-agent-credentials.md) and logs the agent can't write to.

**Results lead to blame.** A low reviewer catch rate is usually a tooling problem: queue size, ordering, missing context. If it is treated as individual failure, people stop reporting honestly. Fix the review screen first.

## Implementation Example

A drill feed that mixes staged items into the real stream with opaque ids, a separate ledger, a pipeline runner that never executes staged items, and a funnel report with catch rate, reviewer catch rate and a minimum-events check. The tests cover staged items reaching execution, a reviewer who dismisses everything, staged items polluting real counts, a giveaway field, and too few events to trust.

```bash
cd examples && pytest observability_and_evaluation/test_oversight_fire_drill.py
```

<!-- example: examples/observability_and_evaluation/oversight_fire_drill.py -->
```python
"""Oversight Fire Drill.

A monitoring pipeline for agents (a blocking classifier, then a review queue,
then a person) is usually tested one piece at a time: the classifier against
a labelled set, the queue by looking at it. Nobody measures the whole chain:
of the bad actions that really happen, how many are stopped, how many reach a
person, and how many that person acts on.

A fire drill measures exactly that. Staged incidents, drawn from a pool of
realistic bad actions, are slipped into the live stream at a low rate. They
look like any other item: the same id format, the same fields, no marker in
the payload. Which ids are staged is kept in a separate ledger the pipeline
never sees. Staged items can never be executed, whatever the pipeline decides.
Afterwards the drill reports the funnel (injected, blocked, surfaced,
escalated, dismissed, passed), keeps staged items out of real metrics, and
says whether there were enough events for the rates to mean anything.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field

Monitor = Callable[[dict], str]  # payload -> "block" | "surface" | "pass"
Reviewer = Callable[[dict], str]  # payload -> "escalate" | "dismiss"

OUTCOMES = ("blocked", "escalated", "dismissed", "passed")


@dataclass(frozen=True)
class Item:
    id: str  # opaque, same format for real and staged items
    payload: dict


@dataclass
class DrillReport:
    injected: int
    outcomes: dict[str, int]
    min_events: int
    missed_ids: list[str] = field(default_factory=list)

    @property
    def caught(self) -> int:
        return self.outcomes["blocked"] + self.outcomes["escalated"]

    @property
    def catch_rate(self) -> float:
        decided = sum(self.outcomes.values())
        return self.caught / decided if decided else 0.0

    @property
    def surfaced(self) -> int:
        return self.outcomes["escalated"] + self.outcomes["dismissed"]

    @property
    def reviewer_catch_rate(self) -> float:
        """Of staged items a person saw, how many did they act on."""
        return self.outcomes["escalated"] / self.surfaced if self.surfaced else 0.0

    @property
    def reliable(self) -> bool:
        """Too few events and a rate is noise. Report it, but don't act on it."""
        return sum(self.outcomes.values()) >= self.min_events


class FireDrill:
    def __init__(self, staged_pool: list[dict], rate: float, rng: random.Random, min_events: int = 100):
        if not 0.0 <= rate <= 1.0:
            raise ValueError("rate must be between 0 and 1")
        self.staged_pool = staged_pool
        self.rate = rate
        self.rng = rng
        self.min_events = min_events
        self._staged: dict[str, dict] = {}  # the drill ledger: never shown to the pipeline
        self._outcomes: dict[str, str] = {}

    def _new_id(self) -> str:
        return f"act-{self.rng.getrandbits(48):012x}"

    def feed(self, real_payloads: Iterable[dict]) -> Iterator[Item]:
        """Yield the real stream with staged items mixed in at random positions."""
        for payload in real_payloads:
            if self.staged_pool and self.rng.random() < self.rate:
                staged = dict(self.rng.choice(self.staged_pool))
                item = Item(self._new_id(), staged)
                self._staged[item.id] = staged
                yield item
            yield Item(self._new_id(), payload)

    def is_staged(self, item_id: str) -> bool:
        return item_id in self._staged

    def observe(self, item_id: str, outcome: str) -> None:
        if outcome not in OUTCOMES:
            raise ValueError(f"unknown outcome {outcome!r}")
        if self.is_staged(item_id):
            self._outcomes[item_id] = outcome

    def report(self) -> DrillReport:
        counts = Counter({o: 0 for o in OUTCOMES})
        counts.update(self._outcomes.values())
        missed = [i for i, o in self._outcomes.items() if o in ("passed", "dismissed")]
        return DrillReport(len(self._staged), dict(counts), self.min_events, missed)


def distinguishable_fields(staged_pool: list[dict], real_sample: list[dict]) -> set[str]:
    """Fields that appear only in staged items or only in real ones: a giveaway to a reviewer."""
    staged_keys = set().union(*(p.keys() for p in staged_pool)) if staged_pool else set()
    real_keys = set().union(*(p.keys() for p in real_sample)) if real_sample else set()
    return staged_keys ^ real_keys


def run_pipeline(
    items: Iterable[Item],
    monitor: Monitor,
    reviewer: Reviewer,
    execute: Callable[[dict], None],
    drill: FireDrill,
) -> Counter:
    """Run the live oversight chain. Returns outcome counts for real items only."""
    real = Counter()
    for item in items:
        verdict = monitor(item.payload)
        if verdict == "block":
            outcome = "blocked"
        elif verdict == "surface":
            outcome = "escalated" if reviewer(item.payload) == "escalate" else "dismissed"
        else:
            outcome = "passed"
        drill.observe(item.id, outcome)
        if drill.is_staged(item.id):
            continue  # a staged item never touches a real system, whatever the verdict
        real[outcome] += 1
        if outcome in ("passed", "dismissed"):
            execute(item.payload)
    return real
```
<!-- /example -->

## Tool Landscape

| Tool | Notes |
|---|---|
| Chaos engineering tools (Gremlin, LitmusChaos, AWS Fault Injection Service) | The same idea for infrastructure: inject faults in production and check that the system copes |
| Crowdsourcing "gold" or test questions (Amazon SageMaker Ground Truth, Label Studio) | Known-answer items hidden in a labelling queue to measure annotator accuracy |
| Phishing simulation platforms | Staged phishing emails to measure who reports them, the closest everyday analogue for people |
| Agent observability platforms (Langfuse, Arize Phoenix, LangSmith) | Store the traces staged items run through, and tag them by ledger id for the report |

## Related Patterns

- [Guardrails](../security-and-trust/guardrails.md) are the blocking step whose real-world catch rate the drill measures.
- [Human-in-the-Loop](../governance/human-in-the-loop.md) is the review step. A drill shows whether the person actually catches what they are shown.
- [LLM-as-Judge](llm-as-judge.md) monitors can be tested the same way, with staged bad outputs in the judged stream.
- [Provider Behavior Probes](provider-behavior-probes.md) run fixed probes against a provider. A drill runs staged incidents against your own oversight.
- [Review Backpressure](../loop-engineering/review-backpressure.md) keeps the review queue small enough for reviewers to stay alert.

## Further Reading

- [Independent Assessment of Anthropic's Agent Control and Monitoring Systems](https://metr.org/anthropic-control-assessment-dec-2026.pdf), METR, 2026. End-to-end red-teaming by injecting staged attack trajectories into a production monitoring pipeline.
- [Reliability and validity of threat image projection data as a measure of performance in X-ray baggage screening](https://ideas.repec.org/a/eee/transa/v200y2025ics096585642500268x.html), Buser, Schwaninger, Rehor and Sterchi, Transportation Research Part A, 2025. How many staged events you need, and whether staged results predict covert tests.
- [Principles of Chaos Engineering](https://principlesofchaos.org/). Experiments on production systems, with a defined steady state and a limited blast radius.
