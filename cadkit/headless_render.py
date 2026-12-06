"""Render a layout in accoreconsole: `-EXPORT` to PDF, then the same proof as the live side.

The live `cadkit.render` drives `-PLOT` in the user's AutoCAD and names the layout's media
explicitly. The console has no ActiveX to read `CanonicalMediaName` from, so this uses
`-EXPORT` with "Detailed plot configuration? No", which plots with the layout's own page
setup -- and then **asserts the page size exactly as the live side does**. The scar invariant
3 exists for (a plot that succeeds on the wrong paper) is caught the same way: by measuring
the reply, not by trusting the request.

Measured on the real console (AutoCAD 2025, an ARCH D sheet): an export run takes ~3 s,
`(command "_.-EXPORT" ...)` from LISP returns with the PDF complete even with
BACKGROUNDPLOT=2, and a 170-character output path is fine when it is built up with
`headless.set_string`. Model space is refused: its `-EXPORT` prompts differ (HANDOFF).

What a run tells us comes back through the log, one record per line:

* `LAYOUT|name|tab|device|media` for every layout (from the ACAD_LAYOUT dictionary, since
  `layoutlist` is undefined in the console);
* `VP code=value` lines in `cadkit.lisp.parse_dxf`'s format, for `model_window`;
* `EXPORT|done`, `EXPORT|missing` or `EXPORT|wrong-tab|<ctab>`.

A layout name is checked twice: in Python against the listing, and in LISP against CTAB
before exporting, because `(setvar "CTAB" "<no such layout>")` errors without stopping the
script and the export would then plot whichever tab was current.
"""
from __future__ import annotations

import os

from . import headless
from .config import Config
from .lisp import parse_dxf
from .render import assert_page_size, finish, map_model_window, unique_name
from .results import Refused
from .state import VIEWPORT_CODES

MODEL = "Model"

#: Lists every layout through cklog. Group 3 in the dictionary is the layout's name; in the
#: LAYOUT object 71 is the tab order, 2 the plot device, 4 the canonical media name.
LAYOUTS_LISP = [
    '(defun ckr:s (v) (if (= (type v) (quote STR)) v ""))',
    '(setq ckr:nm nil)',
    '(foreach p (dictsearch (namedobjdict) "ACAD_LAYOUT")',
    '  (cond ((= (car p) 3) (setq ckr:nm (cdr p)))',
    '        ((= (car p) 350) (setq ckr:e (entget (cdr p)))',
    '         (cklog (strcat "LAYOUT|" ckr:nm "|" (itoa (cdr (assoc 71 ckr:e)))',
    '                        "|" (ckr:s (cdr (assoc 2 ckr:e))) "|" (ckr:s (cdr (assoc 4 ckr:e))))))))',
]

#: Viewports as `VP code=value` lines -- `cadkit.state.harvest_dxf`'s program, rewritten
#: without `vl-prin1-to-string` and in lines the console will not truncate.
VIEWPORTS_LISP = [
    '(defun ckr:v (v)',
    '  (cond ((= (type v) (quote STR)) (strcat "\\"" v "\\""))',
    '        ((= (type v) (quote INT)) (itoa v))',
    '        ((= (type v) (quote REAL)) (rtos v 2 10))',
    '        ((= (type v) (quote LIST))',
    '         (strcat "(" (rtos (car v) 2 10) " " (rtos (cadr v) 2 10)',
    '                 (if (caddr v) (strcat " " (rtos (caddr v) 2 10)) "") ")"))',
    '        (T "\\"?\\"")))',
    '(setq ckr:ss (ssget "_X" (quote ((0 . "VIEWPORT")))) ckr:i 0)',
    '(if ckr:ss (while (< ckr:i (sslength ckr:ss))',
    '  (setq ckr:e (entget (ssname ckr:ss ckr:i)))',
    '  (foreach c (list ' + " ".join(str(c) for c in VIEWPORT_CODES) + ')',
    '    (if (assoc c ckr:e) (cklog (strcat "VP " (itoa c) "=" (ckr:v (cdr (assoc c ckr:e)))))))',
    '  (setq ckr:i (1+ ckr:i))))',
]


