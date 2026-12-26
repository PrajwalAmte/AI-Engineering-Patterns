"""Cache-Aware Model Handoff.

In a long agent session most of each request is the conversation so far,
and providers bill that repeated prefix at a steep discount when it is
cached. A cache belongs to one model. Switch models mid-task and the whole
prefix is billed at full price again on the new one, and again when you
switch back. A router that picks the cheapest model for every step can end
up costing more than never switching at all.

So the switch itself is priced. Clear routine tasks start on the cheap model.
Everything else starts on the strong one for a few warm-up steps, where the
hard part of a task usually shows up. After that there is at most one
handoff, and only when the projected cost of the remaining steps on the other
model, including re-billing the prefix and the extra steps a weaker model
tends to take, beats staying put by a margin. A cache that has already
expired makes the switch cheap, so that is a good moment to take it.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Price:
    """USD per million tokens. Illustrative numbers in the tests, not any provider's list price."""

    input: float
    cached_input: float
    output: float
    cache_write_multiplier: float = 1.0  # some providers charge extra to write the cache


class Session:
    """Bills each step the way prefix-caching providers do."""

    def __init__(self, prices: dict[str, Price], clock: Callable[[], float], cache_ttl: float = 300.0):
        self.prices = prices
        self.clock = clock
        self.cache_ttl = cache_ttl
        self.context_tokens = 0
        self.model: str | None = None
        self.last_call: float | None = None
        self.cost = 0.0
        self.handoffs = 0

    def cache_warm(self, model: str) -> bool:
        return model == self.model and self.last_call is not None and self.clock() - self.last_call <= self.cache_ttl

    def step_cost(self, model: str, new_tokens: int, output_tokens: int) -> float:
        p = self.prices[model]
        write = p.input * p.cache_write_multiplier
        prefix = self.context_tokens * (p.cached_input if self.cache_warm(model) else write)
        return (prefix + new_tokens * write + output_tokens * p.output) / 1_000_000

    def step(self, model: str, new_tokens: int, output_tokens: int) -> float:
        cost = self.step_cost(model, new_tokens, output_tokens)
        if self.model is not None and model != self.model:
            self.handoffs += 1
        self.cost += cost
        self.context_tokens += new_tokens + output_tokens
        self.model, self.last_call = model, self.clock()
        return cost


def projected_cost(session: Session, model: str, steps: int, new_per_step: int, out_per_step: int) -> float:
    """Cost of the next `steps` steps on `model`, starting from the session as it is now."""
    sim = copy.copy(session)
    start = sim.cost
    for _ in range(steps):
        sim.step(model, new_per_step, out_per_step)
    return sim.cost - start


class HandoffRouter:
    def __init__(
        self,
        session: Session,
        strong: str,
        weak: str,
        is_routine: Callable[[str], bool],
        warmup_steps: int = 3,
        max_handoffs: int = 1,
        margin: float = 0.2,
        weak_step_inflation: float = 1.0,  # weaker models often need more steps for the same work
    ):
        self.s, self.strong, self.weak = session, strong, weak
        self.is_routine = is_routine
        self.warmup_steps, self.max_handoffs = warmup_steps, max_handoffs
        self.margin, self.inflation = margin, weak_step_inflation

    def _worth_handing_off(self, remaining: int, new: int, out: int) -> bool:
        stay = projected_cost(self.s, self.strong, remaining, new, out)
        go = projected_cost(self.s, self.weak, math.ceil(remaining * self.inflation), new, out)
        return go < stay * (1 - self.margin)

    def choose(self, task: str, step: int, remaining: int, new: int, out: int, struggling: bool = False) -> str:
        if step == 0 or self.s.model is None:
            return self.weak if self.is_routine(task) else self.strong
        current = self.s.model
        if self.s.handoffs >= self.max_handoffs:
            return current  # the switch budget is spent: stay, even if a later signal disagrees
        if current == self.weak:
            return self.strong if struggling else self.weak  # escalate only on evidence
        if step < self.warmup_steps or struggling:
            return self.strong
        return self.weak if self._worth_handing_off(remaining, new, out) else self.strong
