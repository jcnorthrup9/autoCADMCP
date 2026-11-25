"""COM has to be initialised on the thread that uses it, and it has to be ONE thread.

The scar is live and recent: the server's first real `cad_context` reported

    "reachable": false ... "CoInitialize has not been called"
    flags: ["AutoCAD is not reachable; every other tool will refuse"]

with AutoCAD running the whole time. `asyncio.to_thread` handed the call to a pool worker,
and a thread that did not import `pythoncom` has no COM apartment. The payload was not wrong
about what it saw; it was wrong about what it meant -- a missing four-byte call read as a
missing application, which is the exact failure class this package exists to prevent.

So two things are pinned here: every COM entry point initialises its own thread, and the
server uses one dedicated thread rather than whichever worker is free. The second matters
because interface pointers belong to their apartment: a `Document` fetched on one pool worker
and touched on the next raises RPC_E_WRONG_THREAD, intermittently.

Nothing here needs AutoCAD, or even Windows -- `ensure_com` is checked through the behaviour
of the module it lives in, and the threading contract through what the server builds.
"""
from __future__ import annotations

import ast
import asyncio
import pathlib
import threading

import pytest

from cadkit import com
from cadmcp import __main__ as entry


# ------------------------------------------------------------------ ensure_com
needs_com = pytest.mark.skipif(not com._HAVE_COM, reason="pywin32 absent")


@needs_com
def test_ensure_com_is_idempotent_per_thread():
    """The first call on a thread does the work; later ones must be free."""
    assert com.ensure_com() in (True, False)
    assert com.ensure_com() is False


@needs_com
def test_a_fresh_thread_initialises_itself():
    """The failure verbatim: a new thread has no apartment until something gives it one."""
    seen: list = []

    def worker():
        seen.append(com.ensure_com())
        seen.append(com.ensure_com())

    t = threading.Thread(target=worker)
    t.start()
    t.join(timeout=10)

    assert seen == [True, False], "a new thread must initialise once, then stop paying for it"


def test_ensure_com_refuses_without_pywin32(monkeypatch):
    monkeypatch.setattr(com, "_HAVE_COM", False)
    with pytest.raises(com.Refused):
        com.ensure_com()


def test_every_com_entry_point_initialises_its_thread():
    """Fixed at the bottom, not where it surfaced. A new `GetActiveObject` or `Dispatch` that
    skips `ensure_com` reintroduces the bug somewhere nobody is looking."""
    import cadkit

    dispatchers = {"GetActiveObject", "Dispatch", "DispatchEx", "GetInterfaceObject"}
    #: Satisfying the rule indirectly: these are the functions that call `ensure_com`
    #: themselves, so a function that goes through one has an initialised thread.
    initialisers = {"ensure_com", "acad", "dbx_app"}
    offenders: list = []

    for py in sorted(pathlib.Path(cadkit.__file__).parent.rglob("*.py")):
        tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            called: set = set()
            for node in ast.walk(fn):
                if not isinstance(node, ast.Call):
                    continue
                if isinstance(node.func, ast.Attribute):
                    called.add(node.func.attr)
                elif isinstance(node.func, ast.Name):
                    called.add(node.func.id)
            if called & dispatchers and not called & initialisers:
                offenders.append(f"{py.name}:{fn.lineno} {fn.name}")

    assert not offenders, (
        "these dispatch COM without initialising the thread first, directly or through "
        f"{sorted(initialisers)}: " + ", ".join(offenders))


# ------------------------------------------------------------------ the one thread
def test_the_server_runs_com_on_exactly_one_thread():
    _STATE_pool = entry._STATE["pool"]
    entry._STATE["pool"] = None
    try:
        pool = entry.com_pool()
        assert pool._max_workers == 1
        assert entry.com_pool() is pool, "a second pool would be a second apartment"
    finally:
        pool.shutdown(wait=True)
        entry._STATE["pool"] = _STATE_pool


def test_consecutive_tool_calls_land_on_the_same_thread(monkeypatch):
    """What a pool got wrong. Two calls, one apartment -- so a COM pointer survives between
    them."""
    threads: list = []
    monkeypatch.setattr(entry.srv, "cad_check",
                        lambda session, **kw: threads.append(threading.get_ident()) or {})
    monkeypatch.setattr(entry, "session", lambda: object())

    async def two():
        await entry.cad_check()
        await entry.cad_check()

    asyncio.run(two())

    assert len(threads) == 2
    assert threads[0] == threads[1]
    assert threads[0] != threading.get_ident(), "and not the event loop's thread either"


def test_the_com_thread_is_not_the_event_loop(monkeypatch):
    """COM calls block for seconds -- a plot for up to 90. On the loop's thread that is a
    server that has stopped answering."""
    monkeypatch.setattr(entry.srv, "cad_check",
                        lambda session, **kw: {"thread": threading.get_ident()})
    monkeypatch.setattr(entry, "session", lambda: object())

    out = asyncio.run(entry.cad_check())
    assert out["thread"] != threading.get_ident()


# ------------------------------------------------------------------ naming the failure
class _ComError(Exception):
    """A com_error as pywin32 presents one: the HRESULT is on `.hresult`."""

    def __init__(self, hresult: int, text: str):
        super().__init__(f"({hresult}, {text!r}, None, None)")
        self.hresult = hresult


def test_a_missing_autocad_and_a_missing_apartment_are_told_apart():
    """The whole point. Both used to read "AutoCAD is not reachable", and only one of them is
    the user's to do anything about."""
    not_running, fix_a = com.diagnose(_ComError(-2147221021, "Operation unavailable"))
    ours, fix_b = com.diagnose(_ComError(-2147221008, "CoInitialize has not been called."))

    assert not_running == "not_running"
    assert "Start AutoCAD" in fix_a
    assert ours == "com_not_initialised"
    assert "bug here" in fix_b, "it must not send the user off to start a running AutoCAD"


def test_an_unrecognised_failure_is_not_given_a_made_up_fix():
    assert com.diagnose(_ComError(-1, "something else")) == (None, None)
    assert com.diagnose(RuntimeError("no hresult at all")) == (None, None)


def test_the_probe_carries_the_kind_and_the_fix(monkeypatch):
    monkeypatch.setattr(com, "acad",
                        lambda: (_ for _ in ()).throw(
                            _ComError(-2147221021, "Operation unavailable")))
    probe = com.quiescent()

    assert probe["reachable"] is False
    assert probe["kind"] == "not_running"
    assert "Start AutoCAD" in probe["fix"]


def test_a_reachable_autocad_reports_no_fix(monkeypatch):
    class App:
        Visible = True

        class Documents:
            Count = 2

        class _State:
            IsQuiescent = True

        def GetAcadState(self):
            return self._State()

        @property
        def ActiveDocument(self):
            raise _ComError(-1, "no document")

    monkeypatch.setattr(com, "acad", App)
    probe = com.quiescent()

    assert probe["reachable"] is True
    assert probe["kind"] is None and probe["fix"] is None
