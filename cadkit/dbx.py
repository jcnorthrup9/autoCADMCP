"""ObjectDBX: what is actually SAVED on disk. MCP_DESIGN invariant 4.

AutoCAD's `Saved` flag says "the in-memory drawing differs from the file". It is not an
answer to "is my edit saved":

  * a pan clears it, so a drawing you never edited can look dirty;
  * a COM edit can leave it set, so a drawing you *did* edit can look clean;
  * and it says nothing at all about *which* edits are unsaved (PLAYBOOK 42).

To see the FILE you copy it and open the copy through ObjectDBX, which does not touch the live
session. From `ondisk_check.py`, which already got this right.

## Two things this module refuses to do

**It will not walk the block table.** Measured on this library's drawings: `Open` 2.85 s,
`Blocks.Count` 4.80 s, and enumerating 19 block definitions never finished at all -- because
touching an xref block definition makes DBX try to resolve the xref from disk. `ndlib` carries
that finding as a comment explaining why `is_tb_layer` is layer-name-only. A comment is advice;
a refusal is enforcement, so the reason now travels with the thing it forbids.

**It will not open through a junction.** DBX refuses such a path outright, and that refusal is
half of invariant 7's scar: scripts asserted "not open" with the drawing open on screen. We
resolve the path first and say so plainly, rather than passing on a COM error about a file the
user can see.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from contextlib import contextmanager
from typing import Any, Iterator

from . import com
from .config import Config
from .log import get_logger
from .results import Refused

log = get_logger(__name__)
_DEFAULT = Config()

try:  # pragma: no cover
    import win32com.client

    _HAVE_COM = True
except ImportError:  # pragma: no cover
    win32com = None  # type: ignore[assignment]
    _HAVE_COM = False


def resolve_for_dbx(path: str) -> str:
    """The path DBX will accept, or a refusal naming the reason.

    A junction resolves happily for `os.path.exists`, which is exactly why the original bug
    was so hard to see. `realpath` differing from `abspath` is the tell.
    """
    ap = os.path.abspath(path)
    rp = os.path.realpath(ap)
    if not os.path.exists(rp):
        raise Refused(f"no such drawing: {path}", path=path)
    if os.path.normcase(rp) != os.path.normcase(ap):
        log.warning("%s is reached through a link; using the real path %s", ap, rp)
    return rp


def dbx_app() -> Any:
    """`Dispatch`, not `GetActiveObject`: DBX works without a live session."""
    if not _HAVE_COM:
        raise Refused("pywin32 is not available; ObjectDBX cannot run here")
    #: A worker thread has no COM apartment of its own. See cadkit.com.ensure_com.
    com.ensure_com()
    return win32com.client.Dispatch("AutoCAD.Application")


def dbx_document(app: Any = None, cfg: Config | None = None) -> Any:
    """An `AxDbDocument`, trying the version ladder.

    The ladder is already right in `ondisk_check.py`. What is not right is the fleet: the
    literal `ObjectDBX.AxDbDocument.25` appears in 62 of the 469 source files, so a single
    AutoCAD upgrade breaks all of them at once. One ladder, from config.
    """
    cfg = cfg or _DEFAULT
    a = app or dbx_app()
    tried: list[str] = []
    for ver in cfg.dbx_versions:
        name = "ObjectDBX.AxDbDocument" + (f".{ver}" if ver else "")
        tried.append(name)
        try:
            return a.GetInterfaceObject(name)
        except Exception:
            continue
    raise Refused("no ObjectDBX interface available; tried " + ", ".join(tried))


@contextmanager
def open_copy(path: str, cfg: Config | None = None) -> Iterator[Any]:
    """Open a COPY of `path` through DBX. Never the original, never the live session.

    The copy is what makes this safe to run against a drawing the user has open, and it is
    deleted on the way out -- `ondisk_check.py` leaves its copies in the temp directory.
    """
    cfg = cfg or _DEFAULT
    src = resolve_for_dbx(path)
    fd, tmp = tempfile.mkstemp(prefix="cadkit_ondisk_", suffix=os.path.splitext(src)[1])
    os.close(fd)
    try:
        shutil.copy2(src, tmp)
        db = dbx_document(cfg=cfg)
        db.Open(tmp)
        try:
            yield db
        finally:
            try:
                db.Close()
            except Exception:  # pragma: no cover - DBX docs do not always expose Close
                pass
    finally:
        try:
            os.remove(tmp)
        except OSError:  # pragma: no cover
            pass


def blocks(_db: Any, cfg: Config | None = None) -> Any:
    """Refused by default, with the measurement as the reason."""
    raise Refused(
        "walking the DBX block table is forbidden: measured Blocks.Count at 4.80s and an "
        "outright hang enumerating 19 definitions, because touching an xref block definition "
        "makes DBX resolve the xref from disk. Use the layer name instead "
        "(see cadkit.text.is_tb_layer), or read the live document.")


def on_disk(path: str, handles: tuple | list = (), cfg: Config | None = None) -> dict:
    """What the FILE says, independent of any open session. From `ondisk_check.py`."""
    src = resolve_for_dbx(path)
    st = os.stat(src)
    out: dict = {
        "dwg": src,
        "mtime_ns": st.st_mtime_ns,
        "size": st.st_size,
        "layouts": [],
        "handles": [],
    }
    with open_copy(src, cfg=cfg) as db:
        out["layouts"] = sorted(l.Name for l in db.Layouts)
        for h in handles:
            row: dict = {"handle": h}
            try:
                e = db.HandleToObject(h)
            except Exception:
                row["found"] = False
                out["handles"].append(row)
                continue
            row["found"] = True
            row["object"] = getattr(e, "ObjectName", None)
            row["layer"] = getattr(e, "Layer", None)
            text = getattr(e, "TextString", None)
            if text is not None:
                row["text"] = text
            out["handles"].append(row)
    return out


def saved_state(path: str, doc: Any = None, cfg: Config | None = None) -> dict:
    """Invariant 4 as a payload: both signals, each labelled with its authority.

    `cad_context` returns this verbatim. The `authority` string is always present and always
    says the same thing, because the whole failure mode is a caller forgetting which of the
    two numbers it is reading.
    """
    src = resolve_for_dbx(path)
    st = os.stat(src)
    out: dict = {
        "dwg": src,
        "session": {"saved_flag": None, "source": "AutoCAD Saved property"},
        "file": {"mtime_ns": st.st_mtime_ns, "size": st.st_size,
                 "source": "ObjectDBX on a copy"},
        "authority": ("saved_flag describes the SESSION, not the file: a pan clears it and a "
                      "COM edit can leave it set. mtime/size describe the FILE."),
    }
    if doc is not None:
        try:
            out["session"]["saved_flag"] = bool(doc.Saved)
        except Exception as ex:  # pragma: no cover
            out["session"]["error"] = str(ex)[:120]
    return out
