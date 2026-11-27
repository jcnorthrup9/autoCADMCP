"""Model coordinates to paper coordinates. `render_m.py` as arithmetic under test.

The ported scar is one line of the source, and it is the one everything rests on:

    The MODEL point at a viewport's paper-space centre is DXF 17 (the view target) PLUS
    DXF 12 (the view centre in display coordinates). Code 12 alone is an offset, and on this
    drawing set it is far from the real view -- which made every lookup miss.

So the fixtures here give 12 and 17 *different* non-zero values, and the expected numbers are
computed from the sum. Drop either term and these fail; that is the whole point of them.

The rest is the four things `render_m.py` got away with and this does not: matching on the
window's centre rather than the whole window, taking `cands[0]`, and ignoring view twist and
view direction. Each has its own test, because each would produce a crop that looks like a
crop and shows the wrong thing.

A quarter-inch-to-the-foot plan is the running example: `45/41 = 192/4 = 48` model inches per
paper inch, which is 1/4" = 1'-0".
"""
from __future__ import annotations

import math

import pytest

from cadkit import viewport as vp
from cadkit.results import Refused


def row(**over) -> dict:
    """A harvested viewport: 4x4 inches of paper at 1:48, centred on model (1000, 500).

    The model centre is 12 + 17 = (900 + 100, 450 + 50). A reader tempted to simplify these
    fixtures should keep the two terms unequal -- equal ones cannot fail the way the source
    did.
    """
    base = {
        "5": "2A7", "410": "S3.1",
        "10": [18.0, 12.0, 0.0],      # paper centre: the middle of a 36x24 sheet
        "12": [900.0, 450.0, 0.0],    # view centre in DCS -- an OFFSET, not the answer
        "17": [100.0, 50.0, 0.0],     # view target -- the other half of the answer
        "40": 4.0,                    # viewport width, paper inches
        "41": 4.0,                    # viewport height, paper inches
        "45": 192.0,                  # view height, model units -> 48 per paper inch
        "69": 2,
    }
    base.update(over)
    return base


# ------------------------------------------------------------------ reading a viewport
def test_the_model_centre_is_code_12_plus_code_17():
    """The ported correction. 12 alone would give (900, 450)."""
    view = vp.from_dxf(row())
    assert view.model_center == (1000.0, 500.0)


def test_the_scale_is_45_over_41():
    view = vp.from_dxf(row())
    assert view.scale == 48.0
    assert view.model_w == 192.0, "4 paper inches at 48 is 192 model units wide"
    assert view.model_h == 192.0


def test_what_the_viewport_shows_in_model_units():
    assert vp.from_dxf(row()).model_bounds == (904.0, 404.0, 1096.0, 596.0)


def test_the_handle_and_the_layout_come_back():
    """Without 410 a whole-drawing harvest cannot say which sheet a viewport is on."""
    view = vp.from_dxf(row())
    assert view.handle == "2A7"
    assert view.layout == "S3.1"


def test_the_layouts_own_pseudo_viewport_is_dropped():
    """PLAYBOOK 22. Its geometry is the editor's current zoom, not anything on the sheet."""
    assert vp.from_dxf(row(**{"69": 1})) is None


def test_a_viewport_with_no_view_centre_is_dropped():
    r = row()
    del r["12"]
    assert vp.from_dxf(r) is None


def test_views_drops_the_unusable_and_keeps_the_rest():
    harvest = [row(**{"69": 1}), row(**{"5": "A"}), row(**{"5": "B", "410": "S3.2"})]
    assert [v.handle for v in vp.views(harvest)] == ["A", "B"]


# ------------------------------------------------------------------ the mapping
def test_the_viewport_centre_maps_to_the_paper_centre():
    view = vp.from_dxf(row())
    assert view.to_paper((1000.0, 500.0)) == (18.0, 12.0)


def test_a_model_point_maps_by_dividing_by_the_scale():
    """48 model units right of centre is one paper inch right of centre."""
    view = vp.from_dxf(row())
    assert view.to_paper((1048.0, 500.0)) == (19.0, 12.0)
    assert view.to_paper((1000.0, 404.0)) == (18.0, 10.0)


def test_a_model_window_becomes_a_sheet_inch_window():
    view = vp.from_dxf(row())
    assert view.paper_window([952.0, 452.0, 1048.0, 548.0]) == [17.0, 11.0, 19.0, 13.0]


def test_the_corners_may_arrive_in_any_order():
    view = vp.from_dxf(row())
    assert (view.paper_window([1048.0, 548.0, 952.0, 452.0])
            == view.paper_window([952.0, 452.0, 1048.0, 548.0]))


def test_a_window_with_no_area_is_refused():
    """A zero-width crop rasterizes to nothing, which reads as a blank sheet."""
    with pytest.raises(Refused, match="no area"):
        vp.normalise([10, 10, 10, 20])


