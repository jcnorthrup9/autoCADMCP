"""cadkit.entdump without AutoCAD: the dump format, the diff, and the limits the console imposes.

The live measurements behind the module (an empty body diffs to zero on a real sheet; DXFOUT
does not) are in its docstring. These pin the parts that need no console: that a zero from
`diff` is a real zero, that a partial dump is refused rather than diffed, and that nothing this
module sends to the console can be truncated into a hang.
"""
from __future__ import annotations

import re

import pytest

from cadkit import entdump, headless
from cadkit.results import Refused
from cadkit.sidecar import Sidecar


def dump(*objs: str) -> str:
    return "\n".join(objs) + "\nEND\n"


LINE = "@A1|LINE\n0=LINE\n8=0\n10=0.0000000000000000,0.0000000000000000,0.0\n11=10.0,10.0,0.0"
LINE_MOVED = "@A1|LINE\n0=LINE\n8=0\n10=0.0000000000000000,0.0000000000000000,0.0\n11=20.0,10.0,0.0"
TEXT = "@B2|TEXT\n0=TEXT\n8=A-ANNO\n1=NOTE\n40=0.125"
VIEW = "@C3|VIEWPORT\n0=VIEWPORT\n8=0\n69=1\n10=18.0,12.0,0.0\n41=24.0"
VIEW_ZOOMED = "@C3|VIEWPORT\n0=VIEWPORT\n8=0\n69=1\n10=18.0,30.0,0.0\n41=60.0"


def test_the_same_dump_twice_diffs_to_zero():
    a = entdump.parse(dump(LINE, TEXT))
    assert entdump.diff(a, entdump.parse(dump(LINE, TEXT))) == []


def test_a_new_handle_is_a_create_with_the_whole_object_as_its_spec():
    ops = entdump.diff(entdump.parse(dump(TEXT)), entdump.parse(dump(TEXT, LINE)))
    assert [(o["kind"], o["handle"], o["layer"]) for o in ops] == [("create", "A1", "0")]
    assert ["11", [10.0, 10.0, 0.0]] in ops[0]["after"]["spec"]["tags"]


def test_a_vanished_handle_is_a_delete_that_carries_a_restore_spec():
    ops = entdump.diff(entdump.parse(dump(TEXT, LINE)), entdump.parse(dump(TEXT)))
    assert [(o["kind"], o["handle"]) for o in ops] == [("delete", "A1")]
    Sidecar("x.dwg").add(ops[0])   # a delete without a restore spec would be refused here


def test_a_modify_records_only_what_changed():
    ops = entdump.diff(entdump.parse(dump(LINE)), entdump.parse(dump(LINE_MOVED)))
    assert ops == [{"kind": "modify", "handle": "A1", "before": {"dxf.11": [10.0, 10.0, 0.0]},
                    "after": {"dxf.11": [20.0, 10.0, 0.0]}, "layer": "0", "type": "LINE"}]


def test_a_layer_called_0_stays_a_name():
    ops = entdump.diff(entdump.parse(dump()), entdump.parse(dump(LINE)))
    assert ops[0]["layer"] == "0"
    assert ["8", "0"] in ops[0]["after"]["spec"]["tags"]


def test_repeated_codes_are_told_apart_by_position():
    a = entdump.parse(dump("@D4|LWPOLYLINE\n0=LWPOLYLINE\n8=0\n10=0.0,0.0\n10=1.0,0.0\n10=1.0,1.0"))
    b = entdump.parse(dump("@D4|LWPOLYLINE\n0=LWPOLYLINE\n8=0\n10=0.0,0.0\n10=2.0,0.0\n10=1.0,1.0"))
    (op,) = entdump.diff(a, b)
    assert op["before"] == {"dxf.10#1": [1.0, 0.0]} and op["after"] == {"dxf.10#1": [2.0, 0.0]}


def test_a_layouts_own_viewport_zooming_is_not_an_edit():
    """Measured: the console moves the active layout's id-1 viewport between the two dumps."""
    assert entdump.diff(entdump.parse(dump(VIEW)), entdump.parse(dump(VIEW_ZOOMED))) == []


def test_a_real_viewport_moving_is_an_edit():
    real = VIEW.replace("69=1", "69=2")
    zoomed = VIEW_ZOOMED.replace("69=1", "69=2")
    assert len(entdump.diff(entdump.parse(dump(real)), entdump.parse(dump(zoomed)))) == 1


def test_a_layout_becoming_current_is_not_an_edit():
    """Measured: a bare CTAB switch renumbers every viewport and zooms the layout's own view."""
    own_before = VIEW.replace("69=1", "68=0\n69=0")
    own_after = VIEW_ZOOMED.replace("69=1", "68=1\n69=1")
    real_before = "@E5|VIEWPORT\n0=VIEWPORT\n8=0\n68=0\n69=0\n10=5.0,5.0,0.0"
    real_after = "@E5|VIEWPORT\n0=VIEWPORT\n8=0\n68=2\n69=2\n10=5.0,5.0,0.0"
    assert entdump.diff(entdump.parse(dump(own_before, real_before)),
                        entdump.parse(dump(own_after, real_after))) == []


