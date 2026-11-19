"""Live-editor COM. MCP_DESIGN invariants 5 and 8.

## Invariant 5, restated

The charter says "196 of 469 files reinvent a retry loop", and uses that to argue for
centralising retry. Re-counted against the source, that is not what the number means:

    files that DEFINE `def retry`      2   (e11lib.py, scan_dwgs.py)
    files that CALL  `retry(`        196
    files that import e11lib         350
    files that import rt.robust       30

Tier 1 -- retry one call through a transient "rejected"/"busy" -- was already centralised in
`e11lib.retry` and already adopted by 196 files. Centralising it again buys nothing. The real
gaps are the two below, and they are what this module is actually for:

1. **Tier 2 is barely adopted.** `rt.robust` re-runs a *whole scan* from scratch, because a
   rejection mid-enumeration poisons the live enumerator and retrying one property cannot fix
   it. It lives in an 18-line module the charter's 788-line kernel count omits, and only 30 of
   469 files import it.

2. **The entity swallow is invisible.** Every COM walk in the library is wrapped in
   `try: e = blk.Item(i) / except Exception: continue`. That is correct -- mid-command AutoCAD
   raises on arbitrary `Item(i)` -- but it drops entities *silently*, which is PLAYBOOK 43's
   failure mode exactly: a recon with nothing in it, reported as a clean zero. `iter_block`
   below keeps the swallow and **counts it**, so the caller can flag it.

## Invariant 8

Nothing in this module -- or anywhere in `cadkit` -- calls `.Save()` or `.SaveAs()`. The user
saves. `tests/test_no_save.py` enforces it by AST scan, so the rule is structural rather than
remembered.
"""
from __future__ import annotations

import os
import time
from typing import Any, Callable, Iterator

from .config import Config
from .log import get_logger
from .results import Refused

log = get_logger(__name__)

try:  # pragma: no cover - present on Windows, absent on CI linux
    import pythoncom
    import win32com.client
    from win32com.client import VARIANT

    _COM_ERROR: tuple = (pythoncom.com_error,)
    _HAVE_COM = True
except ImportError:  # pragma: no cover
    pythoncom = None  # type: ignore[assignment]
    win32com = None  # type: ignore[assignment]
    VARIANT = None  # type: ignore[assignment]
    _COM_ERROR = ()
    _HAVE_COM = False

#: Messages that mean "AutoCAD is mid-command, ask again" rather than "you are wrong".
#: From e11lib.retry; -2147418111 is RPC_E_CALL_REJECTED.
BUSY = ("rejected", "busy", "-2147418111", "2147418111")

#: Additionally tolerated by tier 2, from rt.robust. These signal a *poisoned enumerator*:
#: the collection itself has stopped being walkable, so there is no single call to retry.
POISONED = ("unknown>", "does not support enumeration", "item.")

_DEFAULT = Config()


def _require_com() -> None:
    if not _HAVE_COM:
        raise Refused("pywin32 is not available; COM calls cannot run here")


def _is_busy(ex: BaseException) -> bool:
    m = str(ex).casefold()
    return any(tok in m for tok in BUSY)


def _is_poisoned(ex: BaseException) -> bool:
    m = str(ex).casefold()
    return any(tok in m for tok in POISONED)


# ---------------------------------------------------------------- tier 1: one call
def retry(fn: Callable[[], Any], n: int | None = None, wait: float | None = None) -> Any:
    """Re-run ONE call through a transient busy/rejected error. From `e11lib.retry`.

    Anything that is not a busy signal re-raises immediately -- a real error must not be
    retried twenty times into a timeout.
    """
    n = _DEFAULT.retry_n if n is None else n
    wait = _DEFAULT.retry_wait if wait is None else wait
    last: BaseException | None = None
    for i in range(n):
        try:
            return fn()
        except _COM_ERROR as ex:  # type: ignore[misc]
            if not _is_busy(ex) or i == n - 1:
                raise
            last = ex
            log.debug("retry %d/%d after %s", i + 1, n, str(ex)[:60])
            time.sleep(wait)
    raise last  # pragma: no cover - unreachable; the loop either returns or raises


