from common.fakes import ScriptedLLM
from security_and_trust.closed_vocabulary_output import Choice, Choices, Number, ask, parse

SPEC = {
    "month": Choice(frozenset({"jan", "feb", "mar"})),
    "themes": Choices(frozenset({"beach", "hills", "food"}), max_items=2),
    "hours": Number(0, 12),
}


def test_valid_values_pass_through():
    r = parse('{"month": "feb", "themes": ["beach"], "hours": 3}', SPEC)
    assert r.values == {"month": "feb", "themes": ["beach"], "hours": 3}
    assert r.dropped == []


def test_a_value_outside_the_set_is_dropped_not_repaired():
    r = parse('{"month": "february", "themes": ["beaches"]}', SPEC)
    assert r.values == {}  # "february" is close to "feb" and still refused
    assert len(r.dropped) == 2


def test_only_the_allowed_items_of_a_list_survive():
    r = parse('{"themes": ["beach", "casino", "hills", "food"]}', SPEC)
    assert r.values["themes"] == ["beach", "hills"]  # capped at max_items
    assert any("casino" in d for d in r.dropped)


def test_numbers_must_be_in_range_and_not_booleans():
    assert parse('{"hours": 99}', SPEC).values == {}
    assert parse('{"hours": true}', SPEC).values == {}
    assert parse('{"hours": 0}', SPEC).values == {"hours": 0}


def test_unknown_keys_are_ignored_and_reported():
    r = parse('{"month": "jan", "place": "Atlantis"}', SPEC)
    assert r.values == {"month": "jan"}
    assert r.dropped == ["place: not in the spec"]


def test_garbage_gives_an_empty_result_instead_of_an_exception():
    for raw in ["not json", "[1, 2]", "", None]:
        r = parse(raw, SPEC)
        assert r.values == {} and r.dropped


def test_ask_makes_one_call_and_puts_the_vocabulary_in_the_prompt():
    llm = ScriptedLLM(['{"month": "mar"}'])
    r = ask("somewhere warm in march", llm, SPEC)
    assert r.values == {"month": "mar"}
    assert len(llm.calls) == 1
    assert "['beach', 'food', 'hills']" in llm.calls[0]