def export_lines(pdf: str, layout: str) -> list[str]:
    """Make `layout` current and `-EXPORT` it to `pdf`, refusing in LISP if CTAB did not take."""
    return (headless.set_string("ckr:pdf", headless.lisp_path(pdf))
            + headless.set_string("ckr:lay", layout)
            + ['(setvar "CTAB" ckr:lay)',
               '(if (and (= (strcase (getvar "CTAB")) (strcase ckr:lay)) (= (getvar "TILEMODE") 0))',
               '  (progn (command "_.-EXPORT" "_P" "_C" "_N" ckr:pdf)',
               '    (setq ckr:n 0)',
               '    (while (and (> (logand 3 (getvar "CMDACTIVE")) 0) (< ckr:n 5))',
               '      (command "") (setq ckr:n (1+ ckr:n)))',
               '    (cklog (strcat "EXPORT|" (if (findfile ckr:pdf) "done" "missing"))))',
               '  (cklog (strcat "EXPORT|wrong-tab|" (getvar "CTAB"))))'])


# ------------------------------------------------------------------ reading the log
def _records(log_text: str | None, tag: str) -> list[str]:
    return [ln for ln in (log_text or "").splitlines() if ln.startswith(tag)]


def parse_layouts(log_text: str | None) -> list[dict]:
    out = []
    for ln in _records(log_text, "LAYOUT|"):
        parts = ln.split("|")
        if len(parts) != 5:
            raise Refused(f"unreadable layout record in the run's log: {ln!r}")
        out.append({"name": parts[1], "tab": int(parts[2]), "device": parts[3],
                    "media": parts[4]})
    if not out:
        raise Refused("the run listed no layouts at all; every drawing has at least Model, so "
                      "the listing failed rather than finding none.")
    return sorted(out, key=lambda l: l["tab"])


def parse_viewports(log_text: str | None) -> list[dict]:
    return parse_dxf("\n".join(_records(log_text, "VP ")), tag="VP")


def export_status(log_text: str | None) -> str:
    rec = _records(log_text, "EXPORT|")
    return rec[-1].split("|", 1)[1] if rec else "not reached"


def choose_layout(layouts: list[dict], name: str | None, cfg: Config) -> tuple[dict, list[str]]:
    """The layout to export, and flags. The live side's rules: plotted layouts only, never
    `[0]` silently, and a name that is not there is a refusal listing the ones that are."""
    names = plotted(layouts, cfg)
    plotted_ = [l for l in layouts if l["name"] in names]
    if name:
        if name.strip().lower() == MODEL.lower():
            raise Refused("backend='headless' does not render Model: -EXPORT's prompts differ "
                          "in model space. Render the layout whose viewport shows the area -- "
                          "model_window= finds it for you.", **({"layouts": names} if names else {}))
        hit = [l for l in plotted_ if l["name"] == name]
        if not hit:
            raise Refused(f"no plotted layout named {name!r}; have {names}", layout=name)
        return hit[0], []
    if not plotted_:
        raise Refused("this drawing has no plotted layouts", layouts=[l["name"] for l in layouts])
    flags = []
    if len(plotted_) > 1:
        flags.append(f"no layout given; rendered {names[0]!r} (first by tab order) of {names}")
    return plotted_[0], flags


def plotted(layouts: list[dict], cfg: Config) -> list[str]:
    """The layout names a render may choose from, in tab order: not Model, not skipped."""
    return [l["name"] for l in layouts if l["name"] != MODEL and not cfg.skip_layout.search(l["name"])]


# ------------------------------------------------------------------ the render
def list_layouts(staged: str, *, work_dir: str, cfg: Config | None = None) -> list[dict]:
    """Every layout of `staged`, in tab order. One console run."""
    cfg = cfg or Config()
    return parse_layouts(_run(staged, LAYOUTS_LISP, work_dir, cfg, "listing").log_text)


def _run(staged: str, body: list[str], work_dir: str, cfg: Config, what: str):
    r = headless.run(staged, body, save=False, work_dir=work_dir, cfg=cfg)
    if not r.ok:
        raise Refused(f"the headless {what} run failed: " + "; ".join(r.flags),
                      run={"status": r.status, "seconds": round(r.seconds, 1), "log": r.log_text,
                           "stdout_tail": r.stdout_tail, "script": r.script})
    return r


