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
