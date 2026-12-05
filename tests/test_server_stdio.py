"""The server, driven over real stdio as a client drives it.

Worth doing as a subprocess rather than in-process: the failure this guards against is stdout
pollution, and that only shows up when stdout really is the transport. A stray `print`
anywhere in the import graph corrupts the JSON-RPC stream, and the symptom is a dead server
rather than a bad line -- so the test asserts the handshake completes AND that stderr carries
no traceback.

`cad_get_skill` is the tool exercised end to end because it is the only one that needs no
AutoCAD; `tests/live/` is where the rest are driven against a real drawing. The client itself
lives in `tests/stdio.py`, shared with that suite.
"""
from __future__ import annotations

import pytest

from .stdio import Server

EXPECTED_TOOLS = {"cad_context", "cad_get_skill", "cad_query", "cad_plan",
                  "cad_modify", "cad_undo", "cad_render", "cad_compare", "cad_check"}


@pytest.fixture
def client(tmp_path):
    """A server on an empty job root, so nothing here needs AutoCAD or a real drawing."""
    server = Server(job=str(tmp_path))
    with server:
        yield server


def test_the_handshake_completes(client):
    assert client.handshake["serverInfo"]["name"] == "autocad"


def test_the_instructions_tell_the_model_the_order(client):
    """Half the value here is telling a model what it must not assume."""
    text = client.handshake.get("instructions") or ""
    assert "cad_context" in text and "cad_get_skill" in text
    assert "never saves" in text


def test_all_nine_tools_are_registered(client):
    client.send("tools/list")
    tools = client.read()["result"]["tools"]
    assert {t["name"] for t in tools} == EXPECTED_TOOLS


def test_every_tool_has_a_substantial_description(client):
    """These are read by the calling model to decide what to do, so they are part of the
    design. A one-liner would be a bug."""
    client.send("tools/list")
    for t in client.read()["result"]["tools"]:
        assert len(t["description"]) > 200, f"{t['name']} is under-documented"


def test_input_schemas_are_derived_from_the_signatures(client):
    client.send("tools/list")
    by_name = {t["name"]: t for t in client.read()["result"]["tools"]}
    assert "code" in by_name["cad_query"]["inputSchema"]["properties"]
    assert by_name["cad_modify"]["inputSchema"]["required"] == ["plan_id", "code"]
    assert "paper_window" in by_name["cad_render"]["inputSchema"]["properties"]


def test_the_render_publishes_no_output_schema(client):
    """It returns content blocks -- a payload and a picture -- so a schema describing its
    return as data would be a lie, and would make the SDK validate a list against it."""
    client.send("tools/list")
    by_name = {t["name"]: t for t in client.read()["result"]["tools"]}
    assert "outputSchema" not in by_name["cad_render"]
    props = by_name["cad_render"]["inputSchema"]["properties"]
    assert "attach" in props
    assert "model_window" in props, "the two crop coordinate systems are both on the wire"


def test_the_render_description_tells_the_model_to_look(client):
    """Habit one of four: a picture decides. The tool has to say so where it is read."""
    #: Collapsed, because the docstring is hard-wrapped and the words straddle a newline.
    desc = " ".join(by_name_description(client, "cad_render").split()).casefold()
    assert "look at it" in desc
    assert "content block" in desc


def by_name_description(client, name: str) -> str:
    client.send("tools/list")
    return {t["name"]: t for t in client.read()["result"]["tools"]}[name]["description"]


def test_get_skill_returns_the_index_without_autocad(client):
    payload = client.call("cad_get_skill")
    assert payload["ok"] is True
    assert len(payload["index"]) > 40
    assert payload["skill"]["sha256"]


def test_get_skill_returns_a_section_body(client):
    payload = client.call("cad_get_skill", {"sections": ["41"]})
    assert "fixed filename" in payload["sections"][0]["title"].casefold()
    assert payload["sections"][0]["markdown"].startswith("## 41.")


def test_an_unknown_section_comes_back_as_a_refusal_not_a_crash(client):
    payload = client.call("cad_get_skill", {"sections": ["999"]})
    assert payload["ok"] is False
    assert "no such section" in payload["refused"]


def test_a_tool_needing_autocad_refuses_cleanly_when_it_is_absent(client):
    """Whether or not AutoCAD is running here, the answer must be a payload."""
    payload = client.call("cad_check", {})
    assert isinstance(payload, dict)
    assert "ok" in payload


def test_stderr_carries_no_traceback(client):
    """The handshake succeeding already proves stdout is clean; this catches a server that
    works but is quietly throwing."""
    client.send("tools/list")
    client.read()
    client.proc.stdin.close()
    client.proc.wait(timeout=10)
    err = client.proc.stderr.read() or ""
    assert "Traceback" not in err, err[:800]


def test_a_job_root_that_does_not_exist_is_a_legible_refusal(tmp_path):
    """`session()` is built inside the first tool call, so what it raises escapes `envelope`
    -- and the SDK then answers every call with `isError: true` and the text "Error executing
    tool cad_context", with the real reason only on a stderr no client shows. A bad
    CADKIT_JOB is the likeliest first-run failure there is, so it gets the usual payload."""
    missing = tmp_path / "nope" / "job"
    with Server(job=str(missing)) as server:
        payload = server.call("cad_context")

    assert payload["ok"] is False
    assert "job root does not exist" in payload["refused"]
    assert "CADKIT_JOB" in payload["fix"]
    assert payload["detail"]["CADKIT_JOB"] == str(missing)
