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
