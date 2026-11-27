"""`cadmcp.server.mismatches`: invariant 1's teeth, and the false positive they used to have.

The scar is from 2026-11-27, found by the first live write this project ever did. The check
compared the live value against what a fresh dry run *proposed next*, which asks "would
re-running this writer do more work?". For any writer that is not idempotent the answer is
always yes, so

    ops.modify(e, {"TextString": e.TextString + " MARK"})

came back `ok: false` with

    SIDECAR INCOMPLETE: handles ['A1D8'] still differ after applying, so something changed
    that was not recorded through ops.

on a write that had landed exactly as recorded. Append, increment, nudge-by-a-delta and
renumber are all ordinary drafting edits, so this was not an edge case; and a guard that fires
on correct work is worse than a narrower one, because it trains a caller to ignore the one
flag that matters most.

These run without AutoCAD. The live suite covers the same ground against a real drawing, but
the regression has to be catchable on a machine that has no AutoCAD at all -- that is the
whole reason the comparison is a function and not six lines inside `cad_modify`.
"""
from __future__ import annotations

from cadmcp.server import mismatches


def modify(handle: str, before: dict, after: dict) -> dict:
    return {"kind": "modify", "handle": handle, "before": before, "after": after}


# ------------------------------------------------------------------ the false positive
def test_a_non_idempotent_writer_is_not_a_mismatch():
    """The regression. Appending proposes a further append forever; that says nothing about
    whether the first one landed."""
    applied = [modify("A1", {"TextString": "N"}, {"TextString": "N MARK"})]
    #: Re-running reads the live value (N MARK) and proposes appending again.
    reread = [modify("A1", {"TextString": "N MARK"}, {"TextString": "N MARK MARK"})]

    assert mismatches(applied, reread) == []


def test_an_incrementing_writer_is_not_a_mismatch():
    applied = [modify("A2", {"attr.DETNUM": "03"}, {"attr.DETNUM": "04"})]
    reread = [modify("A2", {"attr.DETNUM": "04"}, {"attr.DETNUM": "05"})]

    assert mismatches(applied, reread) == []


def test_a_nudge_by_a_delta_is_not_a_mismatch():
    applied = [modify("A3", {"InsertionPoint": [0.0, 0.0]},
                      {"InsertionPoint": [1.0, 0.0]})]
    reread = [modify("A3", {"InsertionPoint": [1.0, 0.0]},
                     {"InsertionPoint": [2.0, 0.0]})]

    assert mismatches(applied, reread) == []


def test_an_idempotent_writer_is_not_a_mismatch_either():
    applied = [modify("A4", {"Layer": "OLD"}, {"Layer": "NEW"})]
    reread = [modify("A4", {"Layer": "NEW"}, {"Layer": "NEW"})]

    assert mismatches(applied, reread) == []


# ------------------------------------------------------------------ what it must still catch
def test_a_write_that_did_not_land_is_caught():
    """The case worth having: the sidecar says NEW, the drawing says OLD. Without this the
    undo record is a lie, because it would restore from a before that never applied."""
    applied = [modify("B1", {"Layer": "OLD"}, {"Layer": "NEW"})]
    reread = [modify("B1", {"Layer": "OLD"}, {"Layer": "NEW"})]

    out = mismatches(applied, reread)

    assert len(out) == 1
    assert out[0] == {"handle": "B1", "property": "Layer",
                      "recorded": "NEW", "found": "OLD"}


def test_something_else_moved_the_value_afterwards():
    applied = [modify("B2", {"TextString": "A"}, {"TextString": "B"})]
    reread = [modify("B2", {"TextString": "SOMETHING ELSE"}, {"TextString": "B"})]

    out = mismatches(applied, reread)
    assert out[0]["found"] == "SOMETHING ELSE"
    assert out[0]["recorded"] == "B"


def test_the_report_names_the_property_not_just_the_handle():
    """An entity with eight recorded properties and one wrong one is a specific problem, and
    a bare handle list makes the reader go and find out which."""
    applied = [modify("B3", {"Layer": "OLD", "TextString": "A"},
                      {"Layer": "NEW", "TextString": "B"})]
    reread = [modify("B3", {"Layer": "NEW", "TextString": "A"},
                    {"Layer": "NEW", "TextString": "B"})]

    out = mismatches(applied, reread)
    assert len(out) == 1
    assert out[0]["property"] == "TextString"


def test_every_mismatched_property_is_reported():
    applied = [modify("B4", {"Layer": "O", "Height": 1.0}, {"Layer": "N", "Height": 2.0})]
    reread = [modify("B4", {"Layer": "O", "Height": 1.0}, {"Layer": "N", "Height": 2.0})]

    assert {m["property"] for m in mismatches(applied, reread)} == {"Layer", "Height"}


# ------------------------------------------------------------------ the other op kinds
def test_creates_and_deletes_do_not_participate():
    """A `create` has no `before`, and a `delete`'s `before` is a restore spec rather than a
    set of property values -- comparing either against a recorded `after` is meaningless."""
    applied = [{"kind": "create", "handle": "C1", "before": None,
                "after": {"spec": {"kind": "Line", "layer": "L"}}},
               {"kind": "delete", "handle": "C2",
                "before": {"restore": {"kind": "Line"}}, "after": None}]

    assert mismatches(applied, list(applied)) == []


def test_a_property_never_recorded_is_not_reported():
    """Only what the sidecar CLAIMS is checked. A property the writer touches but never
    recorded has no recorded value to disagree with, and `docs/INVARIANTS.md` says so rather
    than implying a coverage this cannot have."""
    applied = [modify("D1", {"Layer": "OLD"}, {"Layer": "NEW"})]
    reread = [modify("D1", {"Layer": "NEW", "Height": 9.0}, {"Layer": "NEW", "Height": 1.0})]

    assert mismatches(applied, reread) == []


def test_a_handle_absent_from_the_reread_is_not_reported():
    """Nothing was read back for it, which is not the same as reading back a wrong value."""
    applied = [modify("E1", {"Layer": "OLD"}, {"Layer": "NEW"})]

    assert mismatches(applied, []) == []


def test_no_ops_at_all_is_empty_not_an_error():
    assert mismatches([], []) == []
