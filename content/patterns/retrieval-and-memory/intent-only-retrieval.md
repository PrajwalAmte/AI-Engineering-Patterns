---
title: Intent-Only Retrieval
pillar: retrieval-and-memory
status: proposed
tags: [search, natural-language, filters, hallucination, structured-data]
related:
  - Closed-Vocabulary Output
  - Grounding Verifier
  - Hybrid Search
  - Semantic Caching
example: examples/retrieval_and_memory/intent_only_retrieval.py
contributors: ["@PrajwalAmte"]
last_updated: "2026-11"
description: Use the model only to turn a question into filters. The answer is the rows your own data returns, so the model cannot add a result that does not exist.
sidebar:
  order: 6
---

## What It Is

A search design where the language model reads the question and returns filters, and nothing else. Your code runs those filters against your own catalogue and returns the rows that match. The model never writes the answer and never names an item. The name is ours; the technique is close to "self-querying" retrieval but goes further by forbidding the model any part of the output a user sees.

## The Problem It Solves


If a model writes the answer to "quiet hill station near here in May", it can mention a place that doesn't exist, or one that exists but is closed, or one that doesn't fit the question at all. In a recommendation, booking or shopping product, that isn't a small quality issue: the user acts on the answer, travels there, or tries to buy it.

This problem belongs to anyone with a catalogue: travel listings, products, properties, courses, job postings, restaurants. These teams usually add an LLM to make search conversational, and the natural first design is to retrieve some items and let the model write a friendly answer around them. The model then fills gaps from its training data, and the answer mixes real items with plausible invented ones.

Grounding checks reduce this, but only if you retrieved the right items first, and they add a second model call to police the first. Intent-only retrieval removes the failure at its source: a result can only be a row in your database.

## Example Scenario

*Illustrative scenario: the team, product and details are made up.*

A regional travel app lets people search stays in plain language. A user types "quiet hill station near Pune for a long weekend in May, under 4,000 a night".

**Without the pattern.** The app retrieves a few listings and asks the model to write a reply. The model writes a warm paragraph recommending three places. Two are real listings. The third is a hill station the model knows from training data, with no listings in the app, and it quotes a price. The user spends ten minutes trying to book it before giving up and writing a one-star review.

**With the pattern.** The model receives the list of fields and values the catalogue actually has, and returns only `{"region": "western-ghats", "vibe": "quiet", "max_price": 4000, "month": "may"}`. Code validates the filters, queries the listings table, and shows the matching rows. Every result is bookable. When a later user asks for "somewhere with snow in May near Pune", nothing matches, and the app says so instead of inventing a place.

## How It Works

<pre class="mermaid">
flowchart TD
    Q["Question"] --> N["Normalise"]
    N --> C{"Cached for this<br/>prompt version?"}
    C -->|"yes"| F["Filters"]
    C -->|"no"| M["Model: question → filters<br/>(closed vocabulary)"]
    M --> V["Validate in code"]
    V --> F
    F --> E{"Any filters?"}
    E -->|"no"| U["Say it was not understood"]
    E -->|"yes"| D["Query own data"]
    D --> R["Rows, or 'nothing matches'"]
</pre>

1. **Offer a closed vocabulary.** List the fields and values your data actually has, and ask for a JSON object using only those ([Closed-Vocabulary Output](../security-and-trust/closed-vocabulary-output.md)).
2. **Validate the reply in code.** Keep only known fields with known values.
3. **Handle "no filters" explicitly.** If nothing usable came back, tell the user the question wasn't understood. Do not list everything and do not guess.
4. **Query your own data.** The result set is the matching rows. If it is empty, say nothing matches.
5. **Cache the parse, not the answer.** Key it on the normalised question and a prompt version, and cache only parses that produced filters. Data changes show up immediately because only the filters are cached. Bump the version when the prompt or vocabulary changes meaning.
6. **Explain from the data.** Any "why this result" text comes from fields in the row, not from the model.

## When to Use It

- You have a structured catalogue (products, places, documents with metadata) and users ask in natural language.
- A fabricated result is worse than a missing one.
- You want results to be explainable: each one matches stated filters.

## When NOT to Use It

- **The answer is the generated text**: summaries, explanations, advice. Use retrieval plus a [Grounding Verifier](grounding-verifier.md).
- **Your data has little structure.** If there are no fields to filter on, there is nothing for the model to return. Use [Hybrid Search](hybrid-search.md).
- **Questions need reasoning across items** ("the cheapest option that is also near the airport"). Filters can't express it; you need a query language the model writes, which brings back the validation problem in a larger form.

## Trade-offs

