"""`cadkit.sheet.check`'s plot-style comparison, and the default it compares against.

On 2026-11-27 the shipped `Config.ctb` default moved from `acad.ctb` to **`PJCPlot.ctb`**, the
house plot style. The reason this file exists is that the move makes the check fire on *more*
sheets rather than fewer -- an ObjectDBX survey of the 44 Ajit deliverables that day found 23
plotted layouts on `PJCPlot.ctb` against 28 on `acad.ctb` -- so the comparison is now the kind
of invariant that someone will be tempted to soften the next time it is noisy. It had no
offline coverage at all before this, which is how a default gets quietly walked back.

See docs/CONFIG.md, "Why the `ctb` default flags more than it clears".
"""
from __future__ import annotations

import re
from dataclasses import replace

from cadkit import sheet
from cadkit.config import Config

from .fakes import Document, Layout


def problems(*layouts, cfg=None):
    """Every flagged problem from one fake drawing, as `{layout: [problem, ...]}`."""
    doc = Document("C:/jobs/fake.dwg", list(layouts))
    out: dict = {}
    for row in sheet.check(doc, cfg=cfg).of("layout"):
        out[row["layout"]] = row["problems"]
    return out


def ctb_problems(*layouts, cfg=None):
    return [p for ps in problems(*layouts, cfg=cfg).values() for p in ps
            if "plot style table" in p]


# ------------------------------------------------------------------ the default
def test_a_sheet_on_the_house_plot_style_is_clean():
    """The fake Layout defaults to the Config default, so this is also the assertion that
    the two have not drifted apart."""
    assert problems(Layout("A4.1 Prop Floor Plan")) == {"A4.1 Prop Floor Plan": []}


def test_a_sheet_on_acad_ctb_is_a_problem_now():
    """The inversion, stated. Under the old default this sheet was the clean one.

    It is not hypothetical: `18-Ajit S4.1 - Lateral Plan` is on `acad.ctb` in both lots while
    `S1.1`, `S2.1` and Lot 1's `S3.1` are on `PJCPlot.ctb`.
    """
    out = ctb_problems(Layout("S4.1 Prop Lateral", ctb="acad.ctb"))

    assert len(out) == 1
    #: Both values, because "wrong plot style" without them sends the reader to AutoCAD.
    assert "'acad.ctb'" in out[0] and "'PJCPlot.ctb'" in out[0]


def test_the_same_sheet_in_two_lots_can_disagree():
    """S3.1 really is `PJCPlot.ctb` on Lot 1 and `acad.ctb` on Lot 2. Surfacing that is the
    argument for the house standard being the default, rather than whatever is commonest."""
    out = problems(Layout("S3.1 Prop Roof - Lot 1"),
                   Layout("S3.1 Prop Roof - Lot 2", ctb="acad.ctb"))

    assert out["S3.1 Prop Roof - Lot 1"] == []
    assert len(out["S3.1 Prop Roof - Lot 2"]) == 1


# ------------------------------------------------------------------ the comparison itself
def test_the_comparison_ignores_case():
    """`StyleSheet` comes back however it was typed into the page setup."""
    assert ctb_problems(Layout("A5.1 Ext Elev", ctb="pjcplot.CTB")) == []


def test_an_empty_style_sheet_is_a_problem_not_a_pass():
    """A silent empty string is this project's whole failure genre: `Model` reports `''` and
    so does a layout whose page setup was never configured."""
    assert len(ctb_problems(Layout("Layout - never set up", ctb=""))) == 1


def test_an_empty_expectation_disables_the_check_entirely():
    """`ctb = ""` is the spelling a job uses, matching `media_hint`.

    Not `null`: TOML has none, and `Config.with_overrides` drops `None` on purpose so that an
    unsupplied argument cannot clear a configured value. docs/CONFIG.md claimed `null` until
    this test went looking for it.
    """
    for cfg in (Config().with_overrides(ctb=""), replace(Config(), ctb=None)):
        assert ctb_problems(Layout("S4.1", ctb="acad.ctb"), cfg=cfg) == []


def test_a_job_overrides_the_default_rather_than_lowering_it():
    """What a job that genuinely plots through something else is supposed to do."""
    cfg = Config().with_overrides(ctb="monochrome.ctb")

    assert ctb_problems(Layout("D1.1", ctb="monochrome.ctb"), cfg=cfg) == []
    assert len(ctb_problems(Layout("D1.1", ctb="PJCPlot.ctb"), cfg=cfg)) == 1


# ------------------------------------------------------------------ the fence
def test_a_skipped_layout_is_not_checked_at_all():
    """The survey found one `monochrome.ctb` layout in the job, on `LIBRARY REVIEW 2`. It is
    scratch, `skip_layout` already excludes it, and a flag on it would be noise."""
    out = problems(Layout("LIBRARY REVIEW 2", ctb="monochrome.ctb"),
                   Layout("D1.1 DETAILS"))

    assert "LIBRARY REVIEW 2" not in out
    assert out["D1.1 DETAILS"] == []


def test_the_model_tab_is_not_a_sheet():
    out = problems(Layout("Model", ctb="", model=True), Layout("CS Cover Sheet"))

    assert "Model" not in out


def test_a_drawing_with_no_plotted_layout_says_so_loudly():
    """Invariant 6: zero of something the caller asked about is a flagged answer."""
    r = sheet.check(Document("C:/jobs/blocks-only.dwg", [Layout("Model", model=True)]))

    assert r.ok is False
    assert any(re.search(r"layout", f, re.I) for f in r.flags)
