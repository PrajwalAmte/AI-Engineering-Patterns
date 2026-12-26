---
title: Cache-Aware Model Handoff
pillar: cost-and-efficiency
status: emerging
tags: [routing, prompt-caching, agents, cost-control, multi-turn]
related:
  - Model Router
  - Prompt Prefix Caching
  - Context Compaction
  - Effort Scaling
  - Quota-Aware Model Pool
example: examples/cost_and_efficiency/cache_aware_model_handoff.py
contributors: ["@PrajwalAmte"]
last_updated: "2026-12"
description: In long agent sessions, treat switching models as a cost. Warm up hard tasks on the strong model, allow at most one handoff to a cheaper one, and take it only when the savings beat re-billing the whole uncached prefix.
sidebar:
  order: 6
---

## What It Is

A routing rule for multi-step sessions rather than single requests. Each step of an agent session resends the conversation so far, and providers bill that repeated prefix at a large discount when it is cached. The cache belongs to one model, so switching to a different model means paying full price for the whole prefix again. This pattern prices that switch. Clearly routine tasks go to the cheap model from the start. Everything else runs on the strong model for a few warm-up steps, then gets at most one handoff to the cheap model, and only if the projected cost of the remaining steps there, including re-billing the prefix and the extra steps a weaker model tends to take, beats staying by a clear margin. The name is ours. The approach follows the "relay routing" described in the Relay-Router paper.

## The Problem It Solves

Teams that adopt a [Model Router](../inference-and-serving/model-router.md) for chat or single requests often extend it to agents: on every step, send the request to the cheapest model that can handle it. In a long session this backfires. By step twenty the prompt is mostly history, and the history is cached on the model that has been serving it. Every switch makes the new model process that history from scratch at full input price, and switching back does it again.

The bill goes up while the router's dashboard shows more traffic on the cheap model. The cost lands in input tokens, which per-step routing metrics rarely break out. Weaker models can also take more steps to finish the same task, which adds to the cost and is easy to miss.

This becomes noticeable once sessions run for tens of steps with large contexts: coding agents, research assistants, document workflows. Ignoring it means paying for routing that makes long sessions more expensive than using the strong model throughout.

## Example Scenario

*Illustrative scenario: the team, product and details are made up.*

A tax-preparation app has an assistant that walks users through their return over a long session: reading uploaded statements, asking follow-up questions, filling schedules.

**Without the pattern.** To save money, the team routes each step to a small model unless a classifier says the step is hard. A user reconciling two brokerage statements bounces between models: the small one for a follow-up question, the large one for a calculation, the small one again. Each switch reprocesses the 60,000-token history at full price on the other model. The finance team notices that the bill rose after routing launched, even though most steps now go to the cheaper model.

**With the pattern.** Copying last year's address is marked routine and runs on the small model from the start. The brokerage reconciliation starts on the large model, which handles the hard part in the first few steps. After that the router compares the remaining steps on each model, including re-billing the history, and hands off once to the small model. It doesn't switch back. When the user leaves for twenty minutes and the cache expires, a handoff costs almost nothing extra, so the router takes it then.

## How It Works

<pre class="mermaid">
flowchart TD
    S["Next step"] --> F{"First step?"}
    F -->|"yes"| RT{"Routine task?"}
    RT -->|"yes"| W["Cheap model"]
    RT -->|"no"| ST["Strong model"]
    F -->|"no"| B{"Handoff budget spent?"}
    B -->|"yes"| K["Stay on current model"]
    B -->|"no"| CUR{"On cheap model?"}
    CUR -->|"yes"| ESC{"Struggling?"}
    ESC -->|"yes"| ST
    ESC -->|"no"| W
    CUR -->|"no, strong"| WU{"Still warming up?"}
    WU -->|"yes"| ST
    WU -->|"no"| P{"Projected cost on cheap<br/>(re-billed prefix, extra steps)<br/>< stay x (1 - margin)?"}
    P -->|"yes"| W
    P -->|"no"| ST
</pre>

1. **Bill each step the way the provider does.** The prefix is charged at the cached rate if the same model served the last step and the cache hasn't expired, and at the full (or cache-write) rate otherwise. New tokens and output are charged as usual.
2. **Decide routine tasks up front.** If a classifier or rule is confident a task is simple, start on the cheap model and stay there. No handoff is needed.
3. **Warm up hard tasks on the strong model.** The difficulty of an agent task often shows only after it has looked at the environment. The paper runs the strong model for the first three working steps before considering a handoff.
4. **Price the handoff before taking it.** Project the remaining steps on both models from the current state: the prefix re-billed once on the new model, then cached, and the step count scaled up for the weaker model. Hand off only if the saving clears a margin.
5. **Cap handoffs.** Allow one (or a small fixed number). Every switch re-bills the prefix, so a router that keeps changing its mind keeps paying for it. Escalating back to the strong model is allowed only on evidence that the cheap one is struggling, and only within the cap.
6. **Take free handoffs.** If the cache has already expired, or [Context Compaction](context-compaction.md) has just rewritten the prefix, the switch costs little extra. That is the cheapest time to change models.

