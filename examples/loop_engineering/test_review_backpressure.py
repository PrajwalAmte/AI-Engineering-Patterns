import pytest

from common.fakes import FakeClock
from loop_engineering.review_backpressure import Backpressure, LoopLimits, ReviewGate, throughput


def gate(clock=None, shared_limit=100):
    return ReviewGate(
        loops={
            "strings-fr": LoopLimits(limit=3, resume_below=1, max_age_s=3600),
            "strings-de": LoopLimits(limit=3, resume_below=1),
        },
        shared_limit=shared_limit,
        clock=clock or FakeClock(),
    )


def test_loop_pauses_at_its_limit_and_submit_is_refused():
    g = gate()
    for i in range(3):
        g.submit("strings-fr", f"pr-{i}")
    assert not g.may_produce("strings-fr").allowed
    with pytest.raises(Backpressure, match="3 items waiting"):
        g.submit("strings-fr", "pr-3")
    assert g.open_count("strings-fr") == 3


def test_resumes_only_after_draining_below_the_resume_mark():
    g = gate()
    for i in range(3):
        g.submit("strings-fr", f"pr-{i}")
    assert not g.may_produce("strings-fr").allowed

    g.resolve("pr-0", "merged")  # 2 open: below the limit, but above resume_below
    assert not g.may_produce("strings-fr").allowed, "no flapping at the limit"

    g.resolve("pr-1", "rejected")  # 1 open: at resume_below
    assert g.may_produce("strings-fr").allowed
    assert ("strings-fr", "resumed", "1 open") in g.log


def test_shared_reviewer_limit_holds_even_when_each_loop_is_under_its_own():
    g = gate(shared_limit=4)
    g.submit("strings-fr", "fr-1")
    g.submit("strings-fr", "fr-2")
    g.submit("strings-de", "de-1")
    g.submit("strings-de", "de-2")
    decision = g.may_produce("strings-de")
    assert not decision.allowed
    assert "across all loops" in decision.reason


def test_a_stale_queue_pauses_the_loop_even_under_the_count_limit():
    clock = FakeClock()
    g = gate(clock)
    g.submit("strings-fr", "pr-1")
    clock.advance(3601)  # nobody has looked at it for over an hour
    decision = g.may_produce("strings-fr")
    assert not decision.allowed
    assert "oldest item has waited" in decision.reason


def test_auto_merged_work_does_not_use_review_capacity():
    g = gate()
    for i in range(10):
        g.submit_auto_merged("strings-fr", f"auto-{i}")
    assert g.open_count() == 0
    assert g.may_produce("strings-fr").allowed


def test_reconcile_drops_items_closed_outside_the_loop():
    g = gate()
    for i in range(3):
        g.submit("strings-fr", f"pr-{i}")
    assert not g.may_produce("strings-fr").allowed
    # A reviewer closed two PRs in the web UI and the webhook never arrived.
    gone = g.reconcile(actually_open=["pr-2"])
    assert sorted(gone) == ["pr-0", "pr-1"]
    assert g.may_produce("strings-fr").allowed


def test_kill_switch_overrides_an_empty_queue_and_is_lifted_only_by_hand():
    g = gate()
    g.kill("strings-fr", "glossary change pending, by maria")
    assert not g.may_produce("strings-fr").allowed
    with pytest.raises(Backpressure, match="stopped by hand"):
        g.submit("strings-fr", "pr-1")
    assert g.may_produce("strings-de").allowed, "other loops keep running"
    g.unkill("strings-fr")
    assert g.may_produce("strings-fr").allowed


def test_duplicate_submission_is_refused():
    g = gate()
    g.submit("strings-fr", "pr-1")
    with pytest.raises(ValueError):
        g.submit("strings-fr", "pr-1")


def test_resume_mark_must_be_below_the_limit():
    with pytest.raises(ValueError):
        LoopLimits(limit=3, resume_below=3)


def test_throughput_scales_with_auto_merge_ratio_not_review_capacity():
    assert throughput(77, 0.23) == pytest.approx(100)
    assert throughput(77, 0.615) == pytest.approx(200, rel=0.01)
    with pytest.raises(ValueError):
        throughput(10, 1.0)
