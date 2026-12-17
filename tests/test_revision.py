"""cadkit.revision: compare regions -> spread, mode, cloud boxes and the pjcrev:run call.

The PDFs are drawn here with pymupdf (tests.test_compare.sheet), so every change is known.
The real calibration (Awad A3.1 REV1: 6.2%, 6 clouds) was checked against the job's PDFs and
through the console on a scratch copy; see docs/headless/REVISIONS.md.
"""
from __future__ import annotations

import pytest

from cadkit import headless, revision as R
from cadkit.results import Refused
from tests.test_compare import sheet

AREA = R.PJC_DRAWING_AREA


# ---- grouping --------------------------------------------------------------------------------

def test_group_merges_within_gap_only():
    out = R.group([[1, 1, 2, 2], [2.9, 1, 3.5, 2], [10, 10, 11, 11]])
    assert sorted(out) == [[1, 1, 3.5, 2], [10, 10, 11, 11]]


def test_group_gap_is_edge_to_edge_diagonal():
    # 0.8" right and 0.8" up: 1.13" apart diagonally, so not merged.
    assert len(R.group([[0, 0, 1, 1], [1.8, 1.8, 2, 2]])) == 2


def test_group_merged_box_swallows_what_it_now_reaches():
    # a and b merge; their union then lies within 1" of c, which neither did alone.
    # c sits over the 0.9" gap between a and b: 1.03" from each, 0.95" from their union.
    a, b, c = [0, 0, 1, 1], [1.9, 0, 2.9, 1], [1.4, 1.95, 1.5, 2.2]
    assert R._gap(a, c) > 1 and R._gap(b, c) > 1
    assert R.group([a, b, c]) == [[0, 0, 2.9, 2.2]]


def test_group_never_leaves_overlapping_boxes():
    boxes = [[i * 1.7, (i % 3) * 1.7, i * 1.7 + 0.5, (i % 3) * 1.7 + 0.5] for i in range(12)]
    out = R.group(boxes)
    for i in range(len(out)):
        for j in range(i + 1, len(out)):
            assert R._gap(out[i], out[j]) > R.GROUP_GAP_IN


def test_pad_grows_and_clips_to_area():
    assert R.pad([[5, 5, 6, 6]]) == [[4.875, 4.875, 6.125, 6.125]]
    assert R.pad([[32.5, 1, 33, 2]], area=AREA) == [[32.375, 0.875, 32.6, 2.125]]
    assert R.pad([[34, 1, 35, 2]], by=0.1, area=AREA) == []


# ---- the rule --------------------------------------------------------------------------------

def test_choose_by_spread():
    assert R.choose(0.06, [[0, 0, 1, 1]] * 6, AREA) == ("clouds", [])
    assert R.choose(0.25, [[0, 0, 1, 1]], AREA) == ("whole", [])


def test_choose_mid_band_is_flagged_both_ways():
    mode, flags = R.choose(0.15, [[0, 0, 2, 2]] * 5, AREA)
    assert mode == "clouds" and "JUDGMENT CALL" in flags[0]
    mode, flags = R.choose(0.15, [[0, 0, 1, 1]] * 9, AREA)
    assert mode == "whole" and "JUDGMENT CALL" in flags[0]
    mode, _ = R.choose(0.15, [[0, 0, 20, 20]], AREA)     # one cloud over 40% of the area
    assert mode == "whole"


# ---- inputs and LISP -------------------------------------------------------------------------

@pytest.mark.parametrize("d,want", [("12/5/2026", "12/5/2026"), ("01/05/2026", "1/5/2026")])
def test_check_date_normalizes(d, want):
    assert R.check_date(d) == want


@pytest.mark.parametrize("d", ["2026-12-05", "2/30/2026", "12/5/26", ""])
def test_check_date_refuses(d):
    with pytest.raises(Refused):
        R.check_date(d)


def test_lisp_call_shape_and_limits():
    lines = R.lisp_call(3, 'Per "TP" comments', "12/5/2026", "A3.1 Ex Floor Plan", "clouds",
                        [[1, 2, 3, 4], [5.5, 6.25, 7, 8]])
    assert all(len(ln) <= headless.MAX_LINE for ln in lines)
    text = "\n".join(lines)
    assert r'Per \"TP\" comments' in text
    assert "(cons '(1.000 2.000 3.000 4.000) ckr:bx)" in text
    assert lines[-1] == ('(setq ckr:ok (pjcrev:run 3 ckr:desc "12/5/2026" ckr:lay "clouds" '
                         '(reverse ckr:bx)))')
    headless.build_script(lines)        # the console's own line check accepts it


def test_lisp_call_whole_sends_no_boxes_and_long_names_chunk():
    lay = "A Very Long Layout Name " * 8
    lines = R.lisp_call(1, "x" * 300, "1/2/2027", lay, "whole", [[1, 2, 3, 4]])
    assert not any("cons '(" in ln for ln in lines)
    assert all(len(ln) <= headless.MAX_LINE for ln in lines)


@pytest.mark.parametrize("kw", [
    dict(n=0), dict(n=True), dict(n="3"), dict(mode="cloud"), dict(desc="  "),
    dict(desc="Café ✓"), dict(desc="two\nlines"), dict(layout="Model"), dict(date="5 Dec"),
    dict(boxes=[]),
])
def test_lisp_call_refuses(kw):
    args = dict(n=1, desc="X", date="1/1/2027", layout="A1", mode="clouds", boxes=[[0, 0, 1, 1]])
    args.update(kw)
    with pytest.raises(Refused):
        R.lisp_call(**args)


