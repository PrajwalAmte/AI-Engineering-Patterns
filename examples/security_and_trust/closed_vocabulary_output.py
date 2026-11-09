"""Closed-Vocabulary Output.

Let the model choose from a fixed set of values; never let it invent them. The
model's JSON is checked field by field against a spec of allowed values. A value
outside the spec is dropped (never "repaired" into something close), unknown
keys are ignored, and the result says what was dropped so callers can log it.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Choice:
    """One value from a closed set."""
    allowed: frozenset[str]


@dataclass(frozen=True)
class Choices:
    """Zero or more values, each from a closed set."""
    allowed: frozenset[str]
    max_items: int = 5


@dataclass(frozen=True)
class Number:
    low: float
    high: float


Spec = dict[str, Choice | Choices | Number]


@dataclass
class Parsed:
    values: dict[str, object] = field(default_factory=dict)
    dropped: list[str] = field(default_factory=list)  # what we refused, and why


def parse(raw: str, spec: Spec) -> Parsed:
    out = Parsed()
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        out.dropped.append("response is not valid JSON")
        return out
    if not isinstance(data, dict):
        out.dropped.append("response is not a JSON object")
        return out

    for key in data:
        if key not in spec:
            out.dropped.append(f"{key}: not in the spec")

    for key, rule in spec.items():
        if key not in data or data[key] is None:
            continue
        value = data[key]
        if isinstance(rule, Choice):
            if isinstance(value, str) and value in rule.allowed:
                out.values[key] = value
            else:
                out.dropped.append(f"{key}: {value!r} is not an allowed value")
        elif isinstance(rule, Choices):
            items = value if isinstance(value, list) else [value]
            kept = [v for v in items if isinstance(v, str) and v in rule.allowed]
            out.dropped += [f"{key}: {v!r} is not an allowed value" for v in items if v not in kept]
            if kept:
                out.values[key] = list(dict.fromkeys(kept))[: rule.max_items]
        elif isinstance(rule, Number):
            # bool is an int in Python; "true" is not a number of days.
            if isinstance(value, (int, float)) and not isinstance(value, bool) and rule.low <= value <= rule.high:
                out.values[key] = value
            else:
                out.dropped.append(f"{key}: {value!r} is outside {rule.low}..{rule.high}")
    return out


def ask(question: str, llm: Callable[[str], str], spec: Spec) -> Parsed:
    """One model call, one validation. No retry loop: a dropped field is a normal outcome."""
    vocabulary = "\n".join(
        f"- {k}: one of {sorted(r.allowed)}" if isinstance(r, Choice)
        else f"- {k}: any of {sorted(r.allowed)}" if isinstance(r, Choices)
        else f"- {k}: a number from {r.low} to {r.high}"
        for k, r in spec.items()
    )
    prompt = (
        "Answer with a JSON object using only these fields and values. Omit a field if the "
        f"question does not say.\n{vocabulary}\n\nQuestion: {question}"
    )
    return parse(llm(prompt), spec)
