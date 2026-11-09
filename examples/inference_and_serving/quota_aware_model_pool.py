"""Quota-Aware Model Pool.

A pool of models, each with a daily and a per-minute allowance (a free tier, or a
budget you set yourself). A request spends one unit of a model's daily allowance
before it is sent, the pool prefers the scarce models for work that needs quality,
and falls back to the next model when one is used up, rate-limited or failing.
When every model is spent the caller gets a typed error saying when to try again.

The ledger here is in memory. With more than one process, keep it in a shared
store and make the spend a single atomic conditional update.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field


class BudgetExhausted(Exception):
    def __init__(self, retry_after: float):
        super().__init__("every model has used its allowance for today")
        self.retry_after = retry_after  # seconds until the allowance resets


class RateLimited(Exception):
    """Every model with allowance left is over its per-minute limit right now."""


class DailyQuotaSpent(Exception):
    """Raised by a model client when the provider says today's quota is gone."""


class Busy(Exception):
    """Raised by a model client on a transient failure (HTTP 5xx, timeout)."""


@dataclass
class Model:
    name: str
    per_day: int
    per_minute: int
    call: Callable[[str], str]


@dataclass
class Pool:
    models: list[Model]
    now: Callable[[], float]
    day_of: Callable[[float], int]  # which allowance day a timestamp belongs to
    seconds_left_in_day: Callable[[float], float]
    attempts: int = 2
    used: dict[tuple[int, str], int] = field(default_factory=dict)
    recent: dict[str, list[float]] = field(default_factory=dict)

    def _spent(self, m: Model, day: int) -> bool:
        return self.used.get((day, m.name), 0) >= m.per_day

    def _within_minute_limit(self, m: Model, t: float) -> bool:
        window = [s for s in self.recent.get(m.name, []) if t - s < 60]
        self.recent[m.name] = window
        return len(window) < m.per_minute

    def complete(self, prompt: str, quality: bool = False) -> tuple[str, str]:
        """Returns (model name, answer)."""
        # Quality work tries the scarcest models first; bulk work uses the roomy one first.
        order = sorted(self.models, key=lambda m: m.per_day, reverse=not quality)
        minute_limited = False
        for m in order:
            for _ in range(self.attempts):
                t = self.now()
                day = self.day_of(t)
                if self._spent(m, day):
                    break
                if not self._within_minute_limit(m, t):
                    minute_limited = True
                    break
                # Spend before sending: a crash or a timeout must not leave a free call uncounted.
                self.used[(day, m.name)] = self.used.get((day, m.name), 0) + 1
                self.recent[m.name].append(t)
                try:
                    return m.name, m.call(prompt)
                except DailyQuotaSpent:
                    self.used[(day, m.name)] = m.per_day  # believe the provider over our own count
                    break
                except Busy:
                    continue
        t = self.now()
        day = self.day_of(t)
        if all(self._spent(m, day) for m in self.models):
            raise BudgetExhausted(self.seconds_left_in_day(t))
        if minute_limited:
            raise RateLimited("try again in a minute")
        raise Busy("every available model failed")