def test_parse_log():
    done = R.parse_log("\n".join([
        "noise", "PJCREV|START|n=3|layout=A|mode=CLOUDS|boxes=2", "PJCREV|CLOUD|1|1,1 2,2",
        "PJCREV|DELTA|1|0.4,2.1", "PJCREV|CLOUD|clipped to the drawing area|1,1 40,2",
        "PJCREV|CLOUD|2|3,3 4,4", "PJCREV|WARN|layer REV 1 is off",
        "PJCREV|ROW|3|delta|34,6.75", "PJCREV|DONE|n=3|layout=A|clouds=2|row=3"]))
    assert (done["clouds"], done["deltas"], done["row"], done["done"]) == (2, 1, 3, True)
    assert done["warnings"] == ["layer REV 1 is off"] and done["refused"] is None
    ref = R.parse_log("PJCREV|START|n=1\nPJCREV|REFUSED|revision 1 already has row 1 in the title block")
    assert ref["refused"].startswith("revision 1 already") and not ref["done"]


# ---- plan, on drawn PDFs ---------------------------------------------------------------------

def _pair(tmp_path, before_marks=(), after_marks=(), **kw):
    b, a = str(tmp_path / "before.pdf"), str(tmp_path / "after.pdf")
    sheet(b, before_marks, **kw)
    sheet(a, after_marks, title="after", **kw)
    return b, a


def test_plan_small_edit_gives_clouds(tmp_path):
    b, a = _pair(tmp_path, after_marks=[(3, 3, 4, 4), (4.6, 3, 5.2, 3.6), (20, 15, 21, 16)])
    p = R.plan(b, a, n=2, desc="Doors", layout="A1", date="12/5/2026")
    assert p["mode"] == "clouds" and p["spread"] < R.CLOUDS_BELOW
    assert len(p["clouds"]) == 2
    big = max(p["clouds"], key=R._area)
    assert big[0] < 3 - 0.1 and big[2] > 5.2 + 0.1       # both nearby marks, padded
    assert "cons '(" in "\n".join(p["lisp"]) and not p["flags"]


def test_plan_wide_edit_gives_whole_sheet(tmp_path):
    marks = [(x + 0.1, y + 0.1, x + 0.9, y + 0.9) for x in range(0, 32, 2) for y in range(1, 23, 2)]
    b, a = _pair(tmp_path, after_marks=marks)
    p = R.plan(b, a, n=1, desc="Delta 1", layout="A1", date="1/2/2027")
    assert p["spread"] > R.WHOLE_ABOVE and p["mode"] == "whole" and p["clouds"] == []
    assert '"whole"' in p["lisp"][-1]


def test_plan_title_block_change_alone_is_refused(tmp_path):
    b, a = _pair(tmp_path, after_marks=[(33.5, 6, 35, 7)])
    with pytest.raises(Refused, match="no changes in the drawing area"):
        R.plan(b, a, n=1, desc="X", layout="A1")


def test_plan_lists_title_block_regions_and_clips(tmp_path):
    b, a = _pair(tmp_path, after_marks=[(5, 5, 6, 6), (33.5, 6, 35, 7)])
    p = R.plan(b, a, n=1, desc="X", layout="A1")
    assert p["regions"] == 2 and p["regions_in_area"] == 1 and len(p["outside_drawing_area"]) == 1
    assert any("outside the drawing area" in f for f in p["flags"])


def test_plan_override_is_flagged(tmp_path):
    b, a = _pair(tmp_path, after_marks=[(5, 5, 6, 6)])
    p = R.plan(b, a, n=1, desc="X", layout="A1", mode="whole")
    assert p["mode"] == "whole" and p["rule_mode"] == "clouds"
    assert any(f.startswith("OVERRIDE") for f in p["flags"])


def test_plan_flags_a_region_spanning_the_sheet(tmp_path):
    b, a = _pair(tmp_path, after_marks=[(0.4, 0.4, 32.3, 23.6)])
    p = R.plan(b, a, n=1, desc="X", layout="A1")
    assert any("SPANS THE SHEET" in f for f in p["flags"])


def test_plan_other_paper_needs_drawing_area(tmp_path):
    b, a = _pair(tmp_path, after_marks=[(2, 2, 3, 3)], size=(17, 11))
    with pytest.raises(Refused, match="drawing_area"):
        R.plan(b, a, n=1, desc="X", layout="A1")
    p = R.plan(b, a, n=1, desc="X", layout="A1", drawing_area=[0, 0, 15, 11])
    assert p["mode"] == "clouds" and p["cells_total"] == 15 * 11


def test_plan_same_file_has_nothing_to_cloud(tmp_path):
    b, _ = _pair(tmp_path)
    with pytest.raises(Refused, match="nothing to cloud"):
        R.plan(b, b, n=1, desc="X", layout="A1")


def test_plan_refuses_different_paper(tmp_path):
    b, a = str(tmp_path / "b.pdf"), str(tmp_path / "a.pdf")
    sheet(b)
    sheet(a, size=(24, 18))
    with pytest.raises(Refused, match="different paper"):
        R.plan(b, a, n=1, desc="X", layout="A1")
