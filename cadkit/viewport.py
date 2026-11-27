"""Model coordinates to paper coordinates, through the viewport that shows them.

`cad_render` crops in *sheet inches*, which is the right unit for "is this band clear" and the
wrong one for "show me the stair at grid C/4". This module is the other direction: you name a
window in model space, and it finds the viewport whose view covers it and converts.

Ported from `render_m.py` (27 lines, two of them load-bearing), which carried the correction
that matters:

    DXF 10 = the viewport's centre in PAPER space. The MODEL point at that centre is DXF 17
    (the view target) PLUS DXF 12 (the view centre in display coordinates). Code 12 alone is
    an offset, and on this drawing set it is far from the real view -- which made every
    lookup miss.

and the scale, which is DXF 45 / DXF 41: the view height in model units over the viewport
height in paper units. So `40 * 45/41` is the model width a viewport shows. None of this is
reachable through COM (PLAYBOOK 5b), which is why `cadkit.state.harvest_dxf` exists.

Four things the source got away with and this does not:

* **It matched on the window's CENTRE.** A window half outside a viewport passed the test and
  cropped silently wrong. Here coverage means the whole window, and a partial overlap is a
  refusal that says how far out it is.
* **It took `cands[0]`.** PLAYBOOK 23: picking silently is how the wrong sheet gets measured.
  Two viewports covering the same model window is a real situation -- a key plan and a detail
  of the same area -- and the caller has to say which, or at least be told it chose.
* **It ignored view twist.** DXF 51 rotates the view, and under a twist a model-space
  rectangle is not a paper-space rectangle. The crop would be plausible and wrong.
* **It ignored the view direction.** DXF 16 other than +Z is not a plan view, and a plan
  mapping of it means nothing.

Nothing here touches COM or the filesystem; it is arithmetic over a harvested DXF row, so it
is all testable without AutoCAD. `cadkit.render` does the harvesting.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from .lisp import parse_point
from .log import get_logger
from .results import Refused

log = get_logger(__name__)

#: A view twist or a view direction this far from plan is treated as plan. Both come back as
#: floats from LISP, so exact zero is not something to rely on.
PLAN_TOL = 1e-6

#: `69` on the layout's own overall pseudo-viewport. PLAYBOOK 22: it never plots, and its
#: geometry records the editor's current zoom rather than anything on the sheet.
PSEUDO_VIEWPORT_ID = 1


class NoViewportCovers(Refused):
    """No viewport's view contains the requested model window."""


class AmbiguousViewport(Refused):
    """More than one viewport covers it, and nothing said which to use."""


@dataclass(frozen=True)
class View:
    """One paper-space viewport, as far as a crop is concerned.

    `scale` is model units per paper unit, so it is the number everything else divides by.
    """
    handle: str
    layout: str
    paper_center: tuple[float, float]
    paper_w: float
    paper_h: float
    model_center: tuple[float, float]
    scale: float

    @property
    def model_w(self) -> float:
        return self.paper_w * self.scale

    @property
    def model_h(self) -> float:
        return self.paper_h * self.scale

    @property
    def model_bounds(self) -> tuple[float, float, float, float]:
        """`(x0, y0, x1, y1)` of what this viewport shows, in model units."""
        cx, cy = self.model_center
        return (cx - self.model_w / 2, cy - self.model_h / 2,
                cx + self.model_w / 2, cy + self.model_h / 2)

    def to_paper(self, point: tuple[float, float]) -> tuple[float, float]:
        """A model point as sheet inches from the sheet's bottom-left."""
        px, py = self.paper_center
        mx, my = self.model_center
        return (px + (point[0] - mx) / self.scale,
                py + (point[1] - my) / self.scale)

    def paper_window(self, model_window) -> list[float]:
        """A model window as the `[x0, y0, x1, y1]` sheet-inch window a render crops to."""
        x0, y0, x1, y1 = normalise(model_window)
        ax, ay = self.to_paper((x0, y0))
        bx, by = self.to_paper((x1, y1))
        return [min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)]

    def covers(self, model_window) -> bool:
        """Is the WHOLE window inside this view? The source asked only about its centre."""
        return not self.outside_by(model_window)

    def outside_by(self, model_window) -> float:
        """How far the window sticks out of this view, in model units. 0.0 means covered."""
        x0, y0, x1, y1 = normalise(model_window)
        bx0, by0, bx1, by1 = self.model_bounds
        return max(0.0, bx0 - x0, x1 - bx1, by0 - y0, y1 - by1)

    def describe(self) -> str:
        b = self.model_bounds
        return (f"{self.handle} on {self.layout!r} at 1:{self.scale:g} showing "
                f"({b[0]:.1f}, {b[1]:.1f}) to ({b[2]:.1f}, {b[3]:.1f})")


