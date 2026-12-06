"""Prompt Prefix Caching.

Providers can cache the processed prefix of a prompt and bill later requests
that start with the same bytes at a fraction of the input price. The catch:
it's an exact prefix match. One timestamp near the top, a tool list in a
different order, or JSON with unsorted keys, and every request misses while
nothing errors.

This module does the two things that make caching work in practice:
1. Builds prompts stable-first: tools (sorted, canonical JSON), then the
   frozen system prompt, then history, then the volatile per-request part.
2. Finds what broke the prefix when the hit rate drops: a lint for
   volatile-looking values in the stable part, and a diff that points at the
   first changed byte.

`PrefixCache` is a small simulator of provider behaviour (TTL refreshed on
read, minimum cacheable length, write premium, cheap reads) so the economics
can be tested offline. In production, read the provider's usage fields
(e.g. cache_read_input_tokens) instead.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

VOLATILE = [
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}"), "timestamp"),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "uuid"),
    (re.compile(r"\b(request|session|trace)[_-]?id\s*[:=]", re.I), "per-request id"),
]


@dataclass(frozen=True)
class Prompt:
    prefix: str  # cacheable: identical across requests that share it
    suffix: str  # volatile: the part that changes every request

    @property
    def text(self) -> str:
        return self.prefix + self.suffix


def render(tools: list[dict], system: str, history: list[str], user: str, context: str = "") -> Prompt:
    """Stable-first assembly. `context` is per-request data (today's date, the user's
    plan, retrieved rows): it goes after the cached prefix, never inside `system`."""
    tool_block = "\n".join(json.dumps(t, sort_keys=True) for t in sorted(tools, key=lambda t: t["name"]))
    prefix = f"<tools>\n{tool_block}\n</tools>\n<system>\n{system}\n</system>\n" + "".join(
        f"<turn>{h}</turn>\n" for h in history
    )
    suffix = (f"<context>{context}</context>\n" if context else "") + f"<user>{user}</user>"
    return Prompt(prefix, suffix)


def lint_prefix(prefix: str) -> list[str]:
    """Volatile-looking values in the part that is supposed to be identical every time."""
    return [f"{label}: {m.group(0)!r}" for pattern, label in VOLATILE for m in pattern.finditer(prefix)]


def first_difference(previous: str, current: str, context: int = 30) -> str | None:
    """Where two prefixes that should match stop matching."""
    for i, (a, b) in enumerate(zip(previous, current)):
        if a != b:
            return f"byte {i}: {previous[max(0, i - context):i + context]!r} -> {current[max(0, i - context):i + context]!r}"
    if len(previous) != len(current):
        return f"byte {min(len(previous), len(current))}: one prefix is longer"
    return None


@dataclass
class Usage:
    cache_read: int = 0
    cache_write: int = 0
    uncached: int = 0

    def cost(self, read_x: float = 0.1, write_x: float = 1.25) -> float:
        """In units of 'one uncached input token'."""
        return self.uncached + self.cache_read * read_x + self.cache_write * write_x


@dataclass
class PrefixCache:
    count_tokens: Callable[[str], int]
    ttl_s: float = 300.0
    min_tokens: int = 1024
    clock: Callable[[], float] = time.monotonic
    entries: dict[str, float] = field(default_factory=dict)  # prefix hash -> expires_at
    total: Usage = field(default_factory=Usage)

    def request(self, prompt: Prompt) -> Usage:
        now = self.clock()
        prefix_tokens = self.count_tokens(prompt.prefix)
        usage = Usage(uncached=self.count_tokens(prompt.suffix))
        key = hashlib.sha256(prompt.prefix.encode()).hexdigest()
        if prefix_tokens < self.min_tokens:
            usage.uncached += prefix_tokens  # too short: silently not cached, no error
        elif self.entries.get(key, 0) > now:
            usage.cache_read += prefix_tokens
            self.entries[key] = now + self.ttl_s  # a read refreshes the timer
        else:
            usage.cache_write += prefix_tokens
            self.entries[key] = now + self.ttl_s
        for name in ("cache_read", "cache_write", "uncached"):
            setattr(self.total, name, getattr(self.total, name) + getattr(usage, name))
        return usage

    @property
    def hit_rate(self) -> float:
        cacheable = self.total.cache_read + self.total.cache_write
        return self.total.cache_read / cacheable if cacheable else 0.0
