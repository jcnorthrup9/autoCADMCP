"""The standing sheet invariants. `sheetsafe.py`, promoted.

The rule the source states and this enforces: **viewports stay locked, the title block sits at
0,0, the plot origin is 0,0, and the plot device / media / CTB are untouched.**

Three changes on the way out of a job folder:

* `sheetsafe.py` *prints*. This returns findings, because stdout is the MCP transport and
  because a server has to be able to count problems rather than narrate them.
* It carries `tag = {"18-Ajit SD3.1 - Framing Details.dwg": "sd31L1"}` -- one job's baseline
  map, hardcoded at the only place that needed it. That becomes a `baseline` argument.
* It compares plot properties against a captured baseline when one exists *for that one
  filename*. Here any sheet can be compared against any capture.

A finding is `level`-graded because not every deviation is equal: an unlocked viewport will
silently reframe a sheet the next time someone pans, while an unreadable plot property is
usually AutoCAD being mid-command.
"""
from __future__ import annotations

from typing import Any

from .com import real_viewports, retry, robust
from .config import Config
from .log import get_logger
from .results import Result

log = get_logger(__name__)
_DEFAULT = Config()

#: Plot properties that must not drift. From `sheetsafe.py`'s baseline comparison.
GUARDED = ("plot_origin", "device", "media", "ctb", "title_block")


def _layout_props(lay: Any, cfg: Config) -> dict:
    """Read one layout's plot setup and title block. Never raises."""
    out: dict = {"name": lay.Name, "error": None}
    try:
        out["device"] = lay.ConfigName
        out["media"] = lay.CanonicalMediaName
        out["ctb"] = lay.StyleSheet
        out["plot_origin"] = [round(v, 6) for v in lay.PlotOrigin]
    except Exception as ex:
        out["error"] = str(ex)[:120]
        return out

    walk = real_viewports(lay)
    out["viewports"] = [
        {"handle": getattr(v, "Handle", None),
         "locked": bool(getattr(v, "DisplayLocked", False))}
        for v in walk
    ]
    out["viewports_skipped"] = walk.skipped

    tbs: list = []
    for e in robust(lambda: list(lay.Block)):
        try:
            if e.ObjectName != "AcDbBlockReference":
                continue
            name = str(e.EffectiveName)
        except Exception:
            continue
        if not cfg.tb_hint.search(name):
            continue
        try:
            ip = e.InsertionPoint
        except Exception:
            continue
        tbs.append({"name": name, "at": [round(ip[0], 4), round(ip[1], 4)]})
    out["title_block"] = tbs
    return out


def check(doc: Any, baseline: dict | None = None, cfg: Config | None = None) -> Result:
    """The standing invariants for one open drawing.

    `baseline` is a previously captured `{layout_name: {plot props}}`, as `cadkit.state`
    writes. Where one is given, any guarded property that has moved is a finding -- that is
    the part of `verify_same.py` which answers "did my edit disturb the sheet setup".
    """
    cfg = cfg or _DEFAULT
    name = retry(lambda: doc.FullName)
    r = Result(dwg=name)
    try:
        r.meta["saved_flag"] = bool(doc.Saved)
        r.note("saved_flag describes the SESSION, not the file (see cadkit.dbx)")
    except Exception:  # pragma: no cover
        pass

    layouts = robust(lambda: [l for l in doc.Layouts if not l.ModelType])
    #: Invariant 6: a drawing with no plotted layouts is a flagged answer, not an empty one.
    r.expect("layout")

    for lay in layouts:
        if cfg.skip_layout.search(lay.Name):
            continue
        props = _layout_props(lay, cfg)
        problems: list[str] = []

        if props["error"]:
            problems.append(f"plot properties unreadable: {props['error']}")
        else:
            if tuple(props["plot_origin"]) != tuple(cfg.plot_origin):
                problems.append(
                    f"plot origin {tuple(props['plot_origin'])} != "
                    f"{tuple(cfg.plot_origin)}; everything that plots is shifted")
            if "render" in str(props["device"]).casefold():
                problems.append(f"plot device is a renderer: {props['device']}")
            if not cfg.media_ok(props["media"]):
                problems.append(
                    f"media {props['media']!r} does not match {cfg.media_hint!r}; "
                    "this is how a sheet comes back Letter")
            if cfg.ctb and str(props["ctb"]).casefold() != cfg.ctb.casefold():
                problems.append(f"plot style table is {props['ctb']!r}, expected {cfg.ctb!r}")

            if cfg.require_locked_viewports:
                unlocked = [v["handle"] for v in props["viewports"] if not v["locked"]]
                if unlocked:
                    problems.append(
                        f"UNLOCKED viewports {unlocked}; a pan will silently reframe the "
                        "sheet")
            if props["viewports_skipped"]:
                #: Ordinal position decides which viewport is the layout's own pseudo one,
                #: so a swallowed entity makes this whole answer provisional.
                problems.append(
                    f"{props['viewports_skipped']} entities were skipped while walking this "
                    "layout, so the viewport list may be wrong")

            for tb in props["title_block"]:
                if tuple(tb["at"]) != tuple(cfg.title_block_at):
                    problems.append(
                        f"title block {tb['name']!r} at {tuple(tb['at'])}, expected "
                        f"{tuple(cfg.title_block_at)}")

        if baseline and lay.Name in baseline:
            was = baseline[lay.Name]
            now = {"plot_origin": props.get("plot_origin"), "device": props.get("device"),
                   "media": props.get("media"), "ctb": props.get("ctb"),
                   "title_block": [tb["at"] for tb in props.get("title_block", [])]}
            for key in GUARDED:
                if key not in was:
                    continue
                if was[key] != now.get(key):
                    problems.append(f"{key} changed since baseline: "
                                    f"{was[key]!r} -> {now.get(key)!r}")

        r.add("layout", layout=lay.Name,
              device=props.get("device"), media=props.get("media"),
              ctb=props.get("ctb"), plot_origin=props.get("plot_origin"),
              viewports=len(props.get("viewports", [])),
              title_block=[tb["at"] for tb in props.get("title_block", [])],
              problems=problems, ok=not problems)
        for p in problems:
            r.flag(f"{lay.Name}: {p}")

    if baseline:
        for missing in sorted(set(baseline) - {l.Name for l in layouts}):
            r.flag(f"layout {missing!r} is in the baseline but gone from the drawing")
    return r


def baseline_from(result_or_state: Any) -> dict:
    """The `{layout: props}` shape `check(baseline=...)` wants, from a state capture."""
    if isinstance(result_or_state, dict) and "layouts" in result_or_state:
        return result_or_state["layouts"]
    if isinstance(result_or_state, Result):
        return {
            row["layout"]: {"plot_origin": row.get("plot_origin"),
                            "device": row.get("device"), "media": row.get("media"),
                            "ctb": row.get("ctb"), "title_block": row.get("title_block")}
            for row in result_or_state.of("layout")
        }
    raise TypeError(f"cannot read a baseline from {type(result_or_state).__name__}")
