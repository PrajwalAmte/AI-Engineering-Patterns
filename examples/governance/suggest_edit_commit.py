"""Suggest–Edit–Commit.

When a model fills in a form (a meal log from a photo, an expense from a
receipt, ticket fields from an email), its output is a draft. The person
edits it and then commits; nothing reaches the record until they do.

The edits are the most useful data the feature produces. Each commit stores
what the model said next to what the person kept, so you can measure, per
field, how often the model was accepted as-is and how far off it was, notice
when that changes, and export the pairs as labelled examples.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field


@dataclass
class Draft:
    id: str
    source: str  # what the model looked at (an image id, the email text, ...)
    suggested: dict[str, object]
    model_version: str


@dataclass
class Committed:
    draft_id: str
    values: dict[str, object]
    field_outcomes: dict[str, str]  # field -> "accepted" | "edited" | "added" | "removed"


@dataclass
class Ledger:
    drafts: dict[str, Draft] = field(default_factory=dict)
    records: list[Committed] = field(default_factory=list)
    pairs: list[dict] = field(default_factory=list)  # (source, model output, human output) for evals and tuning

    def suggest(self, source: str, suggested: dict, model_version: str) -> Draft:
        draft = Draft(uuid.uuid4().hex[:8], source, dict(suggested), model_version)
        self.drafts[draft.id] = draft  # a draft is not a record: nothing downstream reads this
        return draft

    def commit(self, draft_id: str, final: dict) -> Committed:
        """Called only from an explicit user action, never on a timer or by default."""
        draft = self.drafts.pop(draft_id)
        outcomes = {}
        for key in draft.suggested.keys() | final.keys():
            if key not in final:
                outcomes[key] = "removed"
            elif key not in draft.suggested:
                outcomes[key] = "added"
            else:
                outcomes[key] = "accepted" if final[key] == draft.suggested[key] else "edited"
        record = Committed(draft_id, dict(final), outcomes)
        self.records.append(record)
        self.pairs.append({"source": draft.source, "model": draft.suggested, "human": dict(final),
                           "model_version": draft.model_version})
        return record

    def discard(self, draft_id: str) -> None:
        self.drafts.pop(draft_id, None)  # also a signal: count discards separately in production

    # ---- what the edits tell you ----

    def acceptance(self, last: int | None = None) -> dict[str, float]:
        """Share of commits where each field was kept exactly as suggested."""
        window = self.records[-last:] if last else self.records
        totals: dict[str, list[int]] = {}
        for r in window:
            for key, outcome in r.field_outcomes.items():
                if outcome in ("accepted", "edited"):
                    t = totals.setdefault(key, [0, 0])
                    t[0] += outcome == "accepted"
                    t[1] += 1
        return {k: ok / n for k, (ok, n) in sorted(totals.items())}

    def numeric_error(self, key: str) -> float | None:
        """Median relative error of the model's numbers against what people kept."""
        errors = sorted(
            abs(p["model"][key] - p["human"][key]) / abs(p["human"][key])
            for p in self.pairs
            if isinstance(p["model"].get(key), (int, float)) and isinstance(p["human"].get(key), (int, float))
            and p["human"][key]
        )
        return errors[len(errors) // 2] if errors else None

    def drifted(self, key: str, baseline: int = 50, recent: int = 20, max_drop: float = 0.15) -> bool:
        if len(self.records) < baseline + recent:
            return False
        older = Ledger(records=self.records[-(baseline + recent):-recent]).acceptance().get(key)
        newer = self.acceptance(last=recent).get(key)
        return older is not None and newer is not None and older - newer > max_drop
