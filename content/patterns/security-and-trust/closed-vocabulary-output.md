---
title: Closed-Vocabulary Output
pillar: security-and-trust
status: emerging
tags: [structured-output, validation, hallucination, schema, safety]
related:
  - Guardrails
  - Input Sanitization
  - Intent-Only Retrieval
  - Grounding Verifier
example: examples/security_and_trust/closed_vocabulary_output.py
contributors: ["@PrajwalAmte"]
last_updated: "2026-11"
description: Let the model pick from a fixed list of allowed values and drop anything outside it, so it cannot invent a category, a field or a number your system never defined.
sidebar:
  order: 4
---

## What It Is

The model's output is limited to values you defined in advance: a set of allowed strings for each field, a numeric range for each number, and nothing else. Your code checks every field after the model answers. A value outside the set is dropped, not corrected. The name is ours; the building blocks (JSON Schema enums, structured-output modes) are standard.

## The Problem It Solves


Free-form model output looks valid and isn't. Ask for a "month" and you can get "febuary", "late winter" or "any time". Ask for a category and you get one that your code has never heard of, which then falls through a `switch`, gets stored, and shows up in a filter menu. Asking the model to "only use these values" in the prompt works most of the time, which is the worst reliability level because it hides the failures until production.

This hits any system where model output feeds code rather than people: classification, tagging, routing, search filters, form filling, analytics. It usually starts as a small cleanup job ("normalise the categories") and grows into a mapping table of every odd value the model has produced, maintained by hand.

The damage spreads beyond the request. One invented value ends up in your database, then in a report, then in a dropdown that other users click. Downstream code built on the assumption of a fixed set of values breaks in ways that are hard to trace back to a single model reply.

## Example Scenario

*Illustrative scenario: the team, product and details are made up.*

A recruiting platform uses a model to tag incoming job postings with a seniority level and a job family, which power the search filters candidates use.

**Without the pattern.** The prompt lists the allowed values and asks the model to use them. Most postings come back clean. Over a month, a few come back with "Senior-ish", "Lead/Staff" and "Data & AI", a family that doesn't exist. They are stored as-is. "Data & AI" appears as a new option in the filter menu with eleven jobs in it, and candidates filtering by "Data" miss those jobs. Someone writes a mapping script; next month there are new odd values.

**With the pattern.** The allowed values live in one spec that builds both the prompt and the validator. Each field in the model's JSON is checked against the spec. "Senior-ish" and "Data & AI" are not in the set, so they are dropped, not repaired, and the result records what was dropped. Those postings get no seniority tag and go to a small review queue, and the drop log shows the team which values the model keeps reaching for.

## How It Works

<pre class="mermaid">
flowchart LR
    S["Spec: allowed values<br/>and ranges per field"] --> P["Prompt lists the vocabulary"]
    S --> V
    P --> M["Model returns JSON"]
    M --> V{"Each field: exactly in<br/>the set / in range?"}
    V -->|"yes"| K["Keep value"]
    V -->|"no"| D["Drop and record why<br/>(never repair)"]
    M -->|"unknown key / not JSON"| D
    K & D --> R["Parsed values + dropped list"]
</pre>

1. **Write the vocabulary down as data.** For each field, list the allowed values (or a range). The same spec builds the prompt and does the validation, so they cannot drift apart.
2. **Ask once.** Send the vocabulary in the prompt. If your provider supports schema-constrained decoding, turn it on too, but don't rely on it alone: not every provider enforces every schema feature, and a model swap can change what is enforced.
3. **Validate every field in code.** Keep a value only if it is exactly in the set (or in range). Ignore keys that aren't in the spec.
4. **Drop, don't repair.** "February" is close to "feb", and mapping it silently is how a typo becomes a wrong answer. If you want fuzzy matching, make it a separate, logged step with its own tests.
5. **Report what was dropped.** An empty field is a normal result. Log the refusals: a rising drop rate for one field means the prompt or the vocabulary needs work.

## When to Use It

- The output feeds code: filters, routing, database fields, API parameters.
- A wrong category is worse than a missing one.
- The set of valid values is small enough to list, or can be listed from your data.

## When NOT to Use It

- **The output is prose for a person.** Use a [Grounding Verifier](../retrieval-and-memory/grounding-verifier.md) or a [Guardrail](guardrails.md) for that.
- **The vocabulary is open-ended and large.** If you can't list the values, you can't close the set. Validate against a lookup (an ID that must exist) instead.
- **You need the model to surface new categories.** Then you want discovery, not control. Collect what the model says separately and review it before it joins the vocabulary.

## Trade-offs

- **Recall for safety.** Dropping an unrecognised value loses information the model may have got right. That is the intended trade, but measure how often it happens.
- **The spec is now a thing you maintain.** When the data adds a new category, the vocabulary has to change with it. Build the spec from the data where you can.
- **It constrains values, not truth.** A model can pick a valid but wrong month. Validation proves membership, not correctness.

## Failure Modes

**The prompt and the validator disagree.** The prompt lists one set and the code checks another, so valid answers are silently dropped. Generate both from one spec.

**"Helpful" repair creeps back in.** Someone adds a fuzzy match to reduce the drop rate, and a mis-mapped value now looks legitimate. Keep any repair separate, logged and tested against labelled examples.

**Everything is optional, so everything is empty.** If every field may be omitted and the model learns to omit them, you get a valid result that means nothing. Treat "no usable fields" as its own outcome and handle it explicitly (see [Intent-Only Retrieval](../retrieval-and-memory/intent-only-retrieval.md)).

## Implementation Example

A small spec language (one choice, several choices, a bounded number), one validation function, and one model call with no retry loop. The tests cover near-miss values that must be refused, booleans passed as numbers, unknown keys and non-JSON replies.

```bash
cd examples && pytest security_and_trust/test_closed_vocabulary_output.py
```

<!-- example: examples/security_and_trust/closed_vocabulary_output.py -->
```python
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
```
<!-- /example -->

## Tool Landscape

| Tool | Notes |
|---|---|
| Provider structured-output modes (OpenAI, Gemini, Anthropic) | Constrain decoding to a JSON Schema; check which keywords each one enforces |
| JSON Schema validators | Validate after the fact, whatever produced the output |
| Pydantic, Zod | Typed models that double as the spec and the validator |
| Outlines, Guidance | Grammar-constrained generation for self-hosted models |

## Related Patterns

- [Intent-Only Retrieval](../retrieval-and-memory/intent-only-retrieval.md) uses this pattern to turn a question into filters.
- [Guardrails](guardrails.md) cover broader input and output policy; this is the narrow, exact-match case.
- [Input Sanitization](input-sanitization.md) protects the model from the user; this protects your code from the model.
- [Grounding Verifier](../retrieval-and-memory/grounding-verifier.md) checks free text; this checks structured values.

## Further Reading

- [Structured outputs, Gemini API documentation](https://ai.google.dev/gemini-api/docs/structured-output)
- [Structured outputs, OpenAI API documentation](https://platform.openai.com/docs/guides/structured-outputs)
- [Enumerated values, Understanding JSON Schema](https://json-schema.org/understanding-json-schema/reference/enum)