def render(staged: str, out_dir: str, *, work_dir: str, layout: str | None = None,
           paper_window=None, model_window=None, dpi: int | None = None,
           measure_ink: bool = False, attach: bool = False, cfg: Config | None = None,
           stem: str = "render", fonts: str = "refuse") -> dict:
    """Export one layout of `staged` to a unique PDF, assert its paper, and finish as live does.

    One console run when the layout is named; two when it has to be found first (no layout,
    or a `model_window`, whose covering viewport decides the sheet).

    `fonts`: "refuse" (the default, when `cfg.refuse_font_substitution`) refuses a PDF from a
    run whose console reported a missing font -- the drawing or an xref names a font this PC
    lacks, so AutoCAD drew other letters (Awad, 2026-12-05: lowercase room names that read as
    capitals on the author's PC). "review" returns it, marked `deliverable: false`: fine for an
    overlay, where both sides substitute alike, and for looking.
    """
    cfg = cfg or Config()
    if fonts not in ("refuse", "review"):
        raise Refused(f"fonts={fonts!r}: 'refuse' or 'review'.")
    if model_window is not None and paper_window is not None:
        raise Refused("pass model_window or paper_window, not both: they are two different "
                      "coordinate systems and nothing can reconcile them for you.",
                      model_window=list(model_window), paper_window=list(paper_window))
    if layout is not None and layout.strip().lower() == MODEL.lower():
        #: Before any run, not after: Model passes the CTAB check (it is a real tab), and its
        #: -EXPORT prompts take "_C" as an invalid keyword and hang the console to the timeout.
        choose_layout([], layout, cfg)
    flags: list[str] = []
    runs: list[float] = []
    mapped = None
    if layout is None or model_window is not None:
        r = _run(staged, LAYOUTS_LISP + (VIEWPORTS_LISP if model_window is not None else []),
                 work_dir, cfg, "listing")
        runs.append(r.seconds)
        layouts = parse_layouts(r.log_text)
        if model_window is not None:
            mapped = map_model_window(parse_viewports(r.log_text), model_window, layout)
            paper_window, layout = mapped["paper_window"], mapped["layout"]
        lay, more = choose_layout(layouts, layout, cfg)
        flags += more
        layout = lay["name"]

    os.makedirs(out_dir, exist_ok=True)
    pdf = os.path.join(out_dir, unique_name(stem, "pdf"))
    r = _run(staged, LAYOUTS_LISP + export_lines(pdf, layout), work_dir, cfg, "export")
    runs.append(r.seconds)
    lay, _ = choose_layout(parse_layouts(r.log_text), layout, cfg)
    status = export_status(r.log_text)
    if status != "done" or not os.path.isfile(pdf) or os.path.getsize(pdf) == 0:
        raise Refused(f"-EXPORT produced no PDF (log says {status!r}). This is a failed export, "
                      "not an empty sheet.", layout=layout, pdf=pdf, log=r.log_text,
                      stdout_tail=r.stdout_tail)
    missing = r.fonts
    if missing and fonts == "refuse" and cfg.refuse_font_substitution:
        raise Refused(
            "the export ran with missing fonts, so this PDF does not show the drawing's real "
            "lettering and is not a deliverable: "
            + "; ".join(f"{m['missing']} -> {m['substitute'] or 'nothing (may not plot)'}"
                        for m in missing)
            + ". Install the fonts, or convert the styles (Office Standards 5). "
              "fonts='review' returns the PDF for looking, marked not a deliverable.",
            fonts_missing=missing, pdf=pdf, layout=layout)
    size = assert_page_size(pdf, cfg)
    #: -EXPORT plots through AutoCAD's own PDF preset, not the layout's device (plot.log on the
    #: real console: "AutoCAD PDF (General Documentation).pc3" for a "DWG To PDF.pc3" layout),
    #: on the layout's media. So the device is reported as the layout's, and named as such.
    out = {"pdf": pdf, "layout": lay["name"], "media": lay["media"],
           "layout_device": lay["device"], "exported_with": "-EXPORT (AutoCAD PDF preset)",
           "page_size_in": [round(size[0], 3), round(size[1], 3)], "asserted": True,
           "console_seconds": [round(s, 1) for s in runs]}
    out = finish(out, out_dir, paper_window=paper_window, mapped=mapped, dpi=dpi,
                 measure_ink=measure_ink, attach=attach, cfg=cfg, stem=stem)
    if missing:
        out["fonts_missing"] = missing
        out["deliverable"] = False
        flags.append("NOT A DELIVERABLE: rendered with substituted fonts ("
                     + ", ".join(m["missing"] for m in missing) + ")")
    out["flags"] = flags
    return out
