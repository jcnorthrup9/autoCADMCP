"""Invariant 6: a query returning zero of something says so loudly."""
from __future__ import annotations

import json

from cadkit.results import Refused, Result


def test_undeclared_empty_category_is_not_a_flag():
    """Nobody asked, so nothing is wrong."""
    r = Result()
    assert r.ok
    assert r.flags == []


def test_expected_but_empty_is_flagged():
    """PLAYBOOK 43: `sd04_plan.py` reported 0 roof lines and it read as a clean answer."""
    r = Result().expect("roof_lines")
    assert not r.ok
    assert any("roof_lines" in f and "ZERO" in f for f in r.flags)


def test_a_found_category_clears_its_flag():
    r = Result().expect("roof_lines")
    r.add("roof_lines", handle="2C0B3")
    assert r.ok
    assert r.counts["roof_lines"] == 1


def test_one_empty_category_among_several_still_flags():
    r = Result().expect("roof_lines", "beams")
    r.add("roof_lines", handle="A")
    assert not r.ok
    assert len(r.flags) == 1
    assert "beams" in r.flags[0]


def test_flags_come_first_in_the_payload():
    """A model reading the result must meet the flags before the rows."""
    r = Result().expect("beams")
    r.add("roof_lines", handle="A")
    keys = list(r.to_dict().keys())
    assert keys[0] == "flags"
    assert keys.index("flags") < keys.index("rows")


def test_truthiness_is_trustworthiness_not_emptiness():
    """`if result:` on a list is how a silent zero reads as "nothing to do"."""
    empty_unasked = Result()
    assert bool(empty_unasked) is True
    assert len(empty_unasked) == 0

    empty_asked = Result().expect("beams")
    assert bool(empty_asked) is False


def test_hand_raised_flags_dedupe():
    r = Result()
    r.flag("two target lists were never compared")
    r.flag("two target lists were never compared")
    assert len(r.flags) == 1


def test_expect_is_idempotent():
    r = Result().expect("a").expect("a", "b")
    assert r.expected == ["a", "b"]


def test_counts_include_undeclared_categories():
    r = Result().expect("a")
    r.add("b", x=1)
    assert r.counts == {"a": 0, "b": 1}


def test_payload_is_json_serialisable():
    r = Result(dwg="x.dwg").expect("beams")
    r.add("beams", handle="2C0B3", layer="S-BEAM")
    r.note("measured by text box, not bounding box")
    json.dumps(r.to_dict())


def test_to_text_leads_with_the_flag():
    r = Result().expect("beams")
    assert r.to_text().splitlines()[0].startswith("!!")


def test_of_filters_by_category():
    r = Result()
    r.add("a", i=1)
    r.add("b", i=2)
    r.add("a", i=3)
    assert [row["i"] for row in r.of("a")] == [1, 3]


def test_extend_adds_many():
    r = Result().extend("a", [{"i": 1}, {"i": 2}])
    assert r.counts["a"] == 2


def test_refused_always_carries_the_prefix():
    """31 files in the source spell this `sys.exit("REFUSED: ...")`."""
    assert str(Refused("workbook locked")).startswith("REFUSED:")
    assert str(Refused("REFUSED: already prefixed")).count("REFUSED") == 1


def test_refused_keeps_detail():
    ex = Refused("not open", path="x.dwg")
    assert ex.detail["path"] == "x.dwg"
