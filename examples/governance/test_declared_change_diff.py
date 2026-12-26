import pytest

from governance.declared_change_diff import (
    Snapshot,
    SnapshotTampered,
    UndeclaredChange,
    apply_if_clean,
    reconcile,
)

# A freight manifest an agent is asked to clean: fix units, merge a duplicate line.
MANIFEST = [
    {"id": "L1", "item": "Steel brackets", "weight": "120 kg", "hazmat_class": ""},
    {"id": "L2", "item": "Lithium batteries, UN3480", "weight": "40kg", "hazmat_class": "9"},
    {"id": "L3", "item": "Paint, flammable", "weight": "55 KG", "hazmat_class": "3"},
    {"id": "L4", "item": "Steel brackets", "weight": "120 kg", "hazmat_class": ""},
]


def cleaned(**overrides):
    rows = [dict(r) for r in MANIFEST]
    rows[1]["weight"] = "40 kg"
    rows[2]["weight"] = "55 kg"
    del rows[3]  # duplicate of L1
    for idx, change in overrides.items():
        rows[int(idx[1:])].update(change)
    return rows


DECLARED = [
    {"op": "update", "id": "L2", "fields": ["weight"], "reason": "normalise unit spacing"},
    {"op": "update", "id": "L3", "fields": ["weight"], "reason": "normalise unit case"},
    {"op": "delete", "id": "L4", "reason": "exact duplicate of L1"},
]


def test_fully_declared_changes_are_applied():
    rows, rec = apply_if_clean(Snapshot(MANIFEST), cleaned(), DECLARED)
    assert rec.clean and not rec.needs_approval
    assert [r["id"] for r in rows] == ["L1", "L2", "L3"]


def test_a_silently_dropped_row_blocks_the_result():
    out = [r for r in cleaned() if r["id"] != "L2"]  # the agent quietly removed the battery line
    with pytest.raises(UndeclaredChange):
        apply_if_clean(Snapshot(MANIFEST), out, DECLARED[1:])
    rec = reconcile(Snapshot(MANIFEST), out, DECLARED[1:])
    assert ("delete", "L2", ()) in rec.undeclared


def test_a_silent_edit_is_caught_even_when_other_changes_are_declared():
    out = cleaned(i2={"item": "Paint"})  # shortened the description it was only asked to re-unit
    rec = reconcile(Snapshot(MANIFEST), out, DECLARED)
    assert rec.undeclared == [("update", "L3", ("item",))]
    assert not rec.clean


def test_a_declared_change_that_did_not_happen_is_reported():
    out = [dict(r) for r in MANIFEST]  # the agent returned its input unchanged
    rec = reconcile(Snapshot(MANIFEST), out, DECLARED)
    assert rec.phantom == [("delete", "L4"), ("update", "L2"), ("update", "L3")]


def test_protected_fields_are_held_for_a_person_even_when_declared():
    out = cleaned(i1={"hazmat_class": ""})
    declared = DECLARED + [{"op": "update", "id": "L2", "fields": ["hazmat_class"], "reason": "looks like a typo"}]
    snap = Snapshot(MANIFEST)
    rows, rec = apply_if_clean(snap, out, declared, protected={"hazmat_class"})
    assert rec.needs_approval == [("update", "L2", ("hazmat_class",))]
    assert rows == MANIFEST  # input kept until approved


def test_deleting_a_row_that_carries_a_protected_value_needs_approval():
    out = [r for r in cleaned() if r["id"] != "L3"]
    declared = DECLARED + [{"op": "delete", "id": "L3", "reason": "unclear line"}]
    rec = reconcile(Snapshot(MANIFEST), out, declared, protected={"hazmat_class"})
    assert ("delete", "L3", ("hazmat_class",)) in rec.needs_approval
    assert "L4" not in [k for _, k, _ in rec.needs_approval]  # its hazmat_class is empty


def test_a_declaration_without_a_reason_is_refused():
    declared = [dict(d) for d in DECLARED]
    declared[2]["reason"] = "  "
    assert not reconcile(Snapshot(MANIFEST), cleaned(), declared).clean


def test_duplicate_keys_in_the_output_are_refused():
    out = cleaned() + [dict(MANIFEST[0])]
    rec = reconcile(Snapshot(MANIFEST), out, DECLARED)
    assert any("duplicate" in p for p in rec.problems)


def test_reordering_rows_is_not_a_change():
    out = list(reversed(cleaned()))
    assert reconcile(Snapshot(MANIFEST), out, DECLARED).clean


def test_a_tampered_snapshot_is_detected():
    snap = Snapshot(MANIFEST)
    snap.rows.pop(1)  # something rewrote the "pristine" copy so the diff would look clean
    with pytest.raises(SnapshotTampered):
        reconcile(snap, cleaned(), DECLARED)


def test_mutating_the_caller_input_after_the_snapshot_does_not_change_the_baseline():
    rows = [dict(r) for r in MANIFEST]
    snap = Snapshot(rows)
    rows[1]["hazmat_class"] = ""  # the agent edits the list it was given in place
    snap.verify()
    assert snap.rows[1]["hazmat_class"] == "9"
