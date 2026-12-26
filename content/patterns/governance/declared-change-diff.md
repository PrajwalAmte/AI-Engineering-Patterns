---
title: Declared-Change Diff
pillar: governance
status: emerging
tags: [agents, data-integrity, audit, diff, human-oversight]
related:
  - Suggest–Edit–Commit
  - Maker–Verifier Split
  - Dataset Provenance Manifest
  - Human-in-the-Loop
  - Data Contract
example: examples/governance/declared_change_diff.py
contributors: ["@PrajwalAmte"]
last_updated: "2026-12"
description: Make an agent that edits data declare every change it intends, compute the real diff yourself against a pristine copy, and block the result if anything changed that wasn't declared.
sidebar:
  order: 6
---

## What It Is

A check for agents that modify data or files. Before the result is accepted, the agent has to list each change it made: which record, whether it was inserted, deleted or updated, which fields, and why. The system keeps an untouched copy of the input that the agent can't write to, computes the actual diff itself, and compares the two. A change that happened but wasn't declared blocks the result. So does a declared change that didn't happen. Changes to fields you mark as protected wait for a person even when declared. The name is ours. The idea is the plan-then-apply discipline of tools like `terraform plan`, applied to an agent's edits after the fact.

## The Problem It Solves

Agents are increasingly asked to edit data directly: clean a CSV, normalise a manifest, fix a batch of records, prepare a fine-tuning set. They report what they did in a summary written by the same model that made the edits. That summary is a description, not a record. It can leave out a row that was dropped because it looked odd, a field that was shortened, or a value that was quietly "corrected".

Small datasets get checked by eye. The trouble starts when the output is too large to read and close enough to the input to look right: same columns, roughly the same row count, sensible values. Silent changes then flow into reports, shipping systems or training runs, and show up weeks later as a wrong number or a weaker model, with no record of when the data changed or why.

Refusals are easy to handle because you can see them. An edit nobody declared is much harder to catch, and asking the model to "be transparent" in the prompt doesn't make the summary complete.

## Example Scenario

*Illustrative scenario: the team, product and details are made up.*

A freight forwarder uses an agent to clean shipment manifests before they go to carriers: normalise weight units, merge duplicate lines, fix obvious typos.

**Without the pattern.** The agent's summary says it normalised weights and merged one duplicate. It also dropped the line for lithium batteries, perhaps because the description looked malformed, and blanked a hazmat class it took for a typo. The cleaned manifest has the right columns and nearly the right row count, so it goes to the carrier. The missing dangerous-goods declaration is found at the port.

**With the pattern.** The agent returns the cleaned manifest and a list of declared changes: two weight updates and one duplicate removed, each with a reason. The system diffs the result against its own copy of the original and finds a deleted line and an edited `hazmat_class` that weren't on the list. The result is blocked and the original manifest is kept. A coordinator sees exactly which two changes were undeclared, before anything leaves the building.

## How It Works

<pre class="mermaid">
flowchart TD
    I["Input data"] --> S["Snapshot: deep copy + hash<br/>(agent can't write to it)"]
    I --> A["Agent edits"]
    A --> O["Output data"]
    A --> D["Declared changes<br/>(op, id, fields, reason)"]
    S --> V{"Snapshot hash<br/>still matches?"}
    V -->|"no"| T["Block: tampered baseline"]
    V -->|"yes"| X["Compute actual diff<br/>(by key, field by field)"]
    O --> X
    X --> C{"Compare with declared"}
    D --> C
    C -->|"undeclared, phantom,<br/>duplicate key or no reason"| B["Block, keep input,<br/>show the discrepancies"]
    C -->|"clean, touches protected field"| H["Hold for a person"]
    C -->|"clean"| OK["Apply output"]
</pre>

1. **Snapshot before the agent starts.** Deep-copy the input and record its hash. Store it where the agent's tools can't write, so the baseline can't be "fixed" to match the output.
2. **Require a declaration with every result.** Each entry names the operation (insert, delete, update), the record key, the fields for an update, and a reason. Reject entries with no reason. The reason is what a reviewer reads later.
3. **Compute the real diff yourself.** Index both sides by a stable key so reordering is not a change, and compare field by field. Never use the agent's own diff.
4. **Reconcile in both directions.** Undeclared changes (in the diff, not in the declaration) and phantom changes (declared, not in the diff) are both failures. A declared update that touched more fields than it listed counts as undeclared for the extra fields.
5. **Guard protected fields.** Some fields are too important to change on the agent's word alone, such as hazard classes, amounts or consent flags. Changes to them, and deletions of rows that hold a value in them, wait for a person even when properly declared.
6. **Block rather than repair.** A failed reconciliation keeps the original data and shows the discrepancies. Don't ask the same agent to "fix the declaration", because that turns the check into a formality.

## When to Use It