- **Expressiveness for safety.** Anything the filters can't say, the system can't ask. Review the questions that return "not understood" to find missing fields.
- **The filters are the product.** Quality depends on the vocabulary and the matching code more than on the model.
- **One model call per new question.** Caching the parse removes the repeat cost, and a daily cap removes the worst case; see [Quota-Aware Model Pool](../inference-and-serving/quota-aware-model-pool.md).

## Failure Modes

**Stale cache after a prompt change.** Old parses keep being served under the new prompt for as long as they live. Store a prompt version beside each cached parse and ignore rows from older versions.

**A failed parse cached for good.** One timeout or broken reply produces no filters, the empty result is cached, and that question is "not understood" until the cache is cleared. Never cache a failure.

**A confident wrong filter.** The model picks a valid month that the user didn't mean. Show the applied filters next to the results so the user can see and change them.

**Vocabulary drift.** A new value is added to the data but not to the prompt, so questions that use it are never matched. Build the vocabulary from the data on load.

**Silent broadening.** When the filters match nothing, someone adds a fallback that drops a filter and retries. That reintroduces results the user did not ask for. If you relax filters, say which one.

## Implementation Example

A catalogue search where the fake model is scripted. The tests show a model trying to name a place (discarded), no match (reported, not padded), cache hits on re-worded identical questions, a failed parse that is retried rather than cached, and a prompt-version bump forcing a re-read.

```bash
cd examples && pytest retrieval_and_memory/test_intent_only_retrieval.py
```

<!-- example: examples/retrieval_and_memory/intent_only_retrieval.py -->
```python
"""Intent-Only Retrieval.

The model reads the question and returns filters. It never returns an answer.
The answer is whatever rows in your own catalogue match those filters, so every
result exists, and the model has no way to add one that doesn't.

Parsed intents are cached per (normalised question, prompt version). Bump the
version when the prompt changes so old parses are read again.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field

PROMPT_VERSION = 1


@dataclass
class Result:
    rows: list[dict] = field(default_factory=list)
    filters: dict = field(default_factory=dict)
    note: str = ""  # shown to the user when we could not understand or found nothing


def normalise(question: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", question.lower()))


def read_intent(raw: str, allowed: dict[str, set[str]]) -> dict[str, str]:
    """Keep only filters whose field and value the catalogue actually has."""
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if k in allowed and isinstance(v, str) and v in allowed[k]}


class Search:
    def __init__(self, catalogue: list[dict], llm: Callable[[str], str], fields: list[str]):
        self.catalogue = catalogue
        self.llm = llm
        self.allowed = {f: {str(r[f]) for r in catalogue if f in r} for f in fields}
        self._cache: dict[tuple[str, int], dict[str, str]] = {}

    def intent(self, question: str) -> dict[str, str]:
        key = (normalise(question), PROMPT_VERSION)
        if key not in self._cache:
            prompt = (
                "Turn the question into filters. Reply with JSON, using only these fields and values; "
                "do not name any item and do not answer the question.\n"
                + "\n".join(f"- {f}: {sorted(v)}" for f, v in self.allowed.items())
                + f"\n\nQuestion: {question}"
            )
            filters = read_intent(self.llm(prompt), self.allowed)
            if not filters:
                # Don't cache a failed parse: one bad reply (a timeout, broken JSON)
                # would otherwise make this question "not understood" for good.
                return filters
            self._cache[key] = filters
        return self._cache[key]

    def ask(self, question: str) -> Result:
        filters = self.intent(question)
        if not filters:
            # Nothing usable was understood. Say so; do not guess and do not list everything.
            return Result(note="I could not turn that into a search. Try naming a region or a month.")
        rows = [r for r in self.catalogue if all(str(r.get(k)) == v for k, v in filters.items())]
        if not rows:
            return Result(filters=filters, note="Nothing in the catalogue matches that.")
        return Result(rows=rows, filters=filters)
```
<!-- /example -->

## Tool Landscape

| Tool | Notes |
|---|---|
| Provider structured-output modes | Constrain the model's reply to a schema of filters |
| Self-querying retrievers (LangChain, LlamaIndex) | Generate a metadata filter and a text query from a question |
| Search engines with filters and facets (Elasticsearch, OpenSearch, Postgres) | Where the filters are executed |

## Related Patterns

- [Closed-Vocabulary Output](../security-and-trust/closed-vocabulary-output.md) is the validation step this pattern relies on.
- [Grounding Verifier](grounding-verifier.md) is the alternative when the model writes the answer.
- [Hybrid Search](hybrid-search.md) handles the unstructured part of a question that filters can't.
- [Semantic Caching](../inference-and-serving/semantic-caching.md) caches answers; this caches only the parse.

## Further Reading

- [Structured outputs, Gemini API documentation](https://ai.google.dev/gemini-api/docs/structured-output)
- [Structured outputs, OpenAI API documentation](https://platform.openai.com/docs/guides/structured-outputs)
