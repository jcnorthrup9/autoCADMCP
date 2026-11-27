"""The back-compat surface the job-side shims re-export.

A job folder's 469 scripts import the kernel by bare module name -- `from e11lib import *`
(350 files), `from rt import robust` (30) -- and that works only because they are run with the
scripts folder as the working directory. None of them is edited by this migration. Instead the
kernel *files* in that folder become thin shims over this module.

Two deliberate differences from the rest of `cadkit`:

**`SCRATCH` is the scripts folder.** `cadkit.paths` exists to stop that: in the job folder
`SCRATCH == the code directory`, which is why ~1,900 generated PNGs, PDFs, JSONs and TXTs sit
among 469 source files. But 59 scripts read and write there and expect to find each other's
output, so the compat surface keeps pointing at it. New code uses `Paths.scratch`.

**It is allowed to print.** The library must not, because stdout is the MCP transport. These
scripts are CLIs whose stdout is a human's terminal, and keeping it byte-identical is the whole
point of a shim.

**`get_doc` returns None again.** `cadkit.com.get_doc` refuses when the drawing is not open,
and for the server that is right -- 50 of these scripts answer it with
`assert d, "open it first"`, so the refusal says the same thing once and says it better. But
about 85 of them answer it with `if d is None:` and a *fallback*, usually opening the file
through ObjectDBX instead, which is how a script works on a drawing that is not loaded. A
refusal makes that branch unreachable and turns a working script into a traceback. Restoring
the None is this module's job precisely because it is the only place that may differ.

`cadkit.paths` still refuses to derive the job root from `__file__`, so the shim passes it in:
the shim knows where it is, because it genuinely does sit two levels inside the job.
"""
from __future__ import annotations

import os
from typing import Any

from .com import (acad, find_doc, layout_viewports, plotted_layouts, pt,
                  real_viewports, regen, retry, robust, walk_block)
from . import com as _com
from .config import load as load_config
from .log import get_logger
from .paths import Paths
from .results import Refused, Result

log = get_logger(__name__)

__all__ = [
    "JOB", "SCRATCH", "PATHS", "CFG",
    "acad", "pt", "retry", "robust", "get_doc", "find_doc",
    "layout_viewports", "real_viewports", "plotted_layouts", "walk_block", "regen",
    "snapshot", "diff_snap", "sheet_path", "Result", "Refused",
]

_SHIMMED = False


def bind(job: str, scratch: str | None = None) -> Paths:
    """Called by the shim with the job root it derived from its own location."""
    global JOB, SCRATCH, PATHS, CFG, _SHIMMED
    PATHS = Paths(job=job, scratch=scratch)
    JOB = PATHS.job
    SCRATCH = PATHS.scratch
    CFG = load_config(PATHS.job)
    if not _SHIMMED:
        log.info("cadkit %s is serving this script via the compat shim; JOB=%s",
                 __import__("cadkit").__version__, JOB)
        _SHIMMED = True
    return PATHS


#: Resolved on import where the environment says so, else by the shim calling `bind`.
JOB: str = ""
SCRATCH: str = ""
PATHS: Paths | None = None
CFG: Any = None

if os.environ.get("CADKIT_JOB"):
    bind(os.environ["CADKIT_JOB"], os.environ.get("CADKIT_SCRATCH"))


def _require_bound() -> Paths:
    if PATHS is None:
        raise Refused(
            "the compat shim has not been bound to a job. Either set CADKIT_JOB or call "
            "cadkit.compat.bind(job=...) -- deriving the root from this module's location "
            "is exactly the bug invariant 7 exists to prevent.")
    return PATHS


# ------------------------------------------------------------------ e11lib's surface
def get_doc(path: str, open_if_needed: bool = True, app: Any = None) -> Any:
    """`e11lib.get_doc`, including the None that `cadkit.com.get_doc` refuses to return.

    The library wants a refusal: a silent None followed by `doc.ModelSpace` is an
    `AttributeError` fifty lines later, pointing at the wrong thing. But these scripts were
    written against the None, and ~85 of them branch on it to fall back to ObjectDBX, which
    is the whole mechanism by which they read a drawing that is not open. Breaking that is not
    a migration, so the compat surface keeps the old contract and `cadkit` keeps the new one.

    Only the not-open case differs. Everything else -- a missing file, a failed open, the
    basename ambiguity PLAYBOOK 19 records -- still raises, because the source raised too.
    """
    if not open_if_needed:
        #: Deliberately not try/except around com.get_doc: that would also swallow "no such
        #: drawing", which e11lib did NOT swallow. And `_com.find_doc`, not the `find_doc`
        #: this module imported, so that the application is resolved by `cadkit.com` -- one
        #: place, patchable, and never a second `GetActiveObject` from here.
        return _com.find_doc(path, app=app)
    return _com.get_doc(path, open_if_needed=True, app=app)
def snapshot(doc: Any, tag: str) -> list:
    """`e11lib.snapshot`: viewport geometry, written to `vpsnap_<tag>.json` in SCRATCH.

    Returns the flat list of viewport dicts the original returned, not the newer nested
    capture, because `diff_snap` and 350 scripts expect that shape.
    """
    from .state import capture, write

    paths = _require_bound()
    data = capture(doc, cfg=CFG)
    flat: list = []
    for layout, entry in data.get("layouts", {}).items():
        for vp in entry.get("viewports", []):
            flat.append({"layout": layout, "handle": vp["handle"], "center": vp["center"],
                         "w": vp["w"], "h": vp["h"], "scale": vp["scale"],
                         "locked": vp["locked"], "target": vp["target"]})
    write({"layouts": data.get("layouts", {}), "snapshot": flat}, paths.scratch,
          f"vpsnap_{tag}")
    return flat


def diff_snap(a: list, b: list) -> list:
    """`e11lib.diff_snap`: what moved between two `snapshot` calls, plus unlocked viewports."""
    ka = {s["handle"]: s for s in a}
    kb = {s["handle"]: s for s in b}
    probs: list = []
    for h, s in ka.items():
        t = kb.get(h)
        if not t:
            probs.append(f"viewport {h} missing")
            continue
        for k in ("center", "w", "h", "scale", "target"):
            if s[k] != t[k]:
                probs.append(f"vp {h} {k}: {s[k]} -> {t[k]}")
    for h, t in kb.items():
        if not t["locked"]:
            probs.append(f"vp {h} on {t['layout']} UNLOCKED")
    return probs


def sheet_path(sheet: str, lot: int | str) -> str:
    """`ndlib.sheet_path`, from config rather than a hardcoded table.

    The job-specific sheet maps (`SHEETS`, `ORDER`, `NESTED`, `LOTDIR = {1:"2047",
    2:"2071"}`) did not move into `cadkit` -- they describe one drawing set. A job that wants
    them keeps them in its own `cadkit.toml` or in its shim.
    """
    paths = _require_bound()
    lot_dir = str(lot)
    candidate = os.path.join(paths.job, lot_dir, sheet)
    if os.path.exists(candidate):
        return candidate
    raise Refused(
        f"no sheet {sheet!r} for lot {lot!r} under {paths.job}. The lot-directory map is "
        "job-specific: define it in the shim or in cadkit.toml, not in cadkit.")
