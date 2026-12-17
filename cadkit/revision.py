"""Compare regions -> revision clouds: how much of the sheet changed, clouds or one whole-sheet
cloud, the cloud boxes, and the `pjcrev:run` call that draws them.

The calibration and the rule are in `docs/headless/REVISIONS.md`; the drawing half is
`lisp/pjc-rev.lsp`. In short:

* **spread** is the share of 1" cells in the drawing area that hold at least 8 changed pixels
  at 100 dpi, counting only pixels inside the regions `cad_compare` keeps (specks dropped).
  Region boxes overstate area (a moved leader chains into a long box), so the rule measures
  cells, not boxes.
* spread < 10%: clouds. Region boxes in the drawing area are merged while any two lie within
  1.0" of each other, then padded by 1/8".
* spread > 20%: one whole-sheet cloud (pjc-rev.lsp measures the border itself).
* 10-20%: flagged. Clouds if there are 8 or fewer and they cover under 40% of the drawing
  area, otherwise a whole-sheet cloud.

On Awad A3.1 REV1 this gives 6.2% and 6 clouds, as calibrated (and v1-v8 match their rows).

**What the PDFs must be** (REVISIONS.md, "Lessons"): the before is a fresh render of the
last-issued DWG on the same PC, and the after is rendered with `REV CLOUD*` frozen, or an old
whole-sheet cloud turns into one region the size of the sheet. Neither can be proved from the
PDFs; the second is flagged when a single region spans most of the drawing area.

Nothing here touches a drawing: it reads two PDFs and returns numbers, boxes and LISP lines.
"""
from __future__ import annotations

import datetime as _dt
import math
import re
from typing import Sequence

from . import compare
from .headless import set_string
from .render import SIZE_TOL, page_size_in
from .results import Refused

#: Spread is measured at this resolution, with this many changed pixels making a cell "hit".
SPREAD_DPI = 100
SPREAD_CELL_IN = 1.0
SPREAD_MIN_PX = 8
#: Below CLOUDS_BELOW: clouds. Above WHOLE_ABOVE: one whole-sheet cloud. Between: flagged.
CLOUDS_BELOW = 0.10
WHOLE_ABOVE = 0.20
#: In the flagged band, clouds only if there are at most this many, covering under this share.
MID_MAX_CLOUDS = 8
MID_MAX_COVER = 0.40
#: Region boxes within this gap (sheet inches) become one cloud; each cloud is then padded.
GROUP_GAP_IN = 1.0
PAD_IN = 0.125
#: A single region over this share of the drawing area is probably an old revision cloud.
SPANS_SHEET = 0.80

#: The PJC 36x24 sheet: everything left of the title-block column (x < 32.6).
PJC_SHEET = (36.0, 24.0)
PJC_DRAWING_AREA = (0.0, 0.0, 32.6, 24.0)

_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")


# ------------------------------------------------------------------ geometry
def _gap(a, b) -> float:
    dx = max(0.0, b[0] - a[2], a[0] - b[2])
    dy = max(0.0, b[1] - a[3], a[1] - b[3])
    return math.hypot(dx, dy)


def _union(a, b) -> list[float]:
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def _area(b) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _clip(b, area):
    c = [max(b[0], area[0]), max(b[1], area[1]), min(b[2], area[2]), min(b[3], area[3])]
    return c if c[2] > c[0] and c[3] > c[1] else None


def group(boxes: Sequence[Sequence[float]], gap: float = GROUP_GAP_IN) -> list[list[float]]:
    """Merge boxes while any two lie within `gap` of each other (edge to edge).

    Merging the growing bounding boxes, not just the original regions, means two clouds never
    end up overlapping: a merged box that now reaches a third one swallows it too.
    Returned in reading order (top to bottom, then left to right).
    """
    bs = [[float(v) for v in b] for b in boxes]
    merged = True
    while merged:
        merged = False
        for i in range(len(bs)):
            for j in range(i + 1, len(bs)):
                if _gap(bs[i], bs[j]) <= gap:
                    bs[i] = _union(bs[i], bs[j])
                    del bs[j]
                    merged = True
                    break
            if merged:
                break
    return sorted(bs, key=lambda b: (-round(b[3], 1), b[0]))


