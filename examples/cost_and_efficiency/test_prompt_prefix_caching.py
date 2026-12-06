import pytest

from common.fakes import FakeClock
from cost_and_efficiency.prompt_prefix_caching import (
    PrefixCache,
    Prompt,
    first_difference,
    lint_prefix,
    render,
)

TOOLS = [
    {"name": "search_orders", "description": "Find orders", "input_schema": {"type": "object", "properties": {}}},
    {"name": "issue_refund", "description": "Refund an order", "input_schema": {"properties": {}, "type": "object"}},
]
SYSTEM = "You are Acme's support assistant. " + "Policy detail. " * 600  # a long, stable preamble


def words(text):
    return len(text.split())


def make_cache(**kw):
    clock = FakeClock()
    return PrefixCache(count_tokens=words, min_tokens=500, clock=clock, **kw), clock


def test_second_request_with_the_same_prefix_reads_from_cache():
    cache, _ = make_cache()
    first = cache.request(render(TOOLS, SYSTEM, [], "Where is order 1?"))
    second = cache.request(render(TOOLS, SYSTEM, [], "Can I get a refund?"))
    assert first.cache_write > 0 and first.cache_read == 0
    assert second.cache_read == first.cache_write and second.cache_write == 0


def test_timestamp_in_the_system_prompt_makes_every_request_miss():
    cache, clock = make_cache()
    for minute in range(5):
        stamped = f"Current time: 2026-11-29 10:{minute:02d}. " + SYSTEM
        cache.request(render(TOOLS, stamped, [], "hi"))
        clock.advance(60)
    assert cache.hit_rate == 0.0


def test_moving_the_timestamp_after_the_prefix_restores_hits():
    cache, clock = make_cache()
    for minute in range(5):
        cache.request(render(TOOLS, SYSTEM, [], "hi", context=f"Current time: 2026-11-29 10:{minute:02d}"))
        clock.advance(60)
    assert cache.hit_rate == pytest.approx(0.8)  # one write, four reads


def test_tool_order_and_key_order_do_not_change_the_prefix():
    shuffled = [dict(reversed(list(t.items()))) for t in reversed(TOOLS)]
    assert render(TOOLS, SYSTEM, [], "a").prefix == render(shuffled, SYSTEM, [], "b").prefix


def test_entries_expire_after_ttl_but_reads_keep_them_alive():
    cache, clock = make_cache(ttl_s=300)
    prompt = render(TOOLS, SYSTEM, [], "q")
    cache.request(prompt)
    for _ in range(5):
        clock.advance(240)  # under the TTL each time: every read refreshes it
        assert cache.request(prompt).cache_read > 0
    clock.advance(301)
    assert cache.request(prompt).cache_write > 0


def test_short_prefixes_are_silently_not_cached():
    cache, _ = make_cache()
    short = render(TOOLS, "Be brief.", [], "q")
    cache.request(short)
    usage = cache.request(short)
    assert usage.cache_read == 0 and usage.cache_write == 0 and usage.uncached > 0


def test_caching_pays_off_from_the_second_request():
    cache, _ = make_cache()
    prompts = [render(TOOLS, SYSTEM, [], f"question {i}") for i in range(10)]
    cached_cost = sum(cache.request(p).cost() for p in prompts)
    uncached_cost = sum(words(p.text) for p in prompts)
    assert cached_cost < 0.25 * uncached_cost


def test_lint_flags_volatile_values_in_the_prefix():
    findings = lint_prefix("Now: 2026-11-29T10:01. session_id=abc. trace 3f2b1c4d-1a2b-4c3d-8e9f-0a1b2c3d4e5f")
    assert [f.split(":")[0] for f in findings] == ["timestamp", "uuid", "per-request id"]
    assert lint_prefix(render(TOOLS, SYSTEM, [], "q").prefix) == []


def test_first_difference_points_at_what_broke_the_prefix():
    a = Prompt("tools... system: today is Monday. rules...", "")
    b = Prompt("tools... system: today is Tuesday. rules...", "")
    diff = first_difference(a.prefix, b.prefix)
    assert diff.startswith("byte 26") and "Monday" in diff and "Tuesday" in diff
    assert first_difference(a.prefix, a.prefix) is None
