import pytest

from governance.suggest_edit_commit import Ledger

MEAL = {"food": "paneer tikka", "portion_g": 200, "calories": 520}


def test_a_draft_is_not_a_record_until_the_person_commits():
    ledger = Ledger()
    draft = ledger.suggest("photo-1", MEAL, "vision-v3")
    assert ledger.records == []
    ledger.discard(draft.id)
    assert ledger.records == [] and ledger.pairs == []


def test_commit_records_per_field_outcomes():
    ledger = Ledger()
    draft = ledger.suggest("photo-1", MEAL, "vision-v3")
    record = ledger.commit(draft.id, {"food": "paneer tikka", "portion_g": 150, "calories": 390, "meal": "dinner"})
    assert record.field_outcomes == {"food": "accepted", "portion_g": "edited", "calories": "edited", "meal": "added"}


def test_a_draft_cannot_be_committed_twice():
    ledger = Ledger()
    draft = ledger.suggest("photo-1", MEAL, "vision-v3")
    ledger.commit(draft.id, MEAL)
    with pytest.raises(KeyError):
        ledger.commit(draft.id, MEAL)


def test_acceptance_and_numeric_error_per_field():
    ledger = Ledger()
    for kept_calories in (520, 400, 650, 520):
        d = ledger.suggest("photo", MEAL, "vision-v3")
        ledger.commit(d.id, {**MEAL, "calories": kept_calories})
    assert ledger.acceptance() == {"calories": 0.5, "food": 1.0, "portion_g": 1.0}
    assert ledger.numeric_error("calories") == pytest.approx(0.2, abs=0.01)


def test_edits_become_labelled_pairs():
    ledger = Ledger()
    d = ledger.suggest("photo-9", MEAL, "vision-v3")
    ledger.commit(d.id, {**MEAL, "food": "chicken tikka"})
    pair = ledger.pairs[0]
    assert pair["source"] == "photo-9" and pair["model"]["food"] == "paneer tikka"
    assert pair["human"]["food"] == "chicken tikka" and pair["model_version"] == "vision-v3"


def test_a_drop_in_acceptance_is_flagged():
    ledger = Ledger()
    for i in range(70):
        d = ledger.suggest("photo", MEAL, "vision-v3" if i < 50 else "vision-v4")
        ledger.commit(d.id, MEAL if i < 50 or i % 2 else {**MEAL, "food": "something else"})
    assert ledger.drifted("food") and not ledger.drifted("calories")