def normalise(window) -> tuple[float, float, float, float]:
    """`(x0, y0, x1, y1)` with the corners the right way round, refusing a degenerate one."""
    try:
        x0, y0, x1, y1 = (float(v) for v in window)
    except (TypeError, ValueError):
        raise Refused(
            f"a window is four numbers [x0, y0, x1, y1]; got {window!r}") from None
    lo_x, hi_x = min(x0, x1), max(x0, x1)
    lo_y, hi_y = min(y0, y1), max(y0, y1)
    if hi_x - lo_x <= 0 or hi_y - lo_y <= 0:
        raise Refused(
            f"window {list(window)!r} has no area. A zero-width crop rasterizes to nothing, "
            "which reads as a blank sheet rather than as the mistake it is.",
            window=list(window))
    return (lo_x, lo_y, hi_x, hi_y)


def from_dxf(row: dict) -> View | None:
    """One harvested viewport as a `View`, or None if it is not one a crop can use.

    None, rather than a refusal, for the layout's pseudo-viewport and for anything missing the
    codes -- those are expected in every harvest, and a whole-drawing harvest returning a
    refusal because one row is the pseudo-viewport would be useless.

    A viewport that IS usable but whose view is twisted or non-plan raises, because silently
    skipping it is how "no viewport covers that window" comes back for a window that is
    plainly on the sheet.
    """
    if int(row.get("69", 0) or 0) == PSEUDO_VIEWPORT_ID:
        return None
    if "12" not in row or "10" not in row:
        return None

    handle = str(row.get("5", "?"))
    layout = str(row.get("410", "?"))

    twist = float(row.get("51", 0.0) or 0.0)
    if abs(twist) > PLAN_TOL:
        raise Refused(
            f"viewport {handle} on {layout!r} has a view twist of "
            f"{math.degrees(twist):.3f} degrees. Under a twist a model-space rectangle is not "
            "a paper-space rectangle, so a crop of it would be plausible and wrong. Crop in "
            "paper inches with paper_window instead.",
            handle=handle, layout=layout, twist=twist)

    direction = row.get("16")
    if direction is not None:
        dx, dy, dz = (list(parse_point(direction, want=3)) + [0.0, 0.0, 0.0])[:3]
        if abs(dx) > PLAN_TOL or abs(dy) > PLAN_TOL or dz <= 0:
            raise Refused(
                f"viewport {handle} on {layout!r} looks along {(dx, dy, dz)}, which is not a "
                "plan view. Model coordinates do not map to the sheet linearly here.",
                handle=handle, layout=layout, direction=[dx, dy, dz])

    paper_h = float(row["41"])
    view_h = float(row["45"])
    if paper_h <= 0 or view_h <= 0:
        return None
    scale = view_h / paper_h

    paper_center = parse_point(row["10"], want=2)[:2]
    #: The correction render_m.py exists for: 12 is an offset in display coordinates, and the
    #: model point at the viewport's centre is 12 PLUS the view target, 17.
    v12 = parse_point(row["12"], want=2)[:2]
    t17 = parse_point(row.get("17", [0.0, 0.0, 0.0]), want=2)[:2]

    return View(handle=handle, layout=layout,
                paper_center=(float(paper_center[0]), float(paper_center[1])),
                paper_w=float(row["40"]), paper_h=paper_h,
                model_center=(v12[0] + t17[0], v12[1] + t17[1]),
                scale=scale)


def views(rows) -> list[View]:
    """Every usable `View` in a harvest, pseudo-viewports dropped."""
    out: list[View] = []
    for row in rows:
        v = from_dxf(row)
        if v is not None:
            out.append(v)
    return out


def pick(all_views, model_window, layout: str | None = None) -> View:
    """The viewport to crop through. Refuses rather than guessing.

    With `layout`, only that layout's viewports are considered -- which is how you resolve the
    ambiguity the refusal reports.
    """
    window = normalise(model_window)
    pool = [v for v in all_views if layout is None or v.layout == layout]
    if not pool:
        raise NoViewportCovers(
            f"no viewports to crop through{f' on layout {layout!r}' if layout else ''}. "
            "Either the harvest came back empty or every viewport is the layout's own "
            "pseudo-viewport.", layout=layout)

    covering = [v for v in pool if v.covers(window)]
    if len(covering) == 1:
        return covering[0]
    if not covering:
        #: Say which came closest and by how much: "no viewport covers that window" is almost
        #: always a window that is nearly right, and the margin is the thing you need.
        best = min(pool, key=lambda v: v.outside_by(window))
        raise NoViewportCovers(
            f"no viewport's view covers {list(window)}. The closest is "
            f"{best.describe()}, short by {best.outside_by(window):.1f} model units. "
            "Shrink the window, or crop in sheet inches with paper_window.",
            window=list(window), closest=best.describe(),
            candidates=[v.describe() for v in pool])

    #: Smallest view first: of two viewports showing the same thing, the tighter one is the
    #: detail and the looser one is the key plan, and a crop almost always wants the detail.
    covering.sort(key=lambda v: v.scale)
    raise AmbiguousViewport(
        f"{len(covering)} viewports cover {list(window)}, so cropping through any one of "
        "them would be a guess. Pass the layout you mean. Candidates, tightest first: "
        + "; ".join(v.describe() for v in covering),
        window=list(window),
        candidates=[v.describe() for v in covering],
        layouts=sorted({v.layout for v in covering}))