# ---------------------------------------------------------------- tier 2: a whole scan
def robust(fn: Callable[[], Any], n: int | None = None, wait: float | None = None) -> Any:
    """Re-run a WHOLE scan when a rejection poisons the live enumerator. From `rt.robust`.

    Tier 1 cannot help here: once `Documents`/`Block` stops enumerating, the object you would
    retry no longer works. The only recovery is to start the walk over. `rt.robust` printed
    each restart to stdout; this logs to stderr, because stdout is the MCP transport.
    """
    n = _DEFAULT.robust_n if n is None else n
    wait = _DEFAULT.robust_wait if wait is None else wait
    last: BaseException | None = None
    catch: tuple = _COM_ERROR + (AttributeError, TypeError)
    for i in range(n):
        try:
            return fn()
        except catch as ex:  # type: ignore[misc]
            if not (_is_busy(ex) or _is_poisoned(ex)):
                raise
            last = ex
            log.warning("robust attempt %d/%d hit %r - restarting scan",
                        i + 1, n, str(ex)[:60])
            time.sleep(wait)
    raise Refused(f"scan failed {n} times, last: {last}")


# ---------------------------------------------------------------- the application
def acad() -> Any:
    """The RUNNING AutoCAD. Never `Dispatch`, which would launch one.

    `ondisk_check.py` and `s31_l2_diff.py` use `Dispatch` deliberately, to get at ObjectDBX
    without a session; that belongs in `cadkit.dbx`, not here.
    """
    _require_com()
    return retry(lambda: win32com.client.GetActiveObject("AutoCAD.Application"))


def pt(x: float, y: float, z: float = 0.0) -> Any:
    """A VARIANT point, which is what COM wants. From `e11lib.pt`."""
    _require_com()
    return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, (float(x), float(y), float(z)))


def quiescent(app: Any = None) -> dict:
    """Is AutoCAD idle and answering? From `probe_q.py`. Returns a dict; raises nothing.

    `Documents.Count` is the real probe -- it raises while COM is wedged, which is why
    `wait_q.py` calls it rather than trusting `IsQuiescent` alone.
    """
    out: dict = {"reachable": False, "quiescent": None, "visible": None,
                 "documents": None, "active": None, "error": None}
    try:
        a = app or acad()
        out["reachable"] = True
        out["quiescent"] = bool(retry(lambda: a.GetAcadState().IsQuiescent))
        out["visible"] = bool(retry(lambda: a.Visible))
        out["documents"] = int(retry(lambda: a.Documents.Count))
        try:
            out["active"] = retry(lambda: a.ActiveDocument.FullName)
        except Exception as ex:
            out["active"] = None
            out["error"] = f"no active document: {str(ex)[:80]}"
    except Exception as ex:
        out["error"] = str(ex)[:160]
    return out


def wait_quiescent(timeout: float = 240.0, poll: float = 1.0) -> tuple[bool, str]:
    """Block until AutoCAD is up, idle and enumerating. From `wait_q.py`.

    `wait_q.py` exits 0/1; a server cannot exit, so this returns `(ready, message)`.
    """
    deadline = time.time() + timeout
    last = "never probed"
    while time.time() < deadline:
        st = quiescent()
        if st["reachable"] and st["quiescent"] and st["documents"] is not None:
            return True, f"ready, {st['documents']} document(s)"
        last = st["error"] or f"quiescent={st['quiescent']}"
        time.sleep(poll)
    return False, f"not ready after {timeout:.0f}s: {last}"


# ---------------------------------------------------------------- documents
def find_doc(path: str, app: Any = None) -> Any | None:
    """The OPEN document at `path`, or None.

    Matches on `normcase(FullName)`, as `e11lib.get_doc` does. Deliberately string-based:
    AutoCAD reports one spelling of the path and only that spelling, so a junction literal
    will not match a live `FullName` here however the filesystem resolves it. That is
    invariant 7's scar, and the fix belongs upstream in `cadkit.paths`, not in a looser
    comparison here -- see `paths.same_file` for the distinction.
    """
    a = app or acad()
    want = os.path.normcase(os.path.abspath(path))

    def _scan() -> Any | None:
        for d in a.Documents:
            try:
                if os.path.normcase(d.FullName) == want:
                    return d
            except Exception:  # pragma: no cover - a document mid-close
                continue
        return None

    return robust(_scan)