def pad(boxes, by: float = PAD_IN, area=None) -> list[list[float]]:
    """Each box grown by `by` on every side, and clipped to `area` when given."""
    out = []
    for b in boxes:
        g = [b[0] - by, b[1] - by, b[2] + by, b[3] + by]
        g = _clip(g, area) if area else g
        if g:
            out.append([round(v, 3) for v in g])
    return out


# ------------------------------------------------------------------ measure
def _area_for(size, drawing_area):
    if drawing_area is not None:
        x0, y0, x1, y1 = (float(v) for v in drawing_area)
        if not (0 <= x0 < x1 <= size[0] + SIZE_TOL and 0 <= y0 < y1 <= size[1] + SIZE_TOL):
            raise Refused(f"drawing_area {list(drawing_area)} is not inside the "
                          f"{size[0]:.2f}x{size[1]:.2f} sheet", drawing_area=list(drawing_area))
        return (x0, y0, x1, y1)
    if abs(size[0] - PJC_SHEET[0]) <= SIZE_TOL and abs(size[1] - PJC_SHEET[1]) <= SIZE_TOL:
        return PJC_DRAWING_AREA
    raise Refused(f"the sheet is {size[0]:.2f}x{size[1]:.2f}, not the PJC 36x24, so the drawing "
                  "area (the part left of the title block) is not known. Pass drawing_area="
                  "[x0, y0, x1, y1] in sheet inches.", page_size_in=[round(v, 3) for v in size])


def spread(before: str, after: str, drawing_area, *, dpi: int = SPREAD_DPI) -> dict:
    """Spread and churn, measured as calibrated (see the module docstring)."""
    import numpy as np

    a, _b, diff, rem, _add = compare.rasters(before, after, dpi)
    rs, _noise = compare.regions(diff, rem, dpi)
    keep = np.zeros_like(diff)
    for r in rs:
        keep[r["y0"]:r["y1"], r["x0"]:r["x1"]] = True
    m = diff & keep
    H = m.shape[0]
    c = int(round(SPREAD_CELL_IN * dpi))
    x0, y0, x1, y1 = drawing_area
    nx, ny = int((x1 - x0) / SPREAD_CELL_IN), int((y1 - y0) / SPREAD_CELL_IN)
    hit = 0
    for j in range(ny):
        top = H - int(round((y0 + (j + 1) * SPREAD_CELL_IN) * dpi))
        for i in range(nx):
            left = int(round((x0 + i * SPREAD_CELL_IN) * dpi))
            if m[max(0, top):top + c, left:left + c].sum() >= SPREAD_MIN_PX:
                hit += 1
    total = nx * ny
    return {"spread": round(hit / total, 4) if total else 0.0, "cells_hit": hit,
            "cells_total": total, "churn": round(float(diff.sum()) / max(1, int((a < 128).sum())), 4),
            "dpi": dpi, "cell_in": SPREAD_CELL_IN, "min_px": SPREAD_MIN_PX}


def choose(spread_: float, clouds: Sequence[Sequence[float]], drawing_area) -> tuple[str, list[str]]:
    """The mode the rule picks, and the flags that explain a judgment call."""
    flags: list[str] = []
    if spread_ < CLOUDS_BELOW:
        return "clouds", flags
    if spread_ > WHOLE_ABOVE:
        return "whole", flags
    cover = sum(_area(b) for b in clouds) / _area(drawing_area)
    ok = len(clouds) <= MID_MAX_CLOUDS and cover < MID_MAX_COVER
    flags.append(f"JUDGMENT CALL: spread {spread_:.1%} is in the 10-20% band; {len(clouds)} "
                 f"cloud(s) covering {cover:.0%} of the drawing area, so "
                 f"{'clouds' if ok else 'one whole-sheet cloud'} (clouds need <= {MID_MAX_CLOUDS} "
                 f"and < {MID_MAX_COVER:.0%}). Check the overlay; pass mode= to override.")
    return ("clouds" if ok else "whole"), flags


