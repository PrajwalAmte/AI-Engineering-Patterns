import pytest

from common.fakes import FakeClock
from cost_and_efficiency.cache_aware_model_handoff import HandoffRouter, Price, Session, projected_cost

# Illustrative prices per million tokens, in the usual ratio: cached input at a tenth of input.
PRICES = {"strong": Price(5.0, 0.5, 25.0), "weak": Price(1.0, 0.1, 5.0)}
NEW, OUT = 2_000, 500  # tokens added per step of a tax-return assistant session


def session(clock=None):
    return Session(PRICES, clock or FakeClock(), cache_ttl=300)


def router(s, routine=False, **kw):
    return HandoffRouter(s, "strong", "weak", is_routine=lambda task: routine, **kw)


def test_a_warm_cache_bills_the_prefix_at_the_cached_rate():
    s = session()
    s.step("strong", 10_000, 0)
    assert s.step_cost("strong", 0, 0) == pytest.approx(10_000 * 0.5 / 1e6)
    assert s.step_cost("weak", 0, 0) == pytest.approx(10_000 * 1.0 / 1e6)  # other model: full price


def test_an_expired_cache_bills_the_full_prefix_again():
    clock = FakeClock()
    s = session(clock)
    s.step("strong", 10_000, 0)
    clock.advance(301)
    assert s.step_cost("strong", 0, 0) == pytest.approx(10_000 * 5.0 / 1e6)


def test_cache_write_premium_is_charged_on_a_cold_prefix():
    s = Session({"m": Price(4.0, 0.4, 20.0, cache_write_multiplier=1.25)}, FakeClock())
    assert s.step_cost("m", 1_000, 0) == pytest.approx(1_000 * 5.0 / 1e6)


def test_routine_tasks_start_and_stay_on_the_cheap_model():
    s = session()
    r = router(s, routine=True)
    for step in range(5):
        model = r.choose("copy last year's address", step, remaining=5 - step, new=NEW, out=OUT)
        s.step(model, NEW, OUT)
        assert model == "weak"
    assert s.handoffs == 0


def test_hard_tasks_warm_up_on_the_strong_model_then_hand_off_once():
    s = session()
    r = router(s, warmup_steps=3)
    models = []
    for step in range(20):
        model = r.choose("reconcile two brokerage statements", step, remaining=20 - step, new=NEW, out=OUT)
        s.step(model, NEW, OUT)
        models.append(model)
    assert models[:3] == ["strong"] * 3
    assert set(models[3:]) == {"weak"}
    assert s.handoffs == 1


def test_no_handoff_when_rebilling_a_long_prefix_outweighs_the_savings():
    s = session()
    s.step("strong", 150_000, 0)  # a long session, one step left
    r = router(s, warmup_steps=1)
    assert r.choose("task", step=5, remaining=1, new=NEW, out=OUT) == "strong"


def test_weak_model_step_inflation_can_cancel_a_handoff():
    s = session()
    s.step("strong", 30_000, 0)
    assert router(s, warmup_steps=1).choose("task", 5, remaining=4, new=NEW, out=OUT) == "weak"
    assert router(s, warmup_steps=1, weak_step_inflation=4.0).choose("task", 5, remaining=4, new=NEW, out=OUT) == "strong"


def test_an_expired_cache_makes_the_handoff_cheap():
    clock = FakeClock()
    s = session(clock)
    s.step("strong", 150_000, 0)
    r = router(s, warmup_steps=1)
    assert r.choose("task", 5, remaining=1, new=NEW, out=OUT) == "strong"
    clock.advance(600)  # the user went to find a receipt; the cache is gone either way
    assert r.choose("task", 5, remaining=1, new=NEW, out=OUT) == "weak"


def test_the_handoff_budget_is_never_exceeded():
    s = session()
    r = router(s, warmup_steps=1, max_handoffs=1)
    s.step(r.choose("task", 0, 20, NEW, OUT), NEW, OUT)
    s.step(r.choose("task", 1, 19, NEW, OUT), NEW, OUT)
    assert s.model == "weak" and s.handoffs == 1
    assert r.choose("task", 2, 18, NEW, OUT, struggling=True) == "weak"  # no switching back

    s2 = session()
    r2 = router(s2, warmup_steps=1, max_handoffs=2)
    s2.step(r2.choose("task", 0, 20, NEW, OUT), NEW, OUT)
    s2.step(r2.choose("task", 1, 19, NEW, OUT), NEW, OUT)
    assert r2.choose("task", 2, 18, NEW, OUT, struggling=True) == "strong"


def test_per_step_routing_that_flips_models_costs_more_than_never_switching():
    flip, stay = session(), session()
    for s in (flip, stay):
        s.step("strong", 20_000, 0)
    for step in range(20):
        flip.step("weak" if step % 2 == 0 else "strong", NEW, OUT)
        stay.step("strong", NEW, OUT)
    assert flip.cost > stay.cost


def test_projection_does_not_change_the_session():
    s = session()
    s.step("strong", 10_000, 0)
    before = (s.cost, s.context_tokens, s.model, s.handoffs)
    projected_cost(s, "weak", 5, NEW, OUT)
    assert (s.cost, s.context_tokens, s.model, s.handoffs) == before