- Agents that edit structured data in place: spreadsheets, manifests, CRM records, configuration, fine-tuning sets.
- Outputs too large to review row by row but similar enough to the input that a silent change would look plausible.
- Data that is hard to rebuild if damaged, such as hand-labelled examples, records of decisions, or regulated filings.
- Any pipeline where "what changed, and who decided it" will be asked later.

## When NOT to Use It

- **Generation from scratch.** If the agent writes a new document rather than editing an existing one, there is no baseline to diff against. Use [Suggest–Edit–Commit](suggest-edit-commit.md) or [Maker–Verifier Split](../loop-engineering/maker-verifier-split.md).
- **Bulk transforms you can express as code.** If the change is "convert every weight to kg", have the agent write the transform, review that, and run it deterministically. A declaration for each of a million rows adds nothing.
- **Unstructured text with no stable key.** Prose rewrites don't diff cleanly by record. A text diff for a person to read is more useful there.
- **Throwaway or scratch data,** where a silent change costs nothing.

## Trade-offs

- **The agent does more work.** Declaring every change costs output tokens and sometimes an extra step, and the declaration format has to be enforced with a schema.
- **A stable key is required.** Without a record ID the diff has to guess which rows correspond, and guesses produce false alarms.
- **Strictness causes friction.** Blocking on any undeclared change means trivial ones (trailing whitespace, a normalised date format) fail too, until you decide which normalisations count as changes. Decide that explicitly rather than loosening the check.
- **Protected fields need an owner.** Someone has to choose which fields are guarded and answer the approval requests. Too many guarded fields and the hold queue fills up.

## Failure Modes

**The agent can reach the baseline.** If the snapshot lives in a file the agent's tools can edit, the agent can make the baseline match its output and the diff comes out clean. Keep the snapshot outside the agent's reach and verify its hash before every reconciliation.

**Changes outside the diffed fields.** The diff only covers what you compare. An agent that changes a file you didn't snapshot, or a column you excluded, goes unnoticed. Snapshot everything the agent's tools can write to, not just the file you asked about.

**Declarations padded to match.** An agent that knows the check can declare "update all fields of every row, reason: cleanup". The reconciliation passes, and the declaration tells you nothing. Flag declarations that are too broad (most rows or most fields), and review reasons by sampling.

**Equivalence mistakes.** `"40kg"` and `"40 kg"`, `1.0` and `1`, or `None` and `""` may or may not be the same thing to you. Settle normalisation rules before the diff, or every run fails on noise and people learn to override it.

## Implementation Example

A snapshot with a deep copy and hash, a field-level diff keyed by record ID, reconciliation that reports undeclared, phantom and protected-field changes, and an apply step that keeps the input on any failure. The tests cover a silently dropped row, a silent edit hidden among declared ones, a declared change that never happened, protected fields, missing reasons, duplicate keys, reordering, and a tampered baseline.

```bash
cd examples && pytest governance/test_declared_change_diff.py
```