def test_four_numbers_or_nothing():
    with pytest.raises(Refused, match="four numbers"):
        vp.normalise([1, 2, 3])


# ------------------------------------------------------------------ coverage
def test_coverage_is_the_whole_window_not_its_centre():
    """`render_m.py` tested `(mx0 + mx1) / 2` against the bounds, so a window hanging off the
    edge of a viewport passed and cropped silently wrong."""
    view = vp.from_dxf(row())
    centre_inside = [1090.0, 500.0, 1190.0, 520.0]   # midpoint 1140 is outside anyway
    straddling = [1000.0, 500.0, 1150.0, 520.0]      # midpoint 1075 IS inside the view

    assert view.covers([950.0, 450.0, 1050.0, 550.0]) is True
    assert view.covers(straddling) is False, "the old centre test would have accepted this"
    assert view.covers(centre_inside) is False


def test_how_far_out_is_reported_in_model_units():
    view = vp.from_dxf(row())
    assert view.outside_by([904.0, 404.0, 1096.0, 596.0]) == 0.0
    assert view.outside_by([904.0, 404.0, 1100.0, 596.0]) == pytest.approx(4.0)


# ------------------------------------------------------------------ picking
def test_the_covering_viewport_is_chosen():
    far = row(**{"5": "FAR", "410": "S3.2", "12": [0.0, 0.0, 0.0], "17": [0.0, 0.0, 0.0]})
    chosen = vp.pick(vp.views([far, row()]), [950.0, 450.0, 1050.0, 550.0])
    assert chosen.handle == "2A7"


def test_no_coverage_names_the_closest_and_the_margin():
    """"No viewport covers that window" is almost always a window that is nearly right."""
    with pytest.raises(vp.NoViewportCovers) as ex:
        vp.pick(vp.views([row()]), [904.0, 404.0, 1100.0, 596.0])

    assert "short by 4.0 model units" in str(ex.value)
    assert "S3.1" in str(ex.value)


def test_two_covering_viewports_is_a_refusal_not_a_guess():
    """`render_m.py` took `cands[0]`. PLAYBOOK 23: picking silently is how the wrong sheet
    gets measured, and a key plan plus a detail of the same area is an everyday case."""
    detail = row(**{"5": "DET", "410": "S3.2", "45": 96.0})  # tighter: 1:24
    with pytest.raises(vp.AmbiguousViewport) as ex:
        vp.pick(vp.views([row(), detail]), [995.0, 495.0, 1005.0, 505.0])

    assert "2 viewports cover" in str(ex.value)
    assert str(ex.value).index("DET") < str(ex.value).index("2A7"), "tightest listed first"
    assert ex.value.detail["layouts"] == ["S3.1", "S3.2"]


def test_naming_the_layout_breaks_the_tie():
    detail = row(**{"5": "DET", "410": "S3.2", "45": 96.0})
    chosen = vp.pick(vp.views([row(), detail]), [995.0, 495.0, 1005.0, 505.0],
                     layout="S3.2")
    assert chosen.handle == "DET"


def test_an_empty_pool_says_so_rather_than_indexing_nothing():
    with pytest.raises(vp.NoViewportCovers, match="no viewports to crop through"):
        vp.pick([], [0.0, 0.0, 1.0, 1.0])

    with pytest.raises(vp.NoViewportCovers, match="S9.9"):
        vp.pick(vp.views([row()]), [0.0, 0.0, 1.0, 1.0], layout="S9.9")


# ------------------------------------------------------------------ what cannot be mapped
def test_a_twisted_view_is_refused_rather_than_mapped():
    """Under a twist a model-space rectangle is not a paper-space rectangle, so the crop
    would be plausible and wrong. `render_m.py` did not look at DXF 51."""
    with pytest.raises(Refused) as ex:
        vp.from_dxf(row(**{"51": math.radians(15.0)}))

    assert "15.000 degrees" in str(ex.value)
    assert "paper_window" in str(ex.value), "a refusal has to point somewhere"


def test_a_hair_of_twist_is_still_plan():
    """These are floats out of LISP; exact zero is not something to require."""
    assert vp.from_dxf(row(**{"51": 1e-12})) is not None


def test_a_non_plan_view_is_refused():
    with pytest.raises(Refused, match="not a plan view"):
        vp.from_dxf(row(**{"16": [0.0, -1.0, 0.0]}))


def test_a_plan_view_direction_is_accepted():
    assert vp.from_dxf(row(**{"16": [0.0, 0.0, 1.0]})) is not None


def test_a_refusal_names_the_viewport_it_is_about():
    """A whole-drawing harvest has many viewports; "a viewport is twisted" is not actionable."""
    with pytest.raises(Refused) as ex:
        vp.from_dxf(row(**{"5": "BAD", "410": "S4.0", "51": 0.5}))

    assert ex.value.detail["handle"] == "BAD"
    assert ex.value.detail["layout"] == "S4.0"
