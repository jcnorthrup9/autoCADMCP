"""The shipped examples must compile in the real sandbox and behave as documented.

An example that has drifted out of the namespace it claims to run in is worse than none: it
teaches a model the wrong calling convention. So these run for real, against fakes.
"""
from __future__ import annotations

import pathlib

import pytest

from cadkit.config import Config
from cadmcp import recorder, sandbox
from tests import fakes

EXAMPLES = pathlib.Path(__file__).resolve().parent.parent / "examples"


class Attr:
    def __init__(self, tag: str, text: str):
        self.TagString = tag
        self.TextString = text


class Callout(fakes.Entity):
    """A callout block carrying its detail number as an attribute, as the real ones do."""

    def __init__(self, handle: str, num: str, x: float, y: float,
                 layer: str = "A-ANNO-NOTE"):
        super().__init__("AcDbBlockReference", handle, layer=layer)
        self._attrs = [Attr("DETNUM", num)]
        self.InsertionPoint = (x, y, 0.0)

    def GetAttributes(self) -> list:
        return self._attrs


def run_example(name: str, entities: list, apply: bool = False):
    code = (EXAMPLES / name).read_text(encoding="utf-8")
    lay = fakes.Layout("S3.1", entities)
    doc = fakes.Document("C:/job/x.dwg", layouts=[lay])
    rec = recorder.Recorder(doc, apply=apply, space=lay.Block)
    ns = sandbox.build(doc, Config(), layout=lay, recorder=rec)
    return sandbox.run(code, ns, label=f"<{name}>"), rec


@pytest.mark.parametrize("name", [p.name for p in EXAMPLES.glob("*.py")])
def test_every_example_compiles(name):
    import builtins

    code = (EXAMPLES / name).read_text(encoding="utf-8")
    compile(code, name, "exec")
    assert "ops." in code or "out." in code, f"{name} uses neither ops nor out"
    assert builtins  # keep the import meaningful


def test_place_callouts_flags_a_zero_rather_than_returning_empty():
    """Invariant 6 reaching all the way through an example."""
    out, rec = run_example("place_callouts.py", [fakes.Entity("AcDbLine", "L1")])
    assert not out.ok
    assert any("ZERO" in f for f in out.flags)
    assert rec.ops == []


def test_place_callouts_ignores_detail_numbers_it_is_not_responsible_for():
    out, rec = run_example("place_callouts.py",
                           [Callout("A", "08", 400.0, 400.0)])
    assert any("ZERO" in f for f in out.flags), "an 08 is not this pass's work"
    assert rec.ops == []


def test_place_callouts_ignores_other_layers():
    out, _rec = run_example("place_callouts.py",
                            [Callout("A", "04", 10.0, 10.0, layer="S-BEAM")])
    assert any("ZERO" in f for f in out.flags)


def test_place_callouts_refuses_a_collision_instead_of_stacking_bubbles():
    """Two target lists that never get compared will collide: one callout printed on top of
    another, and nothing caught it but a picture. So the example compares them."""
    out, rec = run_example("place_callouts.py", [
        Callout("2C0B3", "04", 100.0, 200.0),
        Callout("2C0B4", "05", 100.0, 205.0),   # inside BUBBLE_CLEAR of the first
    ])
    assert len(rec.refusals) == 1
    assert "within" in rec.refusals[0]["why"]
    assert rec.refusals[0]["handle"] == "2C0B4"
    assert out.counts["refused"] == 1


def test_a_refusal_is_recorded_as_a_decision_not_an_absence():
    """It must appear in the plan's not_placed, so 18 targets becoming 12 says so."""
    _out, rec = run_example("place_callouts.py", [
        Callout("A", "04", 100.0, 200.0),
        Callout("B", "05", 100.0, 205.0),
    ])
    assert rec.summary()["refused"] == 1


def test_an_already_positioned_callout_is_noted_not_silently_skipped():
    """A pass that proposes nothing must not look identical to one that found nothing."""
    out, rec = run_example("place_callouts.py", [Callout("2C0B3", "04", 100.0, 200.0)])
    assert rec.ops == [], "the stub proposes the current position, so there is nothing to do"
    assert any("already in position" in n for n in out.notes)


def test_a_skipped_entity_makes_the_target_list_provisional():
    """If the walk dropped something, the list is a floor, not a total."""
    ents = [Callout("A", "04", 100.0, 200.0), Callout("B", "04", 300.0, 400.0)]
    lay = fakes.Layout("S3.1", ents)
    lay.Block = fakes.Block(ents, fail_on_item={1})
    doc = fakes.Document("C:/job/x.dwg", layouts=[lay])
    rec = recorder.Recorder(doc, apply=False, space=lay.Block)
    code = (EXAMPLES / "place_callouts.py").read_text(encoding="utf-8")
    out = sandbox.run(code, sandbox.build(doc, Config(), layout=lay, recorder=rec))
    assert any("floor, not a total" in f for f in out.flags)


def test_the_example_proposes_nothing_in_dry_mode_by_construction():
    """`apply=False` is the plan; it must not touch the entity."""
    c = Callout("2C0B3", "04", 100.0, 200.0)
    before = c.InsertionPoint
    run_example("place_callouts.py", [c], apply=False)
    assert c.InsertionPoint == before
