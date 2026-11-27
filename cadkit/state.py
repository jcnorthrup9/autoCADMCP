"""Capture what a sheet looks like, so a later check can prove nothing moved.

From `state.py` and `verify_same.py`. The pair answers one question: *did my edit disturb
anything it was not supposed to?* That question cannot be answered from the edit -- PLAYBOOK 14
records a same-length retext that made every geometric guard a no-op -- so the only reliable
form is: capture, edit, capture, diff.

Two things worth keeping from the source:

* **The first `AcDbViewport` is skipped**, here as everywhere. Its width, height and scale
  merely record the editor's current zoom, so it changes whenever the tab is activated --
  including by a render. Capturing it would make every diff report a change.
* **Raw DXF matters.** COM exposes about half of a paper-space viewport (PLAYBOOK 5b): the
  model-space centre a crop needs is DXF 12 plus DXF 17, and the scale is 45/41. So the
  capture includes an AutoLISP `entget` pass, now through `cadkit.lisp` with its sentinel, so
  a truncated harvest is a refusal rather than a plausible viewport.
"""
from __future__ import annotations

import json
import os
from typing import Any

from .com import real_viewports, retry, robust
from .config import Config
from .lisp import entget_program, parse_dxf, send_for_file
from .log import get_logger

log = get_logger(__name__)
_DEFAULT = Config()

#: Layout DXF codes the source harvests: margins, paper size, plot origin, window, flags.
LAYOUT_CODES = (10, 11, 12, 13, 14, 15, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49,
                70, 72, 73, 74, 140, 141, 147, 148, 149)
#: Viewport codes. 12 + 17 is the model-space centre; 45/41 is the scale; 69 == 1 marks the
#: layout's own pseudo-viewport. See `cadkit.viewport`, which is what reads them.
#:
#: **5 is deliberately first.** `parse_dxf` splits entities on a repeat of the first code it
#: sees, so keying that on the handle -- unique per entity, present on every one -- is safer
#: than keying it on a geometry code. 410 is the owning layout's name, without which a
#: harvest of every viewport in the drawing cannot say which sheet any of them is on. 16 and
#: 51 are the view direction and twist: a crop in model coordinates is only meaningful on an
#: untwisted plan view, and `cadkit.viewport` refuses the rest rather than mapping them.
VIEWPORT_CODES = (5, 410, 10, 12, 16, 17, 40, 41, 45, 51, 69, 90)

GUARDED = ("plot_origin", "device", "media", "ctb", "title_block")


def capture(doc: Any, cfg: Config | None = None, with_dxf: bool = False,
            scratch: str | None = None) -> dict:
    """A sheet's plot setup, title blocks and viewports, per layout."""
    cfg = cfg or _DEFAULT
    out: dict = {"dwg": retry(lambda: doc.FullName), "layouts": {}}
    try:
        out["saved_flag"] = bool(doc.Saved)
    except Exception:  # pragma: no cover
        out["saved_flag"] = None

    for lay in robust(lambda: [l for l in doc.Layouts if not l.ModelType]):
        if cfg.skip_layout.search(lay.Name):
            continue
        entry: dict = {}
        try:
            entry["device"] = lay.ConfigName
            entry["media"] = lay.CanonicalMediaName
            entry["ctb"] = lay.StyleSheet
            entry["plot_origin"] = [round(v, 6) for v in lay.PlotOrigin]
            entry["plot_type"] = int(lay.PlotType)
        except Exception as ex:
            entry["error"] = str(ex)[:120]
            out["layouts"][lay.Name] = entry
            continue

        try:
            win = lay.GetWindowToPlot()
            entry["window"] = [round(v, 6) for pair in win for v in pair]
        except Exception:
            entry["window"] = None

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
            tbs.append([round(ip[0], 4), round(ip[1], 4)])
        entry["title_block"] = tbs

        walk = real_viewports(lay)
        entry["viewports_skipped"] = walk.skipped
        entry["viewports"] = []
        for v in walk:
            try:
                c, t = v.Center, v.Target
                entry["viewports"].append({
                    "handle": v.Handle,
                    "center": [round(c[0], 4), round(c[1], 4)],
                    "w": round(v.Width, 4), "h": round(v.Height, 4),
                    "scale": round(v.CustomScale, 6),
                    "locked": bool(v.DisplayLocked),
                    "target": [round(t[0], 3), round(t[1], 3)],
                })
            except Exception:  # pragma: no cover
                continue
        out["layouts"][lay.Name] = entry

    if with_dxf:
        out["dxf"] = harvest_dxf(doc, scratch=scratch)
    return out