# ------------------------------------------------------------------ inputs
def check_date(date: str) -> str:
    m = _DATE.match(str(date).strip())
    if not m:
        raise Refused(f"date {date!r} must be M/D/YYYY", date=date)
    mo, d, y = (int(v) for v in m.groups())
    try:
        _dt.date(y, mo, d)
    except ValueError:
        raise Refused(f"date {date!r} is not a real date", date=date) from None
    return f"{mo}/{d}/{y}"


def today() -> str:
    t = _dt.date.today()
    return f"{t.month}/{t.day}/{t.year}"


def _check_text(name: str, s) -> str:
    if not isinstance(s, str) or not s.strip():
        raise Refused(f"{name} is empty")
    try:
        s.encode("cp1252")
    except UnicodeEncodeError:
        raise Refused(f"{name} {s!r} has characters the console cannot take (non-ANSI); "
                      "spell them in plain text") from None
    if any(ch in s for ch in "\r\n"):
        raise Refused(f"{name} must be one line")
    return s.strip()


# ------------------------------------------------------------------ LISP
def lisp_call(n: int, desc: str, date: str, layout: str, mode: str,
              boxes: Sequence[Sequence[float]] = ()) -> list[str]:
    """Script lines that call `pjcrev:run`, each well under the console's line limit.

    The description and layout go through `set_string` (escaped, chunked); boxes one per line.
    The result is left in `ckr:ok` (T drew, nil refused); pjc-rev.lsp logs the details.
    """
    if not isinstance(n, int) or isinstance(n, bool) or n < 1:
        raise Refused(f"revision number {n!r} must be a whole number from 1")
    if mode not in ("clouds", "whole"):
        raise Refused(f"mode {mode!r} must be 'clouds' or 'whole'")
    desc = _check_text("description", desc)
    layout = _check_text("layout", layout)
    if layout.upper() == "MODEL":
        raise Refused("revision clouds go on a paper-space layout, not Model")
    date = check_date(date)
    if mode == "clouds" and not boxes:
        raise Refused("mode 'clouds' with no boxes: nothing to cloud")
    out = set_string("ckr:desc", desc) + set_string("ckr:lay", layout)
    out.append("(setq ckr:bx nil)")
    for b in boxes if mode == "clouds" else ():
        out.append("(setq ckr:bx (cons '(" + " ".join(f"{float(v):.3f}" for v in b) + ") ckr:bx))")
    out.append(f'(setq ckr:ok (pjcrev:run {n} ckr:desc "{date}" ckr:lay "{mode}" (reverse ckr:bx)))')
    return out


def parse_log(text: str) -> dict:
    """pjc-rev.lsp's `PJCREV|<kind>|...` records, gathered: drew or refused, and what."""
    recs = [ln.strip().split("|")[1:] for ln in (text or "").splitlines()
            if ln.strip().startswith("PJCREV|")]
    out: dict = {"records": ["|".join(r) for r in recs], "clouds": 0, "deltas": 0, "row": None,
                 "done": False, "refused": None, "warnings": [], "errors": []}
    for r in recs:
        kind = r[0] if r else ""
        if kind == "REFUSED":
            out["refused"] = "|".join(r[1:])
        elif kind == "WARN":
            out["warnings"].append("|".join(r[1:]))
        elif kind == "ERROR":
            out["errors"].append("|".join(r[1:]))
        elif kind == "CLOUD" and len(r) > 1 and (r[1].isdigit() or r[1] == "whole"):
            out["clouds"] += 1
        elif kind == "DELTA":
            out["deltas"] += 1
        elif kind == "DONE":
            out["done"] = True
            m = re.search(r"row=(\d+)", "|".join(r))
            out["row"] = int(m.group(1)) if m else None
    return out


