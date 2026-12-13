---
title: Frozen Evaluation Set
pillar: observability-and-evaluation
status: emerging
tags: [evaluation, test-set, leakage, overfitting, reproducibility]
related:
  - Shadow Model Evaluation
  - LLM-as-Judge
  - Prompt Mutation Testing
  - Model Card
example: examples/observability_and_evaluation/frozen_evaluation_set.py
contributors: ["@PrajwalAmte"]
last_updated: "2026-11"
description: Seal an evaluation set before you tune anything, check it shares no records with training data, and enforce a looks budget so a score still means something.
sidebar:
  order: 6
---

## What It Is

An evaluation set that is sealed once: the cases (ids, texts and labels), the decision thresholds and a fingerprint of all of them are recorded together. From then on, changing a threshold, relabelling, adding or removing a case, or scoring the set more often than agreed is an error. A leak check at freeze time refuses cases that also appear in the training data. The name is ours; the problem it addresses is the well-known reuse of test sets.

## The Problem It Solves


A test set stops measuring generalisation as soon as it influences decisions. You look at the failures, fix the rules or the prompt to handle them, retune a threshold, and score again. The number goes up, and some of that gain is just fitting the test set. It gets worse quietly: fixes designed from the failing cases, labels reused as training data, thresholds nudged "just once". The research literature has measured this effect even on large public benchmarks (see below).

Small teams are most exposed, because their eval set is small and the same people build the system and maintain the set. The pressure peaks before a launch or a review, when everyone wants the number to go up. Nobody intends to cheat; each change looks reasonable on its own.

The cost arrives in production. The model that scored best on a reused set is not necessarily the best model, and the reported number overstates how well the system will do on data it has never seen. When the gap shows up, there is no clean measurement left to explain it.

## Example Scenario

*Illustrative scenario: the team, product and details are made up.*

A fintech team builds a classifier that flags suspicious transactions for review, and keeps 400 labelled cases as a test set.

**Without the pattern.** Every week someone looks at the misclassified cases and adjusts a rule or the prompt to catch them. Twice, a borderline label is changed after discussion, both times in the model's favour. The threshold moves from 0.7 to 0.62 "to balance precision and recall". Six months in, the test score has climbed steadily, and the team reports it to the risk committee. In production, the share of genuinely suspicious transactions caught is noticeably lower than the test score said, and nobody can say how much of the gain was real.

**With the pattern.** Before tuning starts, the 400 cases, their labels and the 0.7 threshold are frozen with a fingerprint, and a leak check confirms none appear in the training data. Day-to-day tuning uses a separate development set. The frozen set has a looks budget of one score per release. When someone tries to relabel a case or change the threshold, scoring fails with `TamperedAfterFreeze`. The number reported to the committee is lower, and it matches production.

## How It Works

<pre class="mermaid">
flowchart TD
    B["Build cases from independent sources"] --> L{"Any case matches<br/>a training record?"}
    L -->|"yes"| X["Refuse: leak"]
    L -->|"no"| F["Freeze: fingerprint ids, texts,<br/>labels and thresholds"]
    F --> S["Score request"]
    S --> C{"Fingerprint unchanged?"}
    C -->|"no"| T["Refuse: tampered"]
    C -->|"yes"| K{"Looks left in the<br/>on-disk ledger?"}
    K -->|"no"| N["Refuse: build a new set"]
    K -->|"yes"| R["Score once, record it in the ledger"]
</pre>

1. **Build the set to be independent.** Different records, different entities, different sources from anything used for training or tuning. Prefer labels that don't depend on the system under test.
2. **Check for leaks mechanically.** Normalise each case (lower-case, strip punctuation, collapse spaces) and refuse any that matches a training record. Do this at freeze time, not by eye.
3. **Freeze the decision rules first.** Thresholds, prompts, post-processing: everything that turns a model output into a decision is recorded before scoring.
4. **Fingerprint cases, labels and thresholds together.** Any later change breaks the seal, including quietly relabelling a case the model "got wrong".
5. **Budget the looks.** The default is one. Each score is logged to a ledger on disk, keyed by the seal, so a restart or a new notebook doesn't reset the count. When the budget is spent, build a new set rather than reusing the old one.
6. **Report the number with its context.** Say how the set was built and what it can't tell you.
7. **Retire a spent set.** Keep it as a regression check, but don't quote its score as a fresh result.

## When to Use It

- You make claims about quality that other people rely on: a model card, a release note, a launch decision.
- You iterate on rules, prompts or models against labelled data.
- More than one person tunes things, and "who looked at the test set" is already unclear.

## When NOT to Use It

- **Early exploration.** While you are still learning what the task is, a frozen set is premature. Use a development set freely and freeze later.
- **Tiny sets.** With very few cases a single look has wide error bars; no sealing fixes that. Collect more first.
- **Behaviour that changes with the data.** If the world drifts, a frozen set slowly stops representing it. Pair it with monitoring (see [Embedding Drift Detector](embedding-drift-detector.md)).

## Trade-offs

- **Labelling cost.** Every new frozen set means new labels. Budget for it, and reuse the labelling process rather than the labels.
- **A look is a precious thing.** You must decide in advance what is worth scoring. That is the point, and it is also a discipline some teams find slow.
- **Sealing doesn't make labels right.** If the labels came partly from a model, say so in the report.

## Failure Modes

**Leakage through derived data.** The frozen cases are new, but the rules were designed from failures on an older set that shares records with them. Compare entities and sources, not only ids.

**Thresholds chosen after peeking.** The seal exists to make this visible. Without it, it happens by accident.

**Result quoted as more than it is.** A score on one set, one time, with a given label quality, is evidence, not a guarantee. Report the set size and how labels were produced.

**Looks counted in memory.** Teams forget how many times a set has been scored, and an in-memory counter forgets on every restart. Count in code, persist the count, and keep the ledger somewhere shared.

## Implementation Example

A freeze function that checks for leaks and seals cases, labels and thresholds, a looks ledger kept on disk, and a scoring function that verifies the seal and the budget. The tests cover a leak hidden by different spelling, a threshold changed after freezing, a relabelled case, a removed case, scoring over budget, and a budget that survives a restart.

```bash
cd examples && pytest observability_and_evaluation/test_frozen_evaluation_set.py
```

<!-- example: examples/observability_and_evaluation/frozen_evaluation_set.py -->
```python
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
```
<!-- /example -->

## Tool Landscape

| Tool | Notes |
|---|---|
| DVC, lakeFS, Hugging Face Datasets revisions | Version the evaluation data so a fingerprint means something |
| MLflow, Weights & Biases | Log each scoring run with its parameters |
| Deduplication tools (MinHash, exact normalisation) | Detect overlap between evaluation and training data |

## Related Patterns

- [Shadow Model Evaluation](shadow-model-evaluation.md) tests a change on live traffic; this tests it on sealed labelled data.
- [LLM-as-Judge](llm-as-judge.md) can produce labels, which then need their own provenance note.
- [Prompt Mutation Testing](prompt-mutation-testing.md) checks that tests detect prompt changes; this protects the tests themselves.
- [Model Card](../governance/model-card.md) is where a frozen-set result is reported with its caveats.

## Further Reading

- [Preserving Statistical Validity in Adaptive Data Analysis](https://arxiv.org/abs/1411.2664), Dwork et al., 2014
- [Do ImageNet Classifiers Generalize to ImageNet?](https://arxiv.org/abs/1902.10811), Recht et al., 2019