def test_turning_a_viewport_off_on_the_current_layout_is_still_an_edit():
    on = "@E5|VIEWPORT\n0=VIEWPORT\n8=0\n68=2\n69=2\n10=5.0,5.0,0.0"
    (op,) = entdump.diff(entdump.parse(dump(on)), entdump.parse(dump(on.replace("68=2", "68=0"))))
    assert op["before"] == {"dxf.68": 2} and op["after"] == {"dxf.68": 0}


def test_mtext_laid_out_extents_are_not_an_edit_but_its_content_is():
    m = "@F6|MTEXT\n0=MTEXT\n8=0\n1=NOTE\n41=4.0\n42=5.521429\n43=0.2"
    stale = m.replace("42=5.521429", "42=0.95")
    assert entdump.diff(entdump.parse(dump(m)), entdump.parse(dump(stale))) == []
    (op,) = entdump.diff(entdump.parse(dump(m)), entdump.parse(dump(stale.replace("1=NOTE", "1=NEW"))))
    assert op["after"] == {"dxf.1": "NEW"}


def test_a_dump_that_did_not_finish_is_refused():
    with pytest.raises(Refused, match="did not finish"):
        entdump.parse(LINE + "\n")


def test_a_dump_with_an_object_it_could_not_serialise_is_refused():
    with pytest.raises(Refused, match="could not serialise"):
        entdump.parse(dump(LINE, "!ERR bad argument type: stringp nil"))


def test_a_handle_walked_twice_is_one_object():
    objs = entdump.parse(dump(LINE, LINE_MOVED))
    assert list(objs) == ["A1"] and objs["A1"].keyed()["11"].startswith("10.0")


def test_parts_are_read_in_order_and_removed(tmp_path):
    p = tmp_path / "d.pre"
    (tmp_path / "d.pre.0").write_text(LINE + "\n")
    (tmp_path / "d.pre.1").write_text(TEXT + "\nEND\n")
    assert list(entdump.read(p)) == ["A1", "B2"]
    entdump.remove(p)
    assert not list(tmp_path.iterdir())


def test_a_dump_never_written_is_refused(tmp_path):
    with pytest.raises(Refused, match="never written"):
        entdump.read(tmp_path / "nothing")


# ---- what goes to the console -------------------------------------------------------------

def test_the_dump_lisp_fits_the_console():
    for ln in entdump.DUMP_LISP:
        assert len(ln) <= headless.MAX_LINE, ln
        ln.encode("ascii")
    #: Balanced, so no form swallows the next line of the body.
    text = "\n".join(l for l in entdump.DUMP_LISP if not l.lstrip().startswith(";"))
    text = re.sub(r'"(?:[^"\\]|\\.)*"', '""', text)
    assert text.count("(") == text.count(")")


def test_every_layouts_paper_space_is_walked_not_only_the_current_one():
    # entnext reaches only the current layout; a CTAB switch then read as 108 ops on a real
    # sheet. tblnext does not list *Paper_Space<n>, so paper space comes from ssget X.
    text = "\n".join(entdump.DUMP_LISP)
    assert "(ssget \"_X\" '((67 . 1)))" in text
    assert '"SEQEND"' in text


def test_a_long_dump_path_is_built_in_short_lines(tmp_path):
    deep = tmp_path / ("OneDrive - a very long folder name " * 6) / "dump_1234.pre"
    lines = entdump.dump_call(deep)
    assert len(lines) > 2 and all(len(l) <= headless.MAX_LINE for l in lines)
    headless.build_script(lines)   # refuses any line the console would truncate


def _lisp_value(lines: list[str], var: str) -> str:
    """Evaluate set_string's output the way AutoLISP would."""
    out = ""
    for ln in lines:
        m = re.match(rf'\(setq {re.escape(var)} (?:\(strcat {re.escape(var)} )?"((?:[^"\\]|\\.)*)"', ln)
        assert m, ln
        piece = re.sub(r"\\(.)", r"\1", m.group(1))
        out = piece if "(strcat" not in ln else out + piece
    return out


@pytest.mark.parametrize("text", [
    "C:/short/path.log",
    "C:/" + "a" * 300 + "/x.log",
    "back\\slashes\\\\\\\\ and \"quotes\" " * 6,
    "\\" * 101,
    "",
])
def test_set_string_round_trips_and_every_line_fits(text):
    lines = headless.set_string("v", text)
    assert all(len(l) <= headless.MAX_LINE for l in lines)
    assert _lisp_value(lines, "v") == text
