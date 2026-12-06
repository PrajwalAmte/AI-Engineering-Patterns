"""Idempotent Tool Calls.

Agents retry. The model re-issues a call after a timeout, the loop restarts
after a crash, the user clicks "try again". For a tool that sends, charges or
writes, each retry can do the thing twice.

Each side-effecting call gets an idempotency key derived from the run and the
call itself. The executor records the call before running it and the result
after. A repeat of a completed call returns the stored result without running
the tool. A repeat of a call that started but never recorded a result (the
process died mid-call) is not re-run blindly: the key is passed to the
downstream API so it can deduplicate, or the call is held for reconciliation.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

Tool = Callable[[dict, str], Any]  # (arguments, idempotency_key) -> result


class NeedsReconciliation(Exception):
    """A previous attempt started and never finished; we can't tell if it took effect."""


class KeyReuse(Exception):
    """The same explicit key was used with different arguments."""


@dataclass
class Record:
    key: str
    tool: str
    args_hash: str
    state: str  # "started" | "done" | "failed"
    result: Any = None


def canonical(args: dict) -> str:
    return json.dumps(args, sort_keys=True, separators=(",", ":"))


def make_key(run_id: str, tool: str, args: dict, nonce: str = "") -> str:
    """Same run + same tool + same arguments = same action. `nonce` separates
    actions that are genuinely meant to repeat (two identical reminders, a day apart)."""
    blob = f"{run_id}\x00{tool}\x00{canonical(args)}\x00{nonce}"
    return hashlib.sha256(blob.encode()).hexdigest()[:32]


@dataclass
class IdempotentExecutor:
    tools: dict[str, Tool]
    side_effecting: set[str]  # read-only tools skip all of this
    downstream_dedupes: set[str] = field(default_factory=set)  # APIs that honour an idempotency key
    store: dict[str, Record] = field(default_factory=dict)  # use a durable table in production
    executions: int = 0

    def call(self, run_id: str, tool: str, args: dict, key: str | None = None, nonce: str = "") -> Any:
        if tool not in self.side_effecting:
            return self._run(tool, args, "")

        key = key or make_key(run_id, tool, args, nonce)
        args_hash = hashlib.sha256(canonical(args).encode()).hexdigest()
        existing = self.store.get(key)
        if existing and existing.args_hash != args_hash:
            raise KeyReuse(f"key {key[:8]}… was first used with different arguments")

        if existing and existing.state == "done":
            return existing.result  # the retry is answered from the record; nothing runs
        if existing and existing.state == "started" and tool not in self.downstream_dedupes:
            # Crashed mid-call last time. Running again might do it twice; not running
            # might skip it. Only a person or a status lookup can say which.
            raise NeedsReconciliation(f"{tool} {key[:8]}… started earlier and has no result")

        # Record intent first, so a crash after the side effect still leaves a trace.
        self.store[key] = Record(key, tool, args_hash, "started")
        try:
            result = self._run(tool, args, key)
        except Exception:
            # A clean failure (the API said no) is safe to retry with the same key.
            self.store[key].state = "failed"
            raise
        self.store[key].state, self.store[key].result = "done", result
        return result

    def _run(self, tool: str, args: dict, key: str) -> Any:
        self.executions += 1
        return self.tools[tool](args, key)
