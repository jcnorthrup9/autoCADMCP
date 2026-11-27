"""Fixtures for the live suite: a running AutoCAD, and a drawing it is safe to ruin.

Everything in this directory is marked `live` automatically, by the hook below rather than by
each module remembering to, and `addopts` in `pyproject.toml` excludes that marker. So
`pytest` stays the no-AutoCAD suite and `pytest -m live` is this one.

**No test here touches a real sheet.** `scratch_dwg` copies one into a temp directory and
opens the copy; the original is never passed to a write tool. The copy is closed with
`SaveChanges=False` and deleted, so a failed test leaves nothing behind but the temp file.
Closing is done here, in the tests, and never in the package -- invariant 8 is that `cadkit`
never saves a drawing, and the way to keep that true is for the only `Close` in the repo to
be the one that discards.

The drawing opened by the *user* is deliberately left alone: every tool call passes `dwg=`
explicitly rather than relying on `ActiveDocument`, so running this suite cannot touch
whatever they happen to have open.
"""
from __future__ import annotations

import os
import pathlib
import shutil
import time

import pytest

from cadkit import com

from ..stdio import Server

#: A real sheet, copied before anything is done to it. Chosen by measurement, not by name: it
#: has 40 Text/MText entities in MODEL space, which the write test needs, and two plotted
#: ARCH D layouts each with one real viewport, which the model-window render needs. The A0.1
#: notes sheet was the obvious pick and is useless here -- all of its text is in paper space
#: and it has no viewports at all.
SOURCE_DWG = pathlib.Path(
    r"C:\Users\bletch\OneDrive\Employment\01-PJCDrafting\01 - Jobs\Current"
    r"\18-Ajit - Senior Residences\johnExport\2047"
    r"\18-Ajit A4.1 - Prop. Floor Plans - Lot 1.dwg")

#: `CADKIT_SOURCE_DWG` overrides it, so this suite is not welded to one machine's job folder.
SOURCE_DWG = pathlib.Path(os.environ.get("CADKIT_SOURCE_DWG", SOURCE_DWG))


def pytest_collection_modifyitems(config, items):
    """Mark everything under `tests/live/` as live, so no module can forget to."""
    here = pathlib.Path(__file__).parent
    for item in items:
        try:
            inside = here in pathlib.Path(str(item.fspath)).parents
        except Exception:  # pragma: no cover
            inside = False
        if inside:
            item.add_marker(pytest.mark.live)


@pytest.fixture(scope="session", autouse=True)
def quiet_faulthandler():
    """Silence first-chance SEH dumps for live tests only.

    pytest enables `faulthandler`, which prints a full stack for `0x80010001`
    (RPC_E_CALL_REJECTED) every time AutoCAD rejects a mid-command call -- and being rejected
    mid-command is the normal condition this package's `retry` exists to absorb. Dozens of
    stack dumps per run is how a real failure gets scrolled past. The main suite keeps its
    crash handler; only this directory turns it off, and only for this session.

    Session-scoped, and requested BY NAME by the fixtures that talk to COM: the first
    rejections arrive while `scratch_dwg` is opening the drawing, which is session setup, so a
    function-scoped version ran too late to catch them. An explicit dependency is the only way
    to order two session fixtures.
    """
    import faulthandler

    was_enabled = faulthandler.is_enabled()
    faulthandler.disable()
    try:
        yield
    finally:
        if was_enabled:
            faulthandler.enable()


@pytest.fixture(scope="session")
def acad(quiet_faulthandler):
    """The running AutoCAD, or a skip. Never a launch -- that is the user's to decide."""
    probe = com.quiescent()
    if not probe["reachable"]:
        pytest.skip(f"AutoCAD is not reachable: {probe.get('fix') or probe.get('error')}")
    return com.acad()


@pytest.fixture(scope="session")
def source_dwg():
    if not SOURCE_DWG.exists():
        pytest.skip(f"no source drawing at {SOURCE_DWG}; set CADKIT_SOURCE_DWG")
    return SOURCE_DWG


@pytest.fixture
def job(tmp_path) -> str:
    """A throwaway job root, so renders and sidecars land in the temp directory.

    Created here: `cadkit.paths` refuses a job root that does not exist, and rightly -- it is
    how a typo in CADKIT_JOB would otherwise become a drawing written somewhere unexpected.
    """
    root = tmp_path / "job"
    root.mkdir(parents=True, exist_ok=True)
    return str(root)


@pytest.fixture
def server(job):
    """A server process per test, on a fresh job root."""
    with Server(job=job) as s:
        yield s


def wait_quiescent(app, timeout: float = 60.0) -> None:
    """Block until AutoCAD is answering again, or give up.

    `Documents.Open` returns before AutoCAD has finished settling, and a call made in that
    window is rejected -- which pywin32 surfaces as a first-chance SEH exception
    (`0x80010001`, RPC_E_CALL_REJECTED) that faulthandler dumps a whole stack for. `retry`
    recovers, so it is noise rather than failure, but noise in a live suite is how a real
    failure gets scrolled past. `Documents.Count` is the probe because it raises while COM is
    wedged, where `IsQuiescent` alone can report fine.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if com.retry(lambda: app.Documents.Count) >= 0 and \
                    com.retry(lambda: app.GetAcadState().IsQuiescent):
                return
        except Exception:
            pass
        time.sleep(0.5)


@pytest.fixture(scope="session")
def scratch_dwg(quiet_faulthandler, acad, source_dwg, tmp_path_factory):
    """A COPY of a real sheet, open in AutoCAD, closed without saving afterwards.

    Session-scoped on purpose. Opening and closing a sheet per test is both slow and the
    source of the rejection storm above, and nothing here needs a pristine copy: the write
    test undoes its own change and proves it with `cad_check`, which is the round trip it
    exists to exercise. If a test ever does need a fresh file, it should copy one itself
    rather than make every other test pay for the reopen.
    """
    target = tmp_path_factory.mktemp("scratch") / f"scratch_{source_dwg.name}"
    shutil.copy2(source_dwg, target)
    path = str(target)

    doc = com.retry(lambda: acad.Documents.Open(path))
    wait_quiescent(acad)
    try:
        #: Match on FullName rather than trusting the Open return -- PLAYBOOK 19 records two
        #: drawings sharing a basename, and `find_doc` is the one implementation of this.
        if com.find_doc(path, app=acad) is None:  # pragma: no cover
            pytest.skip(f"AutoCAD did not report {path} as open")
        yield path
    finally:
        try:
            com.retry(lambda: doc.Close(False))
        except Exception as ex:  # pragma: no cover
            print(f"could not close the scratch drawing: {ex}")
