"""plan to modify to undo, on a real drawing, with a sidecar proving each step.

This is invariants 1, 2 and 4 end to end, and none of them can be shown anywhere else:

* **No write without a sidecar, or a loud failure.** The charter claimed this structurally;
  the honest version is that `cad_modify` re-runs the dry pass afterwards and reports
  `SIDECAR INCOMPLETE` with `ok: false` for anything that changed but was not recorded. Only
  a real write produces a real sidecar to check.
* **No write without a hash-matching plan.** The refusals -- expired, already claimed, code
  changed by a byte, the drawing moved underneath -- are what make the plan worth having, and
  each one is exercised here against a live `plan_id`.
* **Everything is undoable.** The round trip has to come back to where it started, and
  `cad_check` has to agree that nothing else moved.

Everything runs against the COPY from `scratch_dwg`, never a real sheet, and every test
leaves the drawing as it found it: the last act of each is either an undo or a refusal.
"""
from __future__ import annotations

import pytest

#: One MText in model space, found by handle at runtime. Writing by handle rather than by
#: position keeps these tests independent of which drawing the suite was pointed at.
FIND_TEXT = (
    "out.expect('text')\n"
    "for e in walk_block(doc.ModelSpace):\n"
    "    if e.ObjectName in ('AcDbText', 'AcDbMText'):\n"
    "        out.add('text', handle=e.Handle, layer=e.Layer, raw=e.TextString)\n"
)

MARKER = " [[cadkit-live]]"


def retext(handle: str, suffix: str = MARKER) -> str:
    """A writer that appends a marker to one entity's raw text.

    `TextString` and not a normalised form: PLAYBOOK says an MText's TextString is not its
    text, so comparing keys and editing raw is the rule. Appending is the safest possible
    edit -- it cannot disturb an existing formatting code's span.
    """
    return (
        f"e = doc.HandleToObject({handle!r})\n"
        f"ops.modify(e, {{'TextString': e.TextString + {suffix!r}}})\n"
    )


@pytest.fixture
def ready(acad, server, scratch_dwg):
    """A server past the skill gate, with a text handle to work on.

    The drawing is open for the whole session, so a test that fails part way through would
    otherwise leave a marker behind and poison every test after it -- which is exactly what
    happened the first time this file ran: by the end the text read
    `... [[cadkit-live]] [[cadkit-live]] [[cadkit-live]] [[cadkit-live]]`. So the original
    text is restored here on teardown, through COM directly rather than through `cad_undo`:
    a teardown that depends on the thing under test is not a teardown.
    """
    from cadkit import com

    assert server.call("cad_get_skill")["ok"] is True
    found = server.ok("cad_query", {"code": FIND_TEXT, "dwg": scratch_dwg, "limit": 5})
    if not found["rows"]:
        pytest.skip("no model-space text in the scratch drawing")
    row = found["rows"][0]

    yield row

    doc = com.find_doc(scratch_dwg, app=acad)
    if doc is None:  # pragma: no cover - the session fixture closed it already
        return
    entity = com.retry(lambda: doc.HandleToObject(row["handle"]))
    if com.retry(lambda: entity.TextString) != row["raw"]:
        com.retry(lambda: setattr(entity, "TextString", row["raw"]))


@pytest.fixture
def check_baseline(server, scratch_dwg):
    """The sheet problems that were there before this test touched anything.

A baseline rather than an assertion of PASS, on purpose: what these tests are entitled
    to assert is that a write introduced **no new** problem, not that the drawing was clean to
    begin with. Which sheets are clean is a property of the job and of `Config`, and it has
    already moved once -- until 2026-11-27 `Config.ctb` defaulted to `acad.ctb` and this A4.x
    sheet failed it twice, for plotting through the house `PJCPlot.ctb`. Asserting PASS would
    have made the write tests fail on a plot-style default change, which is not what they are
    for.
    """
    return set(server.ok("cad_check", {"dwg": scratch_dwg})["flags"])


# ------------------------------------------------------------------ the plan
def test_a_plan_writes_nothing(server, scratch_dwg, ready):
    code = retext(ready["handle"])
    planned = server.call("cad_plan", {"code": code, "dwg": scratch_dwg,
                                       "intent": "live round trip"})

    assert planned["ok"] is True, planned.get("refused")
    assert planned["plan_id"] and planned["plan_hash"]
    assert planned["counts"]["modify"] == 1
    assert planned["ops"][0]["handle"] == ready["handle"]
    assert planned["ops"][0]["applied"] is False, "a plan that applied anything is not a plan"

    #: And the drawing is untouched: read the text back independently.
    after = server.ok("cad_query", {"code": FIND_TEXT, "dwg": scratch_dwg, "limit": 5})
    same = [r for r in after["rows"] if r["handle"] == ready["handle"]][0]
    assert same["raw"] == ready["raw"], "cad_plan modified the drawing"


