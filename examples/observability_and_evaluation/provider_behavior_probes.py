"""Provider Behavior Probes.

Providers change things without telling you: tool-call formatting, JSON
conformance, refusal behaviour, rate limits, which model actually answers.
Your own dashboards show symptoms but can't separate "our code" from "the
provider". A small, fixed probe suite run on a schedule can.

Each probe sends the same request every run, with deterministic settings, and
scores the reply with a rule (not a model). Results are kept as a time series
per dimension. A change is reported when the recent pass rate falls clearly
below the baseline, or when the model identifier or a rate-limit header
changes. Every result records where it was measured from, because one
account in one region can't see everything.
"""

from __future__ import annotations

import math
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class Response:
    text: str
    model: str  # the model id the API says answered, not the one you asked for
    headers: dict[str, str] = field(default_factory=dict)
    latency_s: float = 0.0


Client = Callable[[dict], Response]


@dataclass(frozen=True)
class Probe:
    name: str
    dimension: str  # "tool_calling" | "structured_output" | "refusal" | ...
    request: dict
    check: Callable[[Response], bool]  # rule-based scoring; deterministic


@dataclass
class Observation:
    run_at: float
    probe: str
    dimension: str
    passed: bool
    model: str
    rate_limit: str | None
    vantage: str


@dataclass
class ProbeRunner:
    probes: list[Probe]
    client: Client
    vantage: str  # e.g. "eu-west / tier-2 account"; record it with every result
    max_calls_per_run: int = 50  # hard cost cap; probes are a sample, never a load test
    clock: Callable[[], float] = time.time
    log: list[Observation] = field(default_factory=list)

    def run(self) -> list[Observation]:
        now, out = self.clock(), []
        for probe in self.probes[: self.max_calls_per_run]:
            request = {**probe.request, "temperature": 0}
            try:
                resp = self.client(request)
                passed = probe.check(resp)
            except Exception as exc:  # an exception is a failed probe, not a crashed monitor
                resp, passed = Response(f"error: {exc}", "unknown"), False
            out.append(Observation(now, probe.name, probe.dimension, passed, resp.model,
                                   resp.headers.get("ratelimit-limit-requests"), self.vantage))
        self.log.extend(out)
        return out


def _pass_rate(obs: list[Observation]) -> float:
    return sum(o.passed for o in obs) / len(obs) if obs else 1.0


def detect_changes(log: list[Observation], baseline_runs: int = 7, recent_runs: int = 2,
                   min_drop: float = 0.15, z: float = 2.5) -> list[str]:
    """Compare the latest runs with the ones before them, per dimension."""
    runs = sorted({o.run_at for o in log})
    if len(runs) < baseline_runs + recent_runs:
        return []
    recent_t, base_t = set(runs[-recent_runs:]), set(runs[-(baseline_runs + recent_runs):-recent_runs])
    findings = []

    by_dim: dict[str, tuple[list, list]] = defaultdict(lambda: ([], []))
    for o in log:
        if o.run_at in base_t:
            by_dim[o.dimension][0].append(o)
        elif o.run_at in recent_t:
            by_dim[o.dimension][1].append(o)
    for dim, (base, recent) in sorted(by_dim.items()):
        p0, p1 = _pass_rate(base), _pass_rate(recent)
        # A drop counts only if it's both large and unlikely to be noise at this sample size.
        se = math.sqrt(max(p0 * (1 - p0), 0.01) / max(len(recent), 1))
        if p0 - p1 >= min_drop and (p0 - p1) / se >= z:
            findings.append(f"{dim}: pass rate {p0:.0%} -> {p1:.0%} ({len(recent)} recent probes)")

    for label, key in (("model id", "model"), ("rate limit header", "rate_limit")):
        before = {getattr(o, key) for o in log if o.run_at in base_t}
        after = {getattr(o, key) for o in log if o.run_at in recent_t}
        if after - before and before:
            findings.append(f"{label} changed: {sorted(map(str, before))} -> {sorted(map(str, after))}")

    vantage = {o.vantage for o in log if o.run_at in recent_t}
    return [f"{f} [measured from {', '.join(sorted(vantage))}]" for f in findings]
