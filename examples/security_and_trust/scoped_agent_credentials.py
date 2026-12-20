"""Scoped Agent Credentials.

An agent that holds a long-lived API key can do anything that key can do,
for as long as the key lives. A prompt injection, a confused plan or a leaked
transcript then has the key's full reach.

Instead, a broker keeps the real secrets and mints a token for each run:
  - scoped to the actions this task type may take ("tenants:read", "email:send"),
    the intersection of what the run asks for and what policy allows,
  - with argument constraints ("email:send" only to the company's own domain),
  - short-lived (a TTL clamped to the policy maximum) and use-limited,
  - bound to one run, and revoked when the run ends or someone pulls the plug.

The agent only ever sees an opaque token id. The tool proxy, not the agent,
asks the broker to authorize each call and attaches the real secret on the
server side. Every decision is logged with the run and the reason.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

# A constraint checks one call's arguments: (args) -> None if fine, else the reason it isn't.
Constraint = Callable[[dict], "str | None"]


class Denied(Exception):
    """The broker refused this call. The reason goes back to the agent as a tool result."""


@dataclass
class TaskPolicy:
    scopes: set[str]  # the most this task type may ever do
    max_ttl_s: float
    max_uses: int
    constraints: dict[str, Constraint] = field(default_factory=dict)  # scope -> argument check


@dataclass
class Token:
    token_id: str
    run_id: str
    scopes: frozenset[str]
    expires_at: float
    uses_left: int
    constraints: dict[str, Constraint]
    revoked: bool = False


@dataclass
class CredentialBroker:
    policies: dict[str, TaskPolicy]  # task type -> policy
    secrets_by_resource: dict[str, str]  # the real long-lived keys; never leave the broker
    clock: Callable[[], float] = time.monotonic
    tokens: dict[str, Token] = field(default_factory=dict)
    audit: list[dict] = field(default_factory=list)

    def mint(self, run_id: str, task_type: str, requested: set[str], ttl_s: float) -> Token:
        policy = self.policies.get(task_type)
        if policy is None:
            raise Denied(f"no credential policy for task type {task_type!r}")
        granted = frozenset(requested & policy.scopes)
        dropped = sorted(requested - policy.scopes)
        if not granted:
            raise Denied(f"none of {sorted(requested)} is allowed for {task_type}")
        token = Token(
            token_id="tok_" + secrets.token_hex(8),
            run_id=run_id,
            scopes=granted,
            expires_at=self.clock() + min(ttl_s, policy.max_ttl_s),
            uses_left=policy.max_uses,
            constraints={s: c for s, c in policy.constraints.items() if s in granted},
        )
        self.tokens[token.token_id] = token
        self._audit(run_id, "mint", sorted(granted), dropped=dropped)
        return token

    def authorize(self, token_id: str, run_id: str, scope: str, args: dict) -> str:
        """Called by the tool proxy for every call. Returns the real secret to attach
        server-side, or raises Denied. The order of checks is the order of cheapness."""
        token = self.tokens.get(token_id)
        reason = None
        if token is None:
            reason = "unknown token"
        elif token.revoked:
            reason = "token revoked"
        elif self.clock() >= token.expires_at:
            reason = "token expired"
        elif token.run_id != run_id:
            reason = "token belongs to a different run"
        elif scope not in token.scopes:
            reason = f"scope {scope!r} not granted"
        elif token.uses_left <= 0:
            reason = "token has no uses left"
        elif scope in token.constraints:
            reason = token.constraints[scope](args)
        if reason:
            self._audit(run_id, "deny", scope, reason=reason)
            raise Denied(reason)
        token.uses_left -= 1
        self._audit(run_id, "allow", scope)
        return self.secrets_by_resource[scope.split(":", 1)[0]]

    def end_run(self, run_id: str, why: str = "run finished") -> int:
        """Revoke every token of a run. Call it on success, failure, and the kill switch."""
        count = 0
        for token in self.tokens.values():
            if token.run_id == run_id and not token.revoked:
                token.revoked = True
                count += 1
        self._audit(run_id, "revoke", why, tokens=count)
        return count

    def _audit(self, run_id: str, event: str, what: Any, **extra: Any) -> None:
        self.audit.append({"run": run_id, "event": event, "what": what, **extra})


@dataclass
class ToolProxy:
    """Sits between the agent and real APIs. The agent passes a token id; the
    proxy authorizes, then calls the API with the real secret the agent never sees."""

    broker: CredentialBroker
    apis: dict[str, Callable[[dict, str], Any]]  # scope -> fn(args, secret)

    def call(self, token_id: str, run_id: str, scope: str, args: dict) -> Any:
        try:
            secret = self.broker.authorize(token_id, run_id, scope, args)
        except Denied as e:
            return f"ACTION NOT TAKEN: {e}"
        return self.apis[scope](args, secret)


def only_domain(domain: str) -> Constraint:
    def check(args: dict) -> str | None:
        to = str(args.get("to", ""))
        return None if to.lower().endswith("@" + domain) else f"recipient {to!r} is outside {domain}"

    return check