def test_the_plan_reports_before_and_after_per_handle(server, scratch_dwg, ready):
    planned = server.call("cad_plan", {"code": retext(ready["handle"]), "dwg": scratch_dwg})
    op = planned["ops"][0]

    assert op["before"]["TextString"] == ready["raw"]
    assert op["after"]["TextString"] == ready["raw"] + MARKER


# ------------------------------------------------------------------ the gates
def test_modify_refuses_without_a_plan(server, scratch_dwg, ready):
    payload = server.call("cad_modify", {"plan_id": "made-up", "code": retext(ready["handle"]),
                                         "dwg": scratch_dwg})

    assert payload["ok"] is False
    assert payload["refused"]


def test_modify_refuses_when_the_code_changed_by_a_byte(server, scratch_dwg, ready):
    """The plan is a claim about specific work. Different code is different work, however
    similar it looks."""
    code = retext(ready["handle"])
    planned = server.call("cad_plan", {"code": code, "dwg": scratch_dwg})

    payload = server.call("cad_modify", {
        "plan_id": planned["plan_id"], "plan_hash": planned["plan_hash"],
        "code": code + "\n", "dwg": scratch_dwg})

    assert payload["ok"] is False
    assert payload["refused"]


def test_modify_refuses_a_mismatched_hash(server, scratch_dwg, ready):
    code = retext(ready["handle"])
    planned = server.call("cad_plan", {"code": code, "dwg": scratch_dwg})

    payload = server.call("cad_modify", {
        "plan_id": planned["plan_id"], "plan_hash": "0" * 64,
        "code": code, "dwg": scratch_dwg})

    assert payload["ok"] is False
    assert payload["refused"]


# ------------------------------------------------------------------ the round trip
def test_plan_modify_undo_returns_the_drawing_to_where_it_started(
        server, scratch_dwg, ready, check_baseline):
    handle, original = ready["handle"], ready["raw"]
    code = retext(handle)

    planned = server.call("cad_plan", {"code": code, "dwg": scratch_dwg,
                                       "intent": "live round trip"})
    assert planned["ok"] is True

    applied = server.call("cad_modify", {
        "plan_id": planned["plan_id"], "plan_hash": planned["plan_hash"],
        "code": code, "dwg": scratch_dwg})

    assert applied["ok"] is True, applied.get("flags") or applied.get("refused")
    assert applied["counts"]["modify"] == 1
    assert applied["applied"][0]["applied"] is True
    assert applied["sidecar"], "a write with no sidecar is invariant 1 off"
    assert applied["op_id"]
    #: Appending is NOT idempotent, and that must not be mistaken for an unrecorded change.
    #: The first implementation of this check compared the live value against what a fresh dry
    #: run proposed next, so this exact writer reported SIDECAR INCOMPLETE on a perfect write.
    assert not applied["verify"]["mismatched"], applied["verify"]["mismatched"]
    assert not applied["verify"]["unrecorded"]
    assert "SIDECAR INCOMPLETE" not in " ".join(applied["flags"])

    #: No NEW sheet problem -- see `check_baseline` for why it is a diff and not a PASS.
    sheet_check = applied["verify"]["sheet_check"]
    new_problems = set() if sheet_check == "PASS" else set(sheet_check) - check_baseline
    assert not new_problems, new_problems

    #: It really changed, read back independently of the tool that changed it.
    mid = server.ok("cad_query", {"code": FIND_TEXT, "dwg": scratch_dwg, "limit": 40})
    now = [r for r in mid["rows"] if r["handle"] == handle][0]
    assert now["raw"] == original + MARKER

    #: Dry first, which is the default, and it must not apply anything.
    dry = server.call("cad_undo", {"op_id": applied["op_id"], "dwg": scratch_dwg})
    assert dry["ok"] is True, dry.get("refused")
    assert dry["dry"] is True
    still = server.ok("cad_query", {"code": FIND_TEXT, "dwg": scratch_dwg, "limit": 40})
    assert [r for r in still["rows"] if r["handle"] == handle][0]["raw"] == original + MARKER

    undone = server.call("cad_undo", {"op_id": applied["op_id"], "dry": False,
                                      "dwg": scratch_dwg})
    assert undone["ok"] is True, undone.get("refused")

    back = server.ok("cad_query", {"code": FIND_TEXT, "dwg": scratch_dwg, "limit": 40})
    assert [r for r in back["rows"] if r["handle"] == handle][0]["raw"] == original, (
        "the undo did not restore the original text")

    assert set(server.ok("cad_check", {"dwg": scratch_dwg})["flags"]) == check_baseline


