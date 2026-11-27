"""Drive the server the way a client really does: a subprocess, over stdio.

Worth doing as a subprocess rather than in-process, in both suites that use it. Two of this
package's failures only exist on the far side of a process boundary:

* **stdout is the transport.** A stray `print` anywhere in the import graph corrupts JSON-RPC,
  and the symptom is a dead server rather than a bad line. In-process tests cannot see it.
* **COM is per-thread.** The server runs every tool on its own COM thread
  (`cadmcp.__main__.com_pool`), and the bug that hid a running AutoCAD for the whole life of
  this project was invisible to anything that imported `cadkit` on the main thread. A live
  check that does not cross this boundary does not cover the thread the tools run on.

So this is deliberately not a convenience wrapper around the Python functions.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
from typing import Any

REPO = pathlib.Path(__file__).resolve().parent.parent

PROTOCOL = "2025-06-18"


class ServerError(AssertionError):
    """The server died, or answered something that is not a result."""


class Server:
    """One `py -3.12 -m cadmcp` process, handshaken and ready for `call`."""

    def __init__(self, job: str, env: dict | None = None, timeout: float = 240.0):
        self.job = str(job)
        self.extra_env = dict(env or {})
        self.timeout = timeout
        self.proc: subprocess.Popen | None = None
        self.handshake: dict = {}
        self.stderr: str = ""
        self._id = 0

    # -- lifecycle ------------------------------------------------------------
    def start(self) -> "Server":
        env = dict(os.environ, CADKIT_JOB=self.job, PYTHONUTF8="1",
                   PYTHONUNBUFFERED="1", CADKIT_LOG="WARNING")
        env.update(self.extra_env)
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "cadmcp"], cwd=str(REPO),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, text=True, encoding="utf-8", bufsize=1)
        self.send("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                 "clientInfo": {"name": "pytest", "version": "0"}})
        self.handshake = self.read()["result"]
        self.send("notifications/initialized", notify=True)
        return self

    def stop(self) -> None:
        if self.proc is None:
            return
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()
        self.stderr = self.proc.stderr.read() or ""

    def __enter__(self) -> "Server":
        return self.start()

    def __exit__(self, *_exc) -> None:
        self.stop()

    # -- the wire -------------------------------------------------------------
    def send(self, method: str, params: dict | None = None, notify: bool = False) -> None:
        msg: dict = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            self._id += 1
            msg["id"] = self._id
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def read(self) -> dict:
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise ServerError("server closed stdout; stderr:\n"
                                  + (self.proc.stderr.read() or ""))
            if line.strip():
                return json.loads(line)

    def call_raw(self, name: str, arguments: dict | None = None) -> dict:
        """The whole `CallToolResult`, content blocks included.

        `cad_render` returns a payload block AND an image block, and the image is the point of
        it, so a client wrapper that only ever returns the payload would hide the feature.
        """
        self.send("tools/call", {"name": name, "arguments": arguments or {}})
        answer = self.read()
        if "result" not in answer:
            raise ServerError(f"{name} answered {answer!r}")
        return answer["result"]

    def call(self, name: str, arguments: dict | None = None) -> dict:
        """Just the payload: the JSON of the first content block."""
        result = self.call_raw(name, arguments)
        if result.get("content"):
            return json.loads(result["content"][0]["text"])
        return result.get("structuredContent") or result

    def ok(self, name: str, arguments: dict | None = None) -> dict:
        """`call`, but a payload that refused is an error that says what refused it.

        Not folded into `call`: `ok: False` is a legitimate answer that some tests assert for
        -- an unmet `out.expect` is invariant 6 working. This is for the many call sites that
        only want the happy path and then index straight into `["rows"]`, where a refusal used
        to surface as a bare `KeyError: 'rows'`. Seen for real against a live AutoCAD on
        2026-11-27: a transient refusal mid-suite, and the traceback named neither the tool
        nor the reason.
        """
        payload = self.call(name, arguments)
        if payload.get("ok") is False or payload.get("refused"):
            raise ServerError(
                f"{name} refused: {payload.get('refused')!r}"
                + (f"; flags={payload['flags']}" if payload.get("flags") else ""))
        return payload

    def blocks(self, name: str, arguments: dict | None = None) -> list[dict]:
        return self.call_raw(name, arguments).get("content") or []

    def tools(self) -> dict[str, Any]:
        self.send("tools/list")
        return {t["name"]: t for t in self.read()["result"]["tools"]}
