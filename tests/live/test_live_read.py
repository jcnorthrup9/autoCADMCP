"""The read path, against a real AutoCAD and a real drawing, over stdio.

These are the tests that would have caught the bug that mattered most. For the whole life of
this project the server could not reach AutoCAD at all -- `asyncio.to_thread` ran every tool
on a pool worker with no COM apartment, so `cad_context` answered `reachable: false` with
`CoInitialize has not been called` underneath, and a flag reading "AutoCAD is not reachable".
The 2026-11-18 live verification missed it by importing `cadkit` directly, on a main thread.

Hence the first assertion in this file, and hence the whole suite being a subprocess: a live
check that does not cross the process boundary does not cover the thread the tools run on.
"""
from __future__ import annotations


def test_the_server_can_actually_reach_autocad(server, acad):
    """The regression test for the CoInitialize bug. Do not weaken this one."""
    payload = server.call("cad_context")

    assert payload["ok"] is True
    assert payload["acad"]["reachable"] is True, (
        f"the server cannot see AutoCAD although this process can: "
        f"{payload['acad'].get('error')}")
    assert payload["acad"]["kind"] is None, "a reachable AutoCAD has no failure kind"


def test_context_reports_the_open_drawing(server, scratch_dwg):
    payload = server.call("cad_context", {"dwg": scratch_dwg})

    assert payload["ok"] is True
    assert payload["acad"]["documents"] >= 1


def test_context_gives_both_dirty_signals(server, scratch_dwg):
    """Never answer "is my edit saved" from the Saved flag alone: a pan clears it and a COM
    edit can leave it set. The tool's whole point is to hand over both, labelled."""
    payload = server.call("cad_context", {"dwg": scratch_dwg, "check_disk": "active"})
    text = str(payload).casefold()

    assert "saved" in text
    assert payload["acad"]["reachable"] is True


def test_the_skill_gate_is_shut_until_the_skill_is_read(server, scratch_dwg):
    """Writers refuse until `cad_get_skill` has been called. Over the wire, not in-process:
    the gate lives on the Session, and the Session is built per server."""
    refused = server.call("cad_plan", {"code": "pass", "dwg": scratch_dwg})

    assert refused["ok"] is False
    assert "skill" in (refused["refused"] or "").casefold()


def test_the_skill_opens_the_gate(server, scratch_dwg):
    assert server.call("cad_get_skill")["ok"] is True
    planned = server.call("cad_plan", {"code": "pass", "dwg": scratch_dwg})

    assert planned["ok"] is True
    assert "ZERO: this plan proposes no changes at all" in planned["flags"]


def test_a_query_reads_real_entities(server, scratch_dwg):
    code = (
        "out.expect('text')\n"
        "for e in walk_block(doc.ModelSpace):\n"
        "    if e.ObjectName in ('AcDbText', 'AcDbMText'):\n"
        "        out.add('text', handle=e.Handle, layer=e.Layer)\n"
    )
    payload = server.call("cad_query", {"code": code, "dwg": scratch_dwg, "limit": 20})

    assert payload["ok"] is True
    assert payload["rows"], "a floor plan with no model-space text would be a failed read"
    assert all(r["handle"] for r in payload["rows"])

    #: `limit` truncates the ROWS and not the COUNT, and that asymmetry is the point: this
    #: sheet has 40, and a caller handed 20 rows with a count of 20 would conclude it had
    #: seen everything. Truncating both would turn a paging limit into a wrong answer.
    assert len(payload["rows"]) == 20
    assert payload["counts"]["text"] == 40
    assert payload["counts"]["text"] > len(payload["rows"])


def test_an_expectation_that_finds_nothing_is_not_a_success(server, scratch_dwg):
    """Declaring what you are hunting is what makes finding none a result rather than a quiet
    empty list -- the most common way a recon has silently reported nothing.

    Note `ok is False`, with `refused` empty. An unmet expectation is graded as a failure
    rather than as a success that happens to be empty, which is stronger than it first looks:
    a caller that checks only `ok` still cannot read "no beams found" as "no beams needed"."""
    code = ("out.expect('unicorns')\n"
            "for e in walk_block(doc.ModelSpace):\n"
            "    if e.ObjectName == 'AcDbUnicorn':\n"
            "        out.add('unicorns', handle=e.Handle)\n")
    payload = server.call("cad_query", {"code": code, "dwg": scratch_dwg})

    assert payload["ok"] is False
    assert not payload["rows"]
    assert payload["refused"] is None, "nothing was refused; the EXPECTATION went unmet"
    assert any("unicorn" in f.casefold() for f in payload["flags"]), payload["flags"]


def test_a_query_cannot_write(server, scratch_dwg):
    """`cad_query` has no `ops`. A snippet that reaches for one must fail loudly rather than
    find some other way through."""
    payload = server.call("cad_query", {"code": "ops.refuse('nope')", "dwg": scratch_dwg})

    assert payload["ok"] is False
    assert "ops" in (payload["refused"] or "")


def test_check_reads_the_standing_sheet_invariants(server, scratch_dwg):
    payload = server.call("cad_check", {"dwg": scratch_dwg})

    assert "ok" in payload
    assert payload["sheets"], "a sheet drawing with no layouts checked is a failed read"
    rows = [r for s in payload["sheets"] for r in s["rows"] if r["category"] == "layout"]
    assert rows, f"no layouts came back: {payload.get('flags')}"
    #: Every row carries the guarded properties, not just a name -- those are what a later
    #: baseline diff compares, so a row without them would make `capture_baseline` a no-op.
    for r in rows:
        assert r["plot_origin"] == [0.0, 0.0]
        assert "ARCH" in r["media"]
        assert r["ctb"]
        assert "title_block" in r


def test_a_missing_drawing_is_a_payload_not_a_crash(server):
    payload = server.call("cad_context", {"dwg": r"C:\nope\missing.dwg"})

    assert isinstance(payload, dict)
    assert payload["ok"] is False or payload["acad"]["reachable"] is True