def get_doc(path: str, open_if_needed: bool = True, app: Any = None) -> Any:
    """From `e11lib.get_doc`, with the silent None removed.

    `e11lib` returns None when the drawing is not open and `open_if_needed` is False, and 42
    call sites then write `assert doc, "not open: " + path`. A typed refusal says the same
    thing once.
    """
    a = app or acad()
    d = find_doc(path, app=a)
    if d is not None:
        return d
    if not open_if_needed:
        raise Refused(f"not open: {path}", path=path)
    if not os.path.exists(path):
        raise Refused(f"no such drawing: {path}", path=path)
    retry(lambda: a.Documents.Open(path))
    time.sleep(2)
    d = find_doc(path, app=a)
    if d is None:
        #: Fall back to e11lib's behaviour, but say so -- ActiveDocument after an Open is a
        #: guess, and PLAYBOOK 19 records two drawings sharing a basename where it is wrong.
        log.warning("opened %s but could not match it by FullName; using ActiveDocument",
                    os.path.basename(path))
        return retry(lambda: a.ActiveDocument)
    return d


def regen(doc: Any) -> None:
    """A COM edit does not refresh the screen. PLAYBOOK 12."""
    retry(lambda: doc.Regen(1))


# ---------------------------------------------------------------- walking
class BlockWalk:
    """The result of walking a block: the entities, and how many were dropped.

    `skipped` is the point. Every walk in the source library swallows `Item(i)` failures to
    survive a mid-command AutoCAD, and so can return a short list that reads as a clean
    answer. A caller that sees `skipped > 0` knows its count is a floor, not a total.
    """

    __slots__ = ("items", "skipped", "total")

    def __init__(self, items: list, skipped: int, total: int):
        self.items = items
        self.skipped = skipped
        self.total = total

    @property
    def complete(self) -> bool:
        return self.skipped == 0

    def __iter__(self) -> Iterator[Any]:
        return iter(self.items)

    def __len__(self) -> int:
        return len(self.items)

    def __repr__(self) -> str:
        return f"BlockWalk({len(self.items)} of {self.total}, skipped={self.skipped})"


def walk_block(blk: Any) -> BlockWalk:
    """Enumerate a block by index, keeping the swallow but counting it.

    Indexed access, not `for e in blk`: `sheetsafe.py` iterates the collection directly while
    `e11lib.layout_viewports` uses `blk.Item(i)`, and those two can disagree about ordinal
    position when an entity raises mid-walk. Ordinal position is load-bearing -- PLAYBOOK 22's
    "a layout's first viewport is not a real viewport" rule is purely positional -- so there
    must be exactly one way to count.
    """
    items: list = []
    skipped = 0
    total = int(robust(lambda: blk.Count))
    for i in range(total):
        try:
            items.append(blk.Item(i))
        except Exception:
            skipped += 1
    if skipped:
        log.warning("walk_block dropped %d of %d entities", skipped, total)
    return BlockWalk(items, skipped, total)


def real_viewports(layout: Any) -> BlockWalk:
    """A layout's PLOTTED viewports -- the first `AcDbViewport` is not one of them.

    PLAYBOOK 22: the first `AcDbViewport` in a layout is that layout's own overall
    pseudo-viewport. It never plots, and its Width/Height/scale merely record the editor's
    current zoom, so it changes whenever the tab is activated -- including by a render. Both
    `e11lib.layout_viewports` and `sheetsafe.py` skip it; this is the single implementation.
    """
    walk = walk_block(layout.Block)
    vps: list = []
    seen_first = False
    for e in walk:
        try:
            if e.ObjectName != "AcDbViewport":
                continue
        except Exception:  # pragma: no cover
            continue
        if not seen_first:
            seen_first = True
            continue
        vps.append(e)
    return BlockWalk(vps, walk.skipped, walk.total)


def plotted_layouts(doc: Any, cfg: Config | None = None) -> list:
    """Deliberable sheet layouts: not model space, not matching the scratch fence."""
    cfg = cfg or _DEFAULT
    out = []
    for lay in robust(lambda: list(doc.Layouts)):
        try:
            if lay.ModelType or cfg.skip_layout.search(lay.Name):
                continue
        except Exception:  # pragma: no cover
            continue
        out.append(lay)
    return sorted(out, key=lambda l: getattr(l, "TabOrder", 0))


def layout_viewports(doc: Any) -> list:
    """`(layout_name, viewport)` across all non-model layouts. From `e11lib.layout_viewports`.

    Kept at this signature because the job-side shim re-exports it and 350 scripts import it.
    """
    out = []
    for lay in robust(lambda: list(doc.Layouts)):
        try:
            if lay.ModelType:
                continue
        except Exception:  # pragma: no cover
            continue
        for vp in real_viewports(lay):
            out.append((lay.Name, vp))
    return out