# ------------------------------------------------------------------ the whole step
def plan(before: str, after: str, *, n: int, desc: str, layout: str, date: str | None = None,
         drawing_area=None, mode: str | None = None, gap: float = GROUP_GAP_IN,
         pad_by: float = PAD_IN) -> dict:
    """Measure a before/after pair of one layout's PDFs and plan its revision.

    Returns the spread, the mode (the rule's, or `mode=` if given, which is flagged when it
    differs), the cloud boxes in sheet inches from the bottom-left, flags, and `lisp`: the
    lines that draw it, for `cad_plan(backend="headless", lisp=["pjc-rev.lsp"], code=...)`.
    Regions wholly outside the drawing area (the title block's own changes) are not clouded,
    and are listed.
    """
    import os

    for p in (before, after):
        if not os.path.isfile(p):
            raise Refused(f"no such PDF: {p}", pdf=p)
    if mode is not None and mode not in ("clouds", "whole"):
        raise Refused(f"mode {mode!r} must be 'clouds' or 'whole'")
    sa, sb = page_size_in(before), page_size_in(after)
    if abs(sa[0] - sb[0]) > SIZE_TOL or abs(sa[1] - sb[1]) > SIZE_TOL:
        raise Refused("the two PDFs are on different paper; render the same layout both times",
                      before_in=[round(v, 3) for v in sa], after_in=[round(v, 3) for v in sb])
    area = _area_for(sa, drawing_area)
    date = check_date(date) if date else today()

    dpi = compare.DPI
    a, b, diff, rem, _add = compare.rasters(before, after, dpi)
    rs, _noise = compare.regions(diff, rem, dpi)
    H = a.shape[0]
    wins = [compare.sheet_region(r, i, dpi, H)["paper_window"] for i, r in enumerate(rs, 1)]
    inside, outside = [], []
    for w in wins:
        c = _clip(w, area)
        (inside if c else outside).append(c or w)

    sp = spread(before, after, area)
    clouds = pad(group(inside, gap), pad_by, area)
    flags: list[str] = []
    if not inside and mode != "whole":
        raise Refused("no changes in the drawing area: nothing to cloud. (If the revision is "
                      "real, check that the after PDF is the edited sheet; pass mode='whole' "
                      "to draw a whole-sheet cloud anyway.)", regions=len(wins),
                      outside_drawing_area=outside, spread=sp["spread"])
    picked, why = choose(sp["spread"], clouds, area)
    flags += why
    if mode and mode != picked:
        flags.append(f"OVERRIDE: the rule picks {picked!r} at spread {sp['spread']:.1%}; "
                     f"drawing {mode!r} as asked.")
    final = mode or picked
    big = [w for w in inside if _area(_clip(w, area)) > SPANS_SHEET * _area(area)]
    if big:
        flags.append("ONE REGION SPANS THE SHEET: probably an old whole-sheet revision cloud in "
                     "the after render. Freeze REV CLOUD* in the after copy before rendering "
                     "(REVISIONS.md, lesson 2), then measure again.")
    if outside:
        flags.append(f"{len(outside)} region(s) outside the drawing area (title block) are not "
                     "clouded; the title-block row is pjc-rev.lsp's job.")
    return {"before": before, "after": after, "n": n, "layout": layout, "date": date,
            "drawing_area": list(area), **sp, "mode": final, "rule_mode": picked,
            "regions": len(wins), "regions_in_area": len(inside),
            "outside_drawing_area": outside,
            "clouds": clouds if final == "clouds" else [],
            "lisp": lisp_call(n, desc, date, layout, final, clouds if final == "clouds" else ()),
            "flags": flags,
            "rule": {"clouds_below": CLOUDS_BELOW, "whole_above": WHOLE_ABOVE, "gap_in": gap,
                     "pad_in": pad_by, "mid_max_clouds": MID_MAX_CLOUDS,
                     "mid_max_cover": MID_MAX_COVER}}
