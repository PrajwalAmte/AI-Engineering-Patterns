from dataclasses import replace
from datetime import date

from data_patterns.dataset_provenance_manifest import (
    ProvenanceRegistry,
    Record,
    Source,
    affected_by,
    verify,
)

TODAY = date(2026, 12, 19)


def registry():
    reg = ProvenanceRegistry(license_allowlist={"train": {"CC-BY-4.0", "internal"}, "eval": {"CC-BY-4.0", "internal", "vendor-contract-17"}})
    reg.register(Source("own-questions", "internal authoring tool", "internal", frozenset({"train", "eval"})))
    reg.register(Source("open-physics", "openly licensed physics problem set", "CC-BY-4.0", frozenset({"train", "eval"})))
    reg.register(Source("vendor-bank", "vendor question bank, contract 17", "vendor-contract-17", frozenset({"eval"}), expires=date(2027, 6, 30)))
    reg.register(Source("old-partner", "partner exam archive", "internal", frozenset({"train"}), expires=date(2026, 12, 1)))
    reg.register(Source("forum-scrape", "student forum crawl", "CC-BY-NC-4.0", frozenset({"train"})))
    return reg


RECORDS = [
    Record("q1", "own-questions", "A ball is dropped from 20 m. How long does it fall?"),
    Record("q2", "open-physics", "Two resistors of 4 ohm and 6 ohm are in series. Total resistance?"),
    Record("q3", "vendor-bank", "A car accelerates at 3 m/s^2 for 5 s from rest. Final speed?"),
    Record("q4", "old-partner", "State Newton's third law with an example."),
    Record("q5", "unknown-drive", "What is the unit of capacitance?"),
]


def test_train_build_includes_only_registered_cleared_unexpired_sources():
    build = registry().build(RECORDS, "train", TODAY)
    assert {row["record_id"] for row in build.rows} == {"q1", "q2"}
    assert "vendor-contract-17 is not cleared for train" in build.rejected["q3"]  # eval-only vendor bank
    assert "expired" in build.rejected["q4"]
    assert "unregistered" in build.rejected["q5"]


def test_eval_build_can_use_the_eval_only_source():
    build = registry().build(RECORDS, "eval", TODAY)
    assert "q3" in {row["record_id"] for row in build.rows}


def test_licence_not_cleared_for_the_use_is_refused():
    records = [Record("f1", "forum-scrape", "How do I find the period of a pendulum?")]
    build = registry().build(records, "train", TODAY)
    assert build.rows == []
    assert "CC-BY-NC-4.0 is not cleared for train" in build.rejected["f1"]


def test_expiry_is_checked_on_the_build_date_not_the_registration_date():
    reg = registry()
    assert "q3" in {r["record_id"] for r in reg.build(RECORDS, "eval", date(2027, 6, 29)).rows}
    assert "expired" in reg.build(RECORDS, "eval", date(2027, 6, 30)).rejected["q3"]


def test_laundered_copy_under_a_permissive_source_is_refused():
    # The same forum post was pasted into the internal authoring tool, reformatted.
    records = [
        Record("f1", "forum-scrape", "How do I find the period of a pendulum?"),
        Record("q9", "own-questions", "How do I find the   period of a pendulum?\n"),
    ]
    build = registry().build(records, "train", TODAY)
    assert build.rows == []
    assert "same content as a refused record from forum-scrape" in build.rejected["q9"]


def test_duplicate_content_is_included_once():
    records = [RECORDS[0], replace(RECORDS[0], record_id="q1-copy")]
    build = registry().build(records, "train", TODAY)
    assert len(build.rows) == 1
    assert build.rejected["q1-copy"] == "duplicate content"


def test_dataset_hash_ignores_order_and_changes_with_any_content():
    reg = registry()
    a = reg.build(RECORDS, "train", TODAY)
    b = reg.build(list(reversed(RECORDS)), "train", TODAY)
    assert a.dataset_hash == b.dataset_hash
    edited = [replace(RECORDS[0], text="A ball is dropped from 30 m. How long does it fall?")] + RECORDS[1:]
    assert reg.build(edited, "train", TODAY).dataset_hash != a.dataset_hash


def test_verify_finds_records_edited_or_lost_after_the_build():
    build = registry().build(RECORDS, "train", TODAY)
    stored = [replace(RECORDS[0], text="edited in place"), *RECORDS[2:]]  # q1 edited, q2 lost
    assert sorted(verify(build, stored)) == ["q1", "q2"]
    assert verify(build, RECORDS) == []


def test_takedown_finds_every_dataset_that_used_the_source():
    reg = registry()
    builds = {
        "tutor-train-2026-11": reg.build(RECORDS, "train", TODAY),
        "tutor-eval-2026-11": reg.build(RECORDS, "eval", TODAY),
    }
    assert affected_by(builds, "vendor-bank") == ["tutor-eval-2026-11"]
    assert affected_by(builds, "own-questions") == ["tutor-eval-2026-11", "tutor-train-2026-11"]
