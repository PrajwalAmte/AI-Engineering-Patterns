from common.fakes import ScriptedLLM
from retrieval_and_memory import intent_only_retrieval as mod
from retrieval_and_memory.intent_only_retrieval import Search

CATALOGUE = [
    {"id": 1, "name": "Alleppey", "region": "south", "month": "dec"},
    {"id": 2, "name": "Munnar", "region": "south", "month": "jan"},
    {"id": 3, "name": "Spiti", "region": "north", "month": "jun"},
]


def search(*replies):
    return Search(CATALOGUE, ScriptedLLM(list(replies)), fields=["region", "month"]), replies


def test_results_come_from_the_catalogue_only():
    s, _ = search('{"region": "south"}')
    result = s.ask("somewhere in the south")
    assert [r["name"] for r in result.rows] == ["Alleppey", "Munnar"]


def test_a_model_that_names_a_place_cannot_add_one():
    # The model tries to answer instead of filtering. Unknown fields and values are discarded.
    s, _ = search('{"place": "Atlantis", "region": "atlantic", "answer": "Go to Atlantis"}')
    result = s.ask("best place to go")
    assert result.rows == []
    assert "could not" in result.note


def test_nothing_matching_is_reported_not_padded():
    s, _ = search('{"region": "north", "month": "dec"}')
    result = s.ask("north in december")
    assert result.rows == [] and "Nothing" in result.note


def test_the_same_question_is_parsed_once():
    s, _ = search('{"month": "jun"}')
    s.ask("What about June?")
    s.ask("what about june")  # same words, different case and punctuation
    assert len(s.llm.calls) == 1


def test_a_new_prompt_version_reads_the_question_again(monkeypatch):
    s, _ = search('{"month": "jun"}')
    s.ask("june")
    monkeypatch.setattr(mod, "PROMPT_VERSION", 2)
    s.ask("june")
    assert len(s.llm.calls) == 2


def test_the_prompt_lists_only_values_the_catalogue_has():
    s, _ = search('{"month": "jun"}')
    s.ask("june")
    assert "['dec', 'jan', 'jun']" in s.llm.calls[0]


def test_a_failed_parse_is_not_cached():
    s, _ = search("upstream timeout", '{"month": "jun"}')
    assert "could not" in s.ask("june").note
    assert [r["name"] for r in s.ask("june").rows] == ["Spiti"]
    assert len(s.llm.calls) == 2
