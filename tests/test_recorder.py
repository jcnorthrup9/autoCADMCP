"""Writing a LAYOUT's plot setup: the gap found on 2026-11-27, and the guard on it.

`Recorder.modify` read `entity.Layer` unconditionally. An `AcDbLayout` has `Handle` and
`ObjectName` but raises `AttributeError` on `Layer`, so every one of `cad_check`'s sheet
findings was detect-only -- the server could tell you a sheet plotted through the wrong plot
style and could not fix it. Measured against AutoCAD 2025 on a throwaway copy that day:

    StyleSheet          writable, sticks, dirties the document
    ConfigName          writable
    CanonicalMediaName  writable
    PlotOrigin          READ-ONLY, as a tuple and as a pt() variant alike

No AutoCAD needed here. The live suite covers the round trip; this covers the rule.
"""
from __future__ import annotations

import pytest

from cadkit import sheet
from cadkit.results import Refused
from cadmcp import recorder
from cadmcp.server import sheet_setup_ops


class FakeLayout:
    """An `AcDbLayout` as COM presents it: no `Layer`, and that is not a bug."""

    def __init__(self, name="S3.1 Prop Roof", handle="59", ctb="acad.ctb"):
        self.Name = name
        self.Handle = handle
        self.ObjectName = "AcDbLayout"
        self.StyleSheet = ctb
        self.ConfigName = "DWG To PDF.pc3"
        self.CanonicalMediaName = "ARCH_full_bleed_D_(24.00_x_36.00_Inches)"

    def __getattr__(self, name):  # pragma: no cover - only Layer is ever asked for
        raise AttributeError(f"<unknown>.{name}")


# -------------------------------------------------- the table is the guarantee
def test_every_writable_guarded_property_is_listed():
    """The rule: the recorder writes a layout property only where `cad_check` would notice it
    going wrong. A guarded property that is writable but unlisted is a silent gap."""
    guarded = set(recorder.GUARDED_PROPERTY) | {"title_block"}

    assert guarded == set(sheet.GUARDED), "cadkit.sheet.GUARDED moved; update the map"


def test_nothing_is_writable_that_is_not_guarded():
    listed = set(recorder.NON_GRAPHICAL["AcDbLayout"])

    assert listed <= set(recorder.GUARDED_PROPERTY.values())


def test_plot_origin_is_deliberately_not_writable():
    """Read-only through COM. Documented rather than attempted and silently failing."""
    assert recorder.GUARDED_PROPERTY["plot_origin"] == "PlotOrigin"
    assert "PlotOrigin" not in recorder.NON_GRAPHICAL["AcDbLayout"]


# -------------------------------------------------- modify on a Layer-less object
def test_a_layout_records_with_no_layer_rather_than_raising():
    rec = recorder.Recorder(doc=None, apply=False)

    op = rec.modify(FakeLayout(), {"StyleSheet": "PJCPlot.ctb"})

    assert op["kind"] == "modify"
    assert op["handle"] == "59"
    assert op["object"] == "AcDbLayout"
    #: None, not "", and not an exception. `sidecar.reverse` passes it straight through and
    #: `may_delete` never sees a modify op.
    assert op["layer"] is None
    assert op["before"] == {"StyleSheet": "acad.ctb"}
    assert op["after"] == {"StyleSheet": "PJCPlot.ctb"}


def test_the_layout_name_is_recorded_because_a_handle_is_unreadable():
    op = recorder.Recorder(doc=None, apply=False).modify(
        FakeLayout(name="S4.1 Prop Lateral"), {"StyleSheet": "PJCPlot.ctb"})

    assert op["name"] == "S4.1 Prop Lateral"


def test_apply_actually_writes_the_property():
    lay = FakeLayout()

    recorder.Recorder(doc=None, apply=True).modify(lay, {"StyleSheet": "PJCPlot.ctb"})

    assert lay.StyleSheet == "PJCPlot.ctb"


def test_an_unverifiable_property_is_refused_by_name():
    """Refusing beats writing something `cad_check` cannot confirm afterwards."""
    with pytest.raises(Refused) as ex:
        recorder.Recorder(doc=None, apply=True).modify(
            FakeLayout(), {"StyleSheet": "PJCPlot.ctb", "PlotRotation": 1})

    assert "PlotRotation" in str(ex.value)
    #: And it says what IS allowed, so the caller is not left guessing.
    assert "StyleSheet" in str(ex.value)


def test_a_refusal_writes_nothing_at_all():
    """All or nothing: a partially applied sheet setup is worse than a refused one."""
    lay = FakeLayout()

    with pytest.raises(Refused):
        recorder.Recorder(doc=None, apply=True).modify(
            lay, {"StyleSheet": "PJCPlot.ctb", "PlotOrigin": (0.0, 0.0)})

    assert lay.StyleSheet == "acad.ctb"


# -------------------------------------------------- the loud flag
def layout_op(**kw):
    base = {"kind": "modify", "handle": "59", "object": "AcDbLayout",
            "name": "S3.1 Prop Roof", "applied": True,
            "before": {"StyleSheet": "acad.ctb"}, "after": {"StyleSheet": "PJCPlot.ctb"}}
    base.update(kw)
    return base


def test_a_sheet_setup_write_is_announced_with_both_values():
    out = sheet_setup_ops([layout_op()])

    assert len(out) == 1
    assert "SHEET SETUP CHANGED" in out[0]
    assert "S3.1 Prop Roof" in out[0]
    assert "'acad.ctb'" in out[0] and "'PJCPlot.ctb'" in out[0]


def test_an_ordinary_entity_write_is_not_announced():
    """Retexting an MText is not a sheet-setup change, and a flag that fires on everything
    is a flag nobody reads."""
    assert sheet_setup_ops([{"kind": "modify", "handle": "A1", "object": "AcDbMText",
                             "layer": "A-ANNO", "applied": True,
                             "before": {"TextString": "A"},
                             "after": {"TextString": "B"}}]) == []


def test_a_dry_run_announces_nothing():
    """`cad_plan` must not warn about a change it did not make."""
    assert sheet_setup_ops([layout_op(applied=False)]) == []


def test_a_write_that_changed_nothing_is_not_announced():
    assert sheet_setup_ops([layout_op(after={"StyleSheet": "acad.ctb"})]) == []


def test_it_falls_back_to_the_handle_when_there_is_no_name():
    out = sheet_setup_ops([layout_op(name=None)])

    assert "handle 59" in out[0]