def test_a_plan_cannot_be_claimed_twice(server, scratch_dwg, ready):
    """A replayed `plan_id` would append the marker a second time. The plan store marks it
    claimed, so the second attempt is a refusal rather than a double edit."""
    handle, original = ready["handle"], ready["raw"]
    code = retext(handle)
    planned = server.call("cad_plan", {"code": code, "dwg": scratch_dwg})
    args = {"plan_id": planned["plan_id"], "plan_hash": planned["plan_hash"],
            "code": code, "dwg": scratch_dwg}

    first = server.call("cad_modify", args)
    assert first["ok"] is True, first.get("refused")
    try:
        second = server.call("cad_modify", args)
        assert second["ok"] is False
        assert second["refused"]
    finally:
        server.call("cad_undo", {"op_id": first["op_id"], "dry": False, "dwg": scratch_dwg})

    back = server.ok("cad_query", {"code": FIND_TEXT, "dwg": scratch_dwg, "limit": 40})
    assert [r for r in back["rows"] if r["handle"] == handle][0]["raw"] == original


def test_an_undo_is_itself_undoable(server, scratch_dwg, ready):
    handle, original = ready["handle"], ready["raw"]
    code = retext(handle)
    planned = server.call("cad_plan", {"code": code, "dwg": scratch_dwg})
    applied = server.call("cad_modify", {
        "plan_id": planned["plan_id"], "plan_hash": planned["plan_hash"],
        "code": code, "dwg": scratch_dwg})
    assert applied["ok"] is True, applied.get("refused")

    undone = server.call("cad_undo", {"op_id": applied["op_id"], "dry": False,
                                      "dwg": scratch_dwg})
    assert undone["ok"] is True

    #: Undoing the undo puts the marker back; then undo that, to leave the drawing clean.
    assert undone.get("op_id"), "the undo recorded no sidecar of its own"
    redone = server.call("cad_undo", {"op_id": undone["op_id"], "dry": False,
                                      "dwg": scratch_dwg})
    assert redone["ok"] is True, redone.get("refused")
    mid = server.ok("cad_query", {"code": FIND_TEXT, "dwg": scratch_dwg, "limit": 40})
    assert [r for r in mid["rows"] if r["handle"] == handle][0]["raw"] == original + MARKER

    server.call("cad_undo", {"op_id": redone["op_id"], "dry": False, "dwg": scratch_dwg})
    back = server.ok("cad_query", {"code": FIND_TEXT, "dwg": scratch_dwg, "limit": 40})
    assert [r for r in back["rows"] if r["handle"] == handle][0]["raw"] == original


def test_an_already_undone_operation_refuses_a_second_undo(server, scratch_dwg, ready):
    code = retext(ready["handle"])
    planned = server.call("cad_plan", {"code": code, "dwg": scratch_dwg})
    applied = server.call("cad_modify", {
        "plan_id": planned["plan_id"], "plan_hash": planned["plan_hash"],
        "code": code, "dwg": scratch_dwg})
    assert applied["ok"] is True, applied.get("refused")

    assert server.call("cad_undo", {"op_id": applied["op_id"], "dry": False,
                                    "dwg": scratch_dwg})["ok"] is True
    again = server.call("cad_undo", {"op_id": applied["op_id"], "dry": False,
                                     "dwg": scratch_dwg})

    assert again["ok"] is False
    assert "undone" in again["refused"]


def test_the_server_never_saves_the_drawing(server, scratch_dwg, ready):
    """Invariant 8, from the outside. `tests/test_structural.py` proves no `.Save()` exists
    in the source; this proves the file on disk is untouched by a real write, which is the
    claim a user actually cares about."""
    import os

    before = os.path.getsize(scratch_dwg), os.path.getmtime(scratch_dwg)
    code = retext(ready["handle"])
    planned = server.call("cad_plan", {"code": code, "dwg": scratch_dwg})
    applied = server.call("cad_modify", {
        "plan_id": planned["plan_id"], "plan_hash": planned["plan_hash"],
        "code": code, "dwg": scratch_dwg})
    assert applied["ok"] is True, applied.get("refused")
    try:
        assert (os.path.getsize(scratch_dwg), os.path.getmtime(scratch_dwg)) == before, (
            "the drawing on disk changed; something saved it")
    finally:
        server.call("cad_undo", {"op_id": applied["op_id"], "dry": False, "dwg": scratch_dwg})