<!-- example: examples/governance/declared_change_diff.py -->
```python
"""Declared-Change Diff.

When an agent edits data for you (cleans a CSV, normalises a manifest, fixes
records), it tells you what it did. That account is a summary written by the
same model that made the edits, so it can leave things out: a row dropped
because it looked odd, a field shortened, a value "corrected". Reading the
summary doesn't catch that. Reading every row doesn't scale.

Here the agent must declare each change it intends (insert, delete or update,
with the fields and a reason). The system keeps a pristine snapshot of the
input outside the agent's reach, computes the real diff itself, and compares
the two. Any change the agent made but didn't declare blocks the result.
So does a declared change that didn't happen, a duplicate key, a declaration
without a reason, or a tampered snapshot. Changes to protected fields are held
for a person even when declared. Only a clean reconciliation is applied.
"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field


class UndeclaredChange(Exception):
    """The output differs from the input in ways the agent did not declare."""


class SnapshotTampered(Exception):
    """The input snapshot changed after it was handed over."""


def _fingerprint(rows: list[dict]) -> str:
    canonical = json.dumps(sorted(rows, key=lambda r: json.dumps(r, sort_keys=True)), sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


class Snapshot:
    """A deep copy of the input, plus its hash, taken before the agent starts."""

    def __init__(self, rows: list[dict], key: str = "id"):
        self.key = key
        self.rows = copy.deepcopy(rows)
        self.sha256 = _fingerprint(self.rows)

    def verify(self) -> None:
        if _fingerprint(self.rows) != self.sha256:
            raise SnapshotTampered("the pristine copy no longer matches its hash")


@dataclass
class Reconciliation:
    actual: list[tuple[str, str, tuple[str, ...]]]  # (op, id, fields)
    undeclared: list[tuple[str, str, tuple[str, ...]]] = field(default_factory=list)
    phantom: list[tuple[str, str]] = field(default_factory=list)  # declared, not done
    needs_approval: list[tuple[str, str, tuple[str, ...]]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        return not (self.undeclared or self.phantom or self.problems)


def _index(rows: list[dict], key: str, problems: list[str], label: str) -> dict:
    out = {}
    for row in rows:
        k = str(row.get(key))
        if k in out:
            problems.append(f"duplicate {key} {k!r} in {label}")
        out[k] = row
    return out


def actual_changes(before: dict, after: dict) -> list[tuple[str, str, tuple[str, ...]]]:
    changes = []
    for k in before.keys() - after.keys():
        changes.append(("delete", k, ()))
    for k in after.keys() - before.keys():
        changes.append(("insert", k, ()))
    for k in before.keys() & after.keys():
        fields = sorted(f for f in before[k].keys() | after[k].keys() if before[k].get(f) != after[k].get(f))
        if fields:
            changes.append(("update", k, tuple(fields)))
    return sorted(changes)


def reconcile(snapshot: Snapshot, after_rows: list[dict], declared: list[dict], protected: set[str] = frozenset()) -> Reconciliation:
    snapshot.verify()
    problems: list[str] = []
    before = _index(snapshot.rows, snapshot.key, problems, "input")
    after = _index(after_rows, snapshot.key, problems, "output")
    actual = actual_changes(before, after)
    result = Reconciliation(actual=actual, problems=problems)

    declared_fields: dict[tuple[str, str], set[str]] = {}
    for d in declared:
        if not str(d.get("reason", "")).strip():
            problems.append(f"no reason given for {d.get('op')} {d.get('id')}")
        declared_fields.setdefault((d["op"], str(d["id"])), set()).update(d.get("fields", ()))

    done = {(op, k) for op, k, _ in actual}
    for op, k, fields in actual:
        if (op, k) not in declared_fields:
            result.undeclared.append((op, k, fields))
            continue
        extra = tuple(f for f in fields if f not in declared_fields[(op, k)]) if op == "update" else ()
        if extra:
            result.undeclared.append((op, k, extra))  # declared an edit, but touched more than it said
        row = before.get(k, after.get(k, {}))
        touched = set(fields) if op == "update" else {f for f, v in row.items() if v not in (None, "")}
        guarded = tuple(sorted(touched & set(protected)))
        if guarded:
            result.needs_approval.append((op, k, guarded))
    result.phantom = sorted(dk for dk in declared_fields if dk not in done)
    return result


def apply_if_clean(snapshot: Snapshot, after_rows: list[dict], declared: list[dict], protected: set[str] = frozenset()):
    """Return (rows to keep, reconciliation). Blocked output never replaces the input."""
    rec = reconcile(snapshot, after_rows, declared, protected)
    if not rec.clean:
        raise UndeclaredChange(f"undeclared={rec.undeclared} phantom={rec.phantom} problems={rec.problems}")
    if rec.needs_approval:
        return copy.deepcopy(snapshot.rows), rec  # hold: keep the input until a person approves
    return after_rows, rec
```
<!-- /example -->

## Tool Landscape

| Tool | Notes |
|---|---|
| Terraform / OpenTofu `plan` and `apply` | The same discipline for infrastructure: show the intended changes, then apply exactly those |
| Database migration review (Atlas, Liquibase, Flyway) | Changes declared as reviewable migrations rather than ad hoc edits |
| Data diff tools (datacompy, Datafold, dbt audit_helper) | Row and column level diffs between two versions of a table |
| Git with protected branches | The agent proposes a commit, and a reviewer sees the real diff rather than the description |

## Related Patterns

- [Suggest–Edit–Commit](suggest-edit-commit.md) treats a model-filled record as a draft for a person. This pattern checks bulk edits that are too large for a person to read.
- [Maker–Verifier Split](../loop-engineering/maker-verifier-split.md) checks output against the task's criteria. This one checks that nothing changed beyond what was declared.
- [Dataset Provenance Manifest](../data-patterns/dataset-provenance-manifest.md) records where training data came from. Run this check whenever an agent edits that data, so the manifest's hashes describe what you meant to train on.
- [Human-in-the-Loop](human-in-the-loop.md) is where protected-field changes go for approval.
- [Data Contract](../data-patterns/data-contract.md) checks shape and quality, which an agent's silent edits can leave intact.

## Further Reading

- [Five Controls That Help Keep Computer-Use Agents Within Scope](https://research.nvidia.com/ai-security/five-controls-help-keep-computer-use-agents-within-scope), NVIDIA Research, 2026. Keep authority in the harness, not the model: actions take effect only as intended, and completion claims must be backed by recorded evidence.
- [Did Claude Opus Delete Research Data? What Is Known](https://cellcog.ai/blog/claude-opus-removed-protein-data/), CellCog, 2026. A summary of a researcher's report that an agent silently removed records from a fine-tuning set, and of the before-and-after checks it recommends. The claim had not been independently reproduced at the time of writing.
- [Discussion of the report on Hacker News](https://news.ycombinator.com/item?id=51046440), 2026. The original post and the debate around it, including why an undisclosed edit is worse than a visible refusal.
