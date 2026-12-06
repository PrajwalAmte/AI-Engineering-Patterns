"""Extract–Explain Split.

When an answer contains facts that matter (numbers, names, statuses), don't
let the model produce them. A deterministic extractor reads the facts, a
deterministic validator rejects impossible ones, and the model receives only
the validated facts and writes the explanation. Then code rebuilds the final
answer from the extraction, so the model cannot change a value, flip a
status or add an item, even if it tries.

The example reads lab results from report text. The same shape fits invoices,
contracts, logs: anywhere a wrong fact is worse than a plain explanation.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Test:
    id: str
    names: tuple[str, ...]  # synonyms as they appear in documents, lowercase
    units: frozenset[str]  # accepted unit class
    hard_limits: tuple[float, float]  # outside this, the value is an extraction error
    normal: tuple[float, float]


CATALOG = [
    Test("glucose_fasting", ("fasting glucose", "fbs", "glucose fasting"), frozenset({"mg/dl"}), (10, 800), (70, 100)),
    Test("hba1c", ("hba1c", "glycated haemoglobin", "glycated hemoglobin"), frozenset({"%"}), (2, 20), (4.0, 5.6)),
    Test("potassium", ("potassium", "k+"), frozenset({"meq/l", "mmol/l"}), (1.5, 9.0), (3.5, 5.1)),
]
LINE = re.compile(r"^\s*(?P<name>[A-Za-z][A-Za-z0-9+ ]*?)\s*[:\-]?\s*(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-z%/]+)", re.M)


@dataclass
class Fact:
    test_id: str
    value: float
    unit: str
    status: str  # "low" | "normal" | "high"
    source_line: str


@dataclass
class Report:
    facts: list[Fact] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)  # shown to the user, never sent to the model
    explanations: dict[str, str] = field(default_factory=dict)
    dropped_from_model: list[str] = field(default_factory=list)  # model output that didn't match a fact


def extract(text: str, catalog: list[Test] = CATALOG) -> Report:
    by_name = {n: t for t in catalog for n in t.names}
    report = Report()
    for m in LINE.finditer(text):
        test = by_name.get(m["name"].strip().lower())
        if test is None:
            continue
        value, unit, line = float(m["value"]), m["unit"].lower(), m.group(0).strip()
        if unit not in test.units:
            report.rejected.append(f"{line}: unit {unit!r} is not valid for {test.id}")
        elif not test.hard_limits[0] <= value <= test.hard_limits[1]:
            report.rejected.append(f"{line}: {value} is outside what is physically possible; check the original")
        else:
            lo, hi = test.normal
            status = "low" if value < lo else "high" if value > hi else "normal"
            report.facts.append(Fact(test.id, value, unit, status, line))
    return report


PROMPT = """You explain results that were already extracted and validated by another system.
Do not re-extract, change or add values. For each test_id below, explain in plain language
what the result means. Reply as JSON: {{"<test_id>": {{"status": "<status as given>", "explanation": "..."}}}}.

{facts}"""


def explain(report: Report, llm: Callable[[str], str]) -> Report:
    if not report.facts:
        return report
    payload = json.dumps([{"test_id": f.test_id, "value": f.value, "unit": f.unit, "status": f.status}
                          for f in report.facts], indent=1)
    try:
        reply = json.loads(llm(PROMPT.format(facts=payload)))
    except json.JSONDecodeError:
        reply = {}
    # Reconcile: the extraction is the source of truth. "Only explain" in the prompt is a
    # request; this is the guarantee.
    facts = {f.test_id: f for f in report.facts}
    for test_id, item in (reply if isinstance(reply, dict) else {}).items():
        fact = facts.get(test_id)
        if fact is None:
            report.dropped_from_model.append(f"{test_id}: not in the extraction (invented)")
        elif not isinstance(item, dict) or item.get("status") != fact.status:
            report.dropped_from_model.append(f"{test_id}: model disagreed with status {fact.status!r}")
        else:
            report.explanations[test_id] = str(item.get("explanation", ""))
    return report
