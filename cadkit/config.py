"""The ONE place drafting conventions live.

MCP_DESIGN.md §8.1 was answered "assume PJC, config-overridable". So these are PJC defaults --
ARCH D 36x24, title block at the origin, plot origin at the origin -- and `cad_check` asserts
them hard, because an assertion that can be satisfied by anything catches nothing. A different
job overrides them in one place instead of editing scattered literals.

Precedence, lowest to highest: these defaults -> `cadkit.toml` in the JOB folder -> environment.

Everything here used to be a literal somewhere in _claude/scripts:
  SHEET_W/SHEET_H         ndlib.py:241
  TB_BASE / TB_HINT       ndlib.py:240,244
  SKIP_LAYOUT             print_set.py:16 and nd_dump.py:45, duplicated verbatim
  DBX_VERSIONS            ondisk_check.py's ladder; most other call sites hardcoded ".25"
  LAYOUT/MEDIA/...        read straight from os.environ in render.py
"""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field, replace
from typing import Any

_TRUE = {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Config:
    # ---- sheet geometry -----------------------------------------------------
    sheet_w: float = 36.0
    sheet_h: float = 24.0
    #: Tolerance for "is this inside the sheet", in paper inches.
    sheet_tol: float = 0.01

    # ---- the standing sheet invariants cad_check asserts --------------------
    #: Required plot origin. A nonzero origin silently shifts everything that plots.
    plot_origin: tuple[float, float] = (0.0, 0.0)
    #: Required title-block insertion point.
    title_block_at: tuple[float, float] = (0.0, 0.0)
    #: Plot style table. Empty (or None) disables the check -- a job writes `ctb = ""`,
    #: since TOML has no null and `with_overrides` drops None on purpose.
    #:
    #: PJCPlot.ctb is the house plot style, set as the default on 2026-11-27. It is the
    #: *standard*, not the majority: an ObjectDBX survey of the 44 Ajit deliverables that day
    #: found 23 plotted layouts on PJCPlot.ctb and 28 on acad.ctb, so this default makes
    #: `cad_check` flag MORE sheets than `acad.ctb` did, not fewer. That is the point. The
    #: split is not random -- the sheets PJC drew (A4/A5/A6/CS/D1/E1/S1/S2) are on PJCPlot,
    #: the boilerplate notes sheets (A0.x/SN1.x/EN1.x), the plumbing set, the SD details and
    #: S4.1 are on acad -- and S3.1 is PJCPlot on Lot 1 and acad on Lot 2, which is the kind
    #: of drift a flag is for. A job that really plots through something else says so in its
    #: own `cadkit.toml` rather than lowering this.
    ctb: str | None = "PJCPlot.ctb"
    #: Expected canonical media name fragment, matched case-insensitively against
    #: `Layout.CanonicalMediaName`. This is invariant 3's teeth: after the 2026-11-12 OS
    #: reinstall the DWG-To-PDF default became Letter and every 36x24 render came back
    #: 11x8.5 with the plan missing -- and the plot *succeeded*.
    media_hint: str = "ARCH"
    #: Viewports on plotted layouts must be display-locked.
    require_locked_viewports: bool = True

    # ---- fences -------------------------------------------------------------
    #: Layouts that are scratch, not deliverable sheets.
    skip_layout: re.Pattern = field(
        default_factory=lambda: re.compile(r"LIBRARY|REVIEW|DRAFTS|^Layout\d*$", re.I))
    #: Title-block layer names, exact (casefolded).
    tb_base: frozenset = frozenset({"title block"})
    #: Title-block layer name hints. Deliberately layer-NAME only: see cadkit.text.is_tb_layer
    #: for why no block-table call is allowed here.
    tb_hint: re.Pattern = field(
        default_factory=lambda: re.compile(r"title|sheet\s*(no|number)|border", re.I))
    #: Layers cad_undo is allowed to DELETE a created entity from. Inherited from
    #: fp_undo.py's OK_LAYERS: a stale or wrong handle list must not delete someone
    #: else's work. Empty means "refuse every delete".
    undo_ok_layers: frozenset = frozenset()

    # ---- render -------------------------------------------------------------
    plot_offset: str = "0,0"
    #: Interpreter for the pymupdf rasterize step. Empty means "the one we are already in".
    #: Never hardcode a version path again -- a `py -3.11` literal is exactly what went stale.
    py_raster: str = ""
    dpi_full: int = 60
    dpi_crop: int = 150
    #: Seconds to wait for -PLOT to produce a file.
    plot_timeout: float = 90.0
    #: Longest edge of the render copy handed back inline, in pixels. See
    #: cadkit.render.attachment: the PNG on disk stays full size, and the ink is always
    #: measured on that, never on the copy.
    attach_max_px: int = 1400
    #: Over this many bytes the copy is described but not sent.
    attach_max_bytes: int = 4194304

    # ---- headless (cadkit.headless) -----------------------------------------
    #: accoreconsole.exe, the GUI-less AutoCAD that runs one script on one drawing.
    acc_exe: str = r"C:\Program Files\Autodesk\AutoCAD 2025\accoreconsole.exe"
    #: Seconds before a headless run is killed. Not optional: a wrong prompt answer hangs the
    #: console forever, and nothing else will end it.
    acc_timeout: float = 90.0
    #: The folder headless scripts may inline AutoLISP libraries from, by name
    #: (`cad_plan(lisp=["SC1"])`). The console's SECURELOAD blocks `(load ...)`, so a library
    #: is pasted into the script instead -- which makes this folder a trust boundary: only
    #: files in it, never a path, and the plan records each file's hash.
    lisp_dir: str = os.path.join(os.path.expanduser("~"), "Documents", "AutoCAD", "Lisp")

    # ---- office standards (cadkit.standards) --------------------------------
    #: The office's machine-readable standards (for PJC, `pjc_standards.toml` beside the
    #: Office Standards). Empty means none: `cad_check` then checks only the sheet invariants
    #: above and says so. A path, not a default under anyone's OneDrive: the file is the
    #: office's, and where it lives is each user's setup.
    standards: str = ""
    #: A headless PDF whose console run reported a missing font is refused (Office Standards
    #: section 2: no substituted fonts in anything issued). `cad_render(fonts="review")` gets
    #: it anyway, marked not a deliverable; `cad_compare` always renders that way.
    refuse_font_substitution: bool = True

    # ---- COM ----------------------------------------------------------------
    #: ObjectDBX version ladder, tried in order. AutoCAD 2025 is "25".
    dbx_versions: tuple = ("25", "24", "23", "")
    #: retry(): one call, on a transient "rejected"/"busy".
    retry_n: int = 20
    retry_wait: float = 1.5
    #: robust(): a WHOLE scan, because a rejection poisons the live enumerator.
    robust_n: int = 8
    robust_wait: float = 3.0

    # ---- the guarantees, as switches ---------------------------------------
    #: cad_modify refuses without a hash-matching cad_plan. Turning this off defeats the
    #: single most load-bearing invariant in the design (§4.2); it exists only for tests.
    require_plan: bool = True
    #: Writers refuse until cad_get_skill has been called, mirroring pyrevit's required
    #: get_skill("revit-scripting").
    require_skill: bool = True
    #: How long a cad_plan stays claimable, in seconds.
    plan_ttl: float = 900.0

    def media_ok(self, canonical_media_name: str) -> bool:
        """Does this layout's media match what we expect to plot on?"""
        if not self.media_hint:
            return True
        return self.media_hint.casefold() in (canonical_media_name or "").casefold()

    def with_overrides(self, **kw: Any) -> "Config":
        return replace(self, **{k: v for k, v in kw.items() if v is not None})


_SCALARS: dict = {
    "sheet_w": float, "sheet_h": float, "sheet_tol": float,
    "ctb": str, "media_hint": str, "require_locked_viewports": bool,
    "plot_offset": str, "py_raster": str,
    "dpi_full": int, "dpi_crop": int, "plot_timeout": float,
    "attach_max_px": int, "attach_max_bytes": int,
    "retry_n": int, "retry_wait": float, "robust_n": int, "robust_wait": float,
    "require_plan": bool, "require_skill": bool, "plan_ttl": float,
    "acc_exe": str, "acc_timeout": float, "lisp_dir": str,
    "standards": str, "refuse_font_substitution": bool,
}

#: Env var -> field. Keeps the names the scripts already use.
_ENV = {
    "MEDIA": "media_hint",
    "PLOT_OFFSET": "plot_offset",
    "PY_RASTER": "py_raster",
    "CADKIT_CTB": "ctb",
    "CADKIT_SHEET_W": "sheet_w",
    "CADKIT_SHEET_H": "sheet_h",
    "CADKIT_REQUIRE_PLAN": "require_plan",
    "CADKIT_REQUIRE_SKILL": "require_skill",
    "CADKIT_ACC": "acc_exe",
    "CADKIT_LISP_DIR": "lisp_dir",
    "CADKIT_STANDARDS": "standards",
}


def _coerce(field_name: str, raw: Any) -> Any:
    typ = _SCALARS[field_name]
    if typ is bool:
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().casefold() in _TRUE
    return typ(raw)


def load(job_dir=None, env=None) -> Config:
    """Build a Config from defaults, then `<job>/cadkit.toml`, then the environment."""
    cfg = Config()
    env = os.environ if env is None else env

    if job_dir:
        toml_path = os.path.join(str(job_dir), "cadkit.toml")
        if os.path.exists(toml_path):
            with open(toml_path, "rb") as fh:
                data = tomllib.load(fh)
            table = data.get("cadkit", data)
            over: dict = {}
            for key, raw in table.items():
                if key in _SCALARS:
                    over[key] = _coerce(key, raw)
                elif key in ("plot_origin", "title_block_at") and len(raw) == 2:
                    over[key] = (float(raw[0]), float(raw[1]))
                elif key in ("skip_layout", "tb_hint"):
                    over[key] = re.compile(raw, re.I)
                elif key in ("tb_base", "undo_ok_layers"):
                    over[key] = frozenset(str(v).casefold() for v in raw)
                elif key == "dbx_versions":
                    over[key] = tuple(str(v) for v in raw)
            cfg = replace(cfg, **over)

    env_over: dict = {}
    for var, field_name in _ENV.items():
        if env.get(var):
            env_over[field_name] = _coerce(field_name, env[var])
    if env_over:
        cfg = replace(cfg, **env_over)
    return cfg
