import pytest

from common.fakes import FakeClock
from inference_and_serving.quota_aware_model_pool import (
    BudgetExhausted, Busy, DailyQuotaSpent, Model, Pool, RateLimited,
)

DAY = 86_400


def pool(models, clock=None):
    clock = clock or FakeClock(0)
    return Pool(models, now=clock, day_of=lambda t: int(t // DAY),
                seconds_left_in_day=lambda t: DAY - (t % DAY)), clock


def model(name, per_day, per_minute=100, call=None):
    return Model(name, per_day, per_minute, call or (lambda p, n=name: f"{n}:{p}"))


def test_bulk_work_uses_the_roomy_model_and_quality_work_the_scarce_one():
    p, _ = pool([model("big", 1000), model("strong", 20)])
    assert p.complete("x")[0] == "big"
    assert p.complete("x", quality=True)[0] == "strong"


def test_a_model_with_no_allowance_left_is_skipped():
    p, _ = pool([model("strong", 1), model("big", 1000)])
    assert p.complete("a", quality=True)[0] == "strong"
    assert p.complete("b", quality=True)[0] == "big"


def test_allowance_resets_on_the_next_day():
    p, clock = pool([model("only", 1)])
    p.complete("a")
    with pytest.raises(BudgetExhausted) as e:
        p.complete("b")
    assert e.value.retry_after == DAY
    clock.advance(DAY)
    assert p.complete("c")[0] == "only"


def test_the_per_minute_limit_spaces_calls_and_reports_rate_limited():
    p, clock = pool([model("only", 1000, per_minute=2)])
    p.complete("a"); p.complete("b")
    with pytest.raises(RateLimited):
        p.complete("c")
    clock.advance(61)
    assert p.complete("d")[0] == "only"


def test_the_provider_saying_quota_is_gone_beats_our_own_count():
    def gone(_):
        raise DailyQuotaSpent()
    p, _ = pool([model("flaky", 1000, call=gone), model("backup", 1000)])
    assert p.complete("a", quality=True)[0] in {"flaky", "backup"}
    assert p.complete("b", quality=True)[0] == "backup"
    assert p.used[(0, "flaky")] == 1000


def test_a_busy_model_is_retried_then_replaced():
    attempts = []
    def busy(_):
        attempts.append(1)
        raise Busy()
    p, _ = pool([model("busy", 1000, call=busy), model("ok", 10)])
    assert p.complete("a", quality=False)[0] == "ok"
    assert len(attempts) == 2  # attempts per model


def test_a_failed_call_still_counts_against_the_allowance():
    def busy(_):
        raise Busy()
    p, _ = pool([model("busy", 5, call=busy)])
    with pytest.raises(Busy):
        p.complete("a")
    assert p.used[(0, "busy")] == 2