The paper's authors report matching the strong model's pass rate to within 0.5% on average while cutting mean cost by about 42%, on their own benchmark ([Yao et al., 2026](https://arxiv.org/abs/2612.10269)). Treat that as their result, not a general rate.

## When to Use It

- Agent or assistant sessions that run for many steps with a growing context.
- Providers with prompt caching, where cached input is much cheaper than uncached.
- A clear quality gap between a strong and a cheap model, with a cheap model that can finish many tasks once the hard part is done.
- When a per-request router is already in place and long sessions got more expensive after it launched.

## When NOT to Use It

- **Single-turn requests or short sessions.** With little or no shared prefix there is nothing to re-bill, so ordinary [Model Router](../inference-and-serving/model-router.md) logic is simpler and enough.
- **Providers or deployments without prefix caching.** Every step pays full price anyway, so switching costs nothing extra.
- **When the cheap model can't do the later steps reliably.** If handing off means more failed tasks, the cost saved is lost to retries and support.
- **Tasks where quality matters more than cost throughout,** such as a final legal or medical answer. Keep them on the strong model.

## Trade-offs

- **More moving parts than a static choice.** You need per-model prices, cache TTLs, and an estimate of remaining steps, and all three drift.
- **Step estimates are guesses.** The projection depends on how many steps remain and how much longer the weaker model takes. Bad estimates lead to bad decisions in both directions.
- **Warm-up costs money on easy tasks.** Tasks that turn out to be simple still pay for strong-model steps before the handoff. A good up-front routine classifier reduces this.
- **One handoff limits flexibility.** A task that gets hard again after the handoff can't always go back. A cap of two allows one escalation, at the price of a second re-bill.

## Failure Modes

**Prices or cache rules change underneath you.** Providers change cache TTLs, write premiums and which request settings invalidate the cache (tools, response format, reasoning settings). The projection then misprices the switch. Keep the price table in config, check it with [Provider Behavior Probes](../observability-and-evaluation/provider-behavior-probes.md), and watch the cache-hit rate per session.

**Cache invalidated without a model switch.** A changed tool list or system prompt mid-session breaks the cache just as a model switch does, and the router doesn't know. Treat any prefix change as a cold cache in the billing model, and follow [Prompt Prefix Caching](prompt-prefix-caching.md) to avoid them.

**Handing off on cost alone.** The projection says the cheap model is cheaper, but it can't finish the task, and the session ends in a retry or a complaint. Gate the handoff on a quality signal too, and track pass rate per route, not just cost.

**Escalation loops.** Cheap model struggles, escalate to strong, strong finishes the hard bit, hand off again, and so on. Each loop re-bills the prefix twice. The handoff cap exists to prevent this, so don't raise it without measuring.

## Implementation Example

A session that bills steps with a warm or cold prefix cache and a TTL, a cost projection that leaves the session untouched, and a router with routine detection, warm-up, one priced handoff, escalation only within the cap, and weak-model step inflation. The tests show that per-step flipping costs more than never switching, that a long prefix with one step left stays put, that an expired cache makes the handoff cheap, and that the cap holds.

```bash
cd examples && pytest cost_and_efficiency/test_cache_aware_model_handoff.py
```

<!-- example: examples/cost_and_efficiency/cache_aware_model_handoff.py -->
```python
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
```
<!-- /example -->

## Tool Landscape

| Tool | Notes |
|---|---|
| Provider prompt caching (Anthropic, OpenAI, Google Gemini, Amazon Bedrock) | Discounted cached input. Caches are per model, so a switch starts cold |
| LLM gateways (LiteLLM, Portkey, OpenRouter) | Where per-session routing state and cache-hit metrics can live |
| Routing libraries (RouteLLM, NotDiamond) | Per-request routers. Add session state and handoff pricing on top |
| Inference servers with prefix caching (vLLM, SGLang) | Same economics when self-hosting: a model switch drops the KV cache |

## Related Patterns

- [Model Router](../inference-and-serving/model-router.md) picks a model per request. This pattern adds the cost of switching mid-session.
- [Prompt Prefix Caching](prompt-prefix-caching.md) is what makes staying on one model cheap. Read it first.
- [Context Compaction](context-compaction.md) rewrites the prefix anyway, which makes that moment a cheap time to hand off.
- [Effort Scaling](effort-scaling.md) decides how much a task deserves up front. The routine check here is a small version of it.
- [Quota-Aware Model Pool](../inference-and-serving/quota-aware-model-pool.md) may force a switch when a quota runs out. Price that switch the same way.

## Further Reading

- [Relay-Router: A Model Routing System for Real-World Agents](https://arxiv.org/abs/2612.10269), Yao et al., 2026. Why mid-task switching triggers costly prefix-cache rewrites, and a strong-first, single-handoff routing rule.
- [Prompt caching](https://platform.openai.com/docs/guides/prompt-caching), OpenAI API docs. Cache reuse needs the whole prefix to match, and the model is one of the settings that affects it.
- [Prompt caching](https://docs.claude.com/en/docs/build-with-claude/prompt-caching), Claude API docs. Cache pricing, lifetime, write costs and what invalidates a cache.