def harvest_dxf(doc: Any, scratch: str | None = None, timeout: float = 30.0) -> dict:
    """Raw DXF group codes for layouts and viewports, via AutoLISP.

    COM gives you half of a viewport; this is the other half. A truncated harvest raises --
    the whole reason `cadkit.lisp` writes a sentinel.
    """
    import tempfile

    out_dir = scratch or tempfile.gettempdir()
    os.makedirs(out_dir, exist_ok=True)
    result: dict = {}
    for tag, selector, codes in (
        ("LAYOUT", '(quote ((0 . "LAYOUT")))', LAYOUT_CODES),
        ("VP", '(quote ((0 . "VIEWPORT")))', VIEWPORT_CODES),
    ):
        path = os.path.join(out_dir, f"cadkit_dxf_{tag.lower()}.txt")
        text = send_for_file(doc, entget_program(path, selector, codes, tag=tag),
                             path, timeout=timeout)
        result[tag] = parse_dxf(text, tag=tag)
    return result


# ------------------------------------------------------------------ persistence
def write(data: dict, scratch: str, tag: str) -> str:
    os.makedirs(scratch, exist_ok=True)
    path = os.path.join(scratch, f"state_{tag}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, default=str)
    return path


def load(scratch: str, tag: str) -> dict:
    with open(os.path.join(scratch, f"state_{tag}.json"), "r", encoding="utf-8") as fh:
        return json.load(fh)


# ------------------------------------------------------------------ comparison
def compare(before: dict, after: dict) -> list:
    """What moved between two captures. From `verify_same.py`.

    An empty list is the answer you want: "nothing moved". Viewport locks are reported
    separately, because an unlocked viewport is a finding even if it has not moved *yet*.
    """
    problems: list[str] = []
    b_lay, a_lay = before.get("layouts", {}), after.get("layouts", {})

    for name in sorted(set(b_lay) - set(a_lay)):
        problems.append(f"layout {name!r} is gone")
    for name in sorted(set(a_lay) - set(b_lay)):
        problems.append(f"layout {name!r} is new")

    for name in sorted(set(b_lay) & set(a_lay)):
        was, now = b_lay[name], a_lay[name]
        for key in GUARDED:
            if was.get(key) != now.get(key):
                problems.append(f"{name}: {key} {was.get(key)!r} -> {now.get(key)!r}")
        if was.get("window") != now.get("window"):
            problems.append(f"{name}: plot window {was.get('window')!r} -> "
                            f"{now.get('window')!r}")
        problems.extend(_compare_viewports(name, was, now))
    return problems


def _compare_viewports(layout: str, was: dict, now: dict) -> list:
    wb = {v["handle"]: v for v in was.get("viewports", [])}
    nb = {v["handle"]: v for v in now.get("viewports", [])}
    out: list[str] = []
    for h in sorted(set(wb) - set(nb)):
        out.append(f"{layout}: viewport {h} is gone")
    for h in sorted(set(nb) - set(wb)):
        out.append(f"{layout}: viewport {h} is new")
    for h in sorted(set(wb) & set(nb)):
        for key in ("center", "w", "h", "scale", "target"):
            if wb[h][key] != nb[h][key]:
                out.append(f"{layout}: vp {h} {key} {wb[h][key]!r} -> {nb[h][key]!r}")
    for h, v in sorted(nb.items()):
        if not v.get("locked"):
            out.append(f"{layout}: vp {h} is UNLOCKED")
    #: A skipped entity makes the comparison provisional, so say so rather than reporting
    #: a clean diff built on a short walk.
    if now.get("viewports_skipped"):
        out.append(f"{layout}: {now['viewports_skipped']} entities were skipped while "
                   "walking, so this comparison may be incomplete")
    return out


def snapshot(doc: Any, scratch: str, tag: str, cfg: Config | None = None) -> dict:
    """Capture and write in one call. The `e11lib.snapshot` shape."""
    data = capture(doc, cfg=cfg)
    write(data, scratch, tag)
    return data


def diff_snap(before: dict, after: dict) -> list:
    """`e11lib.diff_snap`'s name, kept for the compat shim."""
    return compare(before, after)
