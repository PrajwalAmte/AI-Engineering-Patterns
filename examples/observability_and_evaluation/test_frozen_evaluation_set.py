import pytest

from observability_and_evaluation.frozen_evaluation_set import (
    Leak, LooksBudgetSpent, LooksLedger, TamperedAfterFreeze, freeze, score,
)

CASES = {
    "c1": ("Hotel Sunrise, Goa", True),
    "c2": ("Beach Shack, Goa", False),
    "c3": ("Hotel Moon, Delhi", True),
    "c4": ("Cafe Blue, Delhi", False),
}
@pytest.fixture
def ledger(tmp_path):
    return LooksLedger(tmp_path / "looks.json")


PREDICT = {"Hotel Sunrise, Goa": 0.9, "Beach Shack, Goa": 0.2, "Hotel Moon, Delhi": 0.4, "Cafe Blue, Delhi": 0.1}


def test_scores_the_frozen_cases_with_the_frozen_threshold(ledger):
    f = freeze(CASES, {"match": 0.5}, training_texts=["Old Pier Inn"])
    r = score(f, PREDICT.__getitem__, ledger)
    assert r["precision"] == 1.0 and r["recall"] == 0.5 and r["n"] == 4


def test_a_case_that_is_also_training_data_is_a_leak_even_if_spelled_differently(ledger):
    with pytest.raises(Leak):
        freeze(CASES, {"match": 0.5}, training_texts=["hotel   sunrise,  GOA!"])


def test_changing_a_threshold_after_seeing_nothing_still_breaks_the_seal(ledger):
    f = freeze(CASES, {"match": 0.5}, training_texts=[])
    f.thresholds["match"] = 0.35  # tuned to flatter the model
    with pytest.raises(TamperedAfterFreeze):
        score(f, PREDICT.__getitem__, ledger)


def test_adding_or_removing_a_case_breaks_the_seal(ledger):
    f = freeze(CASES, {"match": 0.5}, training_texts=[])
    del f.cases["c2"]
    with pytest.raises(TamperedAfterFreeze):
        score(f, PREDICT.__getitem__, ledger)


def test_scoring_more_often_than_budgeted_is_refused(ledger):
    f = freeze(CASES, {"match": 0.5}, training_texts=[], max_looks=2)
    score(f, PREDICT.__getitem__, ledger)
    score(f, PREDICT.__getitem__, ledger)
    with pytest.raises(LooksBudgetSpent):
        score(f, PREDICT.__getitem__, ledger)
    assert len(ledger.history(f.sealed)) == 2


def test_relabelling_a_case_after_the_freeze_breaks_the_seal(ledger):
    f = freeze(CASES, {"match": 0.5}, training_texts=[])
    f.cases["c3"] = ("Hotel Moon, Delhi", False)  # "the model was right, the label was wrong"
    with pytest.raises(TamperedAfterFreeze):
        score(f, PREDICT.__getitem__, ledger)


def test_the_looks_budget_survives_a_restart(tmp_path):
    f = freeze(CASES, {"match": 0.5}, training_texts=[])
    score(f, PREDICT.__getitem__, LooksLedger(tmp_path / "looks.json"))
    # A new process, or a colleague's notebook, opens the same ledger file.
    with pytest.raises(LooksBudgetSpent):
        score(f, PREDICT.__getitem__, LooksLedger(tmp_path / "looks.json"))
