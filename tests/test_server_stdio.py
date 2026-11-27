"""The server, driven over real stdio as a client drives it.

Worth doing as a subprocess rather than in-process: the failure this guards against is stdout
pollution, and that only shows up when stdout really is the transport. A stray `print`
anywhere in the import graph corrupts the JSON-RPC stream, and the symptom is a dead server
rather than a bad line -- so the test asserts the handshake completes AND that stderr carries
no traceback.

`cad_get_skill` is the tool exercised end to end because it is the only one that needs no
AutoCAD. The rest are covered by `tests/test_server.py` against fakes, and by `tests/live/`.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
EXPECTED_TOOLS = {"cad_context", "cad_get_skill", "cad_query", "cad_plan",
                  "cad_modify", "cad_undo", "cad_render", "cad_check"}


class Client:
    def __init__(self, proc: subprocess.Popen):
        self.p = proc
        self._id = 0

    def send(self, method: str, params: dict | None = None, notify: bool = False):
        msg: dict = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            self._id += 1
            msg["id"] = self._id
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()

    def read(self) -> dict:
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise AssertionError("server closed stdout; stderr:\n"
                                     + (self.p.stderr.read() or ""))
            if line.strip():
                return json.loads(line)

    def call(self, name: str, arguments: dict | None = None) -> dict:
        self.send("tools/call", {"name": name, "arguments": arguments or {}})
        result = self.read()["result"]
        if result.get("content"):
            return json.loads(result["content"][0]["text"])
        return result.get("structuredContent") or result


@pytest.fixture
def client(tmp_path):
    env = dict(os.environ, CADKIT_JOB=str(tmp_path), PYTHONUTF8="1",
               PYTHONUNBUFFERED="1", CADKIT_LOG="WARNING")
    proc = subprocess.Popen(
        [sys.executable, "-m", "cadmcp"], cwd=str(REPO),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env=env, text=True, encoding="utf-8", bufsize=1)
    c = Client(proc)
    c.send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                          "clientInfo": {"name": "pytest", "version": "0"}})
    c.handshake = c.read()["result"]
    c.send("notifications/initialized", notify=True)
    try:
        yield c
    finally:
        try:
            proc.stdin.close()
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        c.stderr = proc.stderr.read() or ""


def test_the_handshake_completes(client):
    assert client.handshake["serverInfo"]["name"] == "autocad"


def test_the_instructions_tell_the_model_the_order(client):
    """Half the value here is telling a model what it must not assume."""
    text = client.handshake.get("instructions") or ""
    assert "cad_context" in text and "cad_get_skill" in text
    assert "never saves" in text


def test_all_eight_tools_are_registered(client):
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
    client.p.stdin.close()
    client.p.wait(timeout=10)
    err = client.p.stderr.read() or ""
    assert "Traceback" not in err, err[:800]
