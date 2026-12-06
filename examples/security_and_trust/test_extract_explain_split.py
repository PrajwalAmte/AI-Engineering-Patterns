import json

from common.fakes import ScriptedLLM
from security_and_trust.extract_explain_split import explain, extract

REPORT_TEXT = """
Patient: A. Rao        Date: 02/11/2026
Fasting Glucose: 112 mg/dL      (70 - 100)
Glycated Haemoglobin  5.9 %     (4.0 - 5.6)
Potassium - 22 mEq/L            (3.5 - 5.1)
Notes: fasting sample
"""


def test_facts_come_from_the_document_not_the_model():
    report = extract(REPORT_TEXT)
    assert [(f.test_id, f.value, f.status) for f in report.facts] == [
        ("glucose_fasting", 112.0, "high"),
        ("hba1c", 5.9, "high"),
    ]


def test_impossible_values_are_rejected_and_shown_not_explained():
    report = extract(REPORT_TEXT)
    assert len(report.rejected) == 1 and "Potassium - 22" in report.rejected[0]
    llm = ScriptedLLM(["{}"])
    explain(report, llm)
    assert "potassium" not in llm.calls[0]


def test_wrong_unit_class_is_rejected():
    report = extract("Fasting Glucose: 6.2 mmol/L")
    assert report.facts == [] and "unit 'mmol/l'" in report.rejected[0]


def test_model_cannot_change_values_flip_statuses_or_add_tests():
    reply = json.dumps({
        "glucose_fasting": {"status": "high", "explanation": "Above the fasting range."},
        "hba1c": {"status": "normal", "explanation": "Looks fine."},  # flipped status
        "vitamin_d": {"status": "low", "explanation": "You need sun."},  # invented test
    })
    report = explain(extract(REPORT_TEXT), ScriptedLLM([reply]))
    assert report.explanations == {"glucose_fasting": "Above the fasting range."}
    assert [f.value for f in report.facts] == [112.0, 5.9]  # untouched
    assert any("vitamin_d" in d for d in report.dropped_from_model)
    assert any("hba1c" in d for d in report.dropped_from_model)


def test_the_model_never_sees_raw_text():
    llm = ScriptedLLM(["{}"])
    explain(extract(REPORT_TEXT), llm)
    assert "A. Rao" not in llm.calls[0] and "02/11/2026" not in llm.calls[0]


def test_unparseable_reply_leaves_facts_intact_without_explanations():
    report = explain(extract(REPORT_TEXT), ScriptedLLM(["Sure! Here's what your results mean..."]))
    assert len(report.facts) == 2 and report.explanations == {}
