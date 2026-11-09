import pytest

from governance.reversible_auto_decision import AutoDecider


def make():
    applied, reverted = [], []
    d = AutoDecider(apply=lambda c, o: applied.append((c, o)), revert=lambda c, o: reverted.append((c, o)))
    return d, applied, reverted


def test_clear_cases_are_decided_and_applied():
    d, applied, _ = make()
    assert d.decide("a", [0.97]).action == "accept"
    assert d.decide("b", [0.02]).action == "reject"
    assert applied == [("a", "accept"), ("b", "reject")]


def test_the_doubtful_middle_goes_to_a_person_and_changes_nothing():
    d, applied, _ = make()
    out = d.decide("c", [0.5])
    assert out.action == "review" and applied == [] and d.ledger == {}


def test_reads_that_disagree_are_not_averaged_into_a_decision():
    d, applied, _ = make()
    out = d.decide("e", [0.99, 0.60])  # the mean would be 0.795, but the point is they disagree
    assert out.action == "review" and "disagree" in out.reason and applied == []
    assert d.decide("f", [0.99, 0.98]).action == "accept"


def test_every_decision_records_the_rule_that_made_it():
    d, *_ = make()
    out = d.decide("a", [0.95])
    assert out.decision.rule == "score >= accept_at" and d.ledger[out.decision.id].case == "a"


def test_undo_reverts_once_and_blocks_automatic_redecision():
    d, _, reverted = make()
    first = d.decide("a", [0.95]).decision
    d.undo(first.id)
    d.undo(first.id)  # undoing twice must not revert twice
    assert reverted == [("a", "accept")]
    again = d.decide("a", [0.99])
    assert again.action == "review" and "undid" in again.reason


def test_a_failed_apply_leaves_no_decision_in_the_ledger():
    def broken(case, outcome):
        raise ConnectionError("downstream write failed")

    d = AutoDecider(apply=broken)
    with pytest.raises(ConnectionError):
        d.decide("a", [0.97])
    assert d.ledger == {}


def test_no_scores_goes_to_a_person():
    d, applied, _ = make()
    assert d.decide("a", []).action == "review" and applied == []
