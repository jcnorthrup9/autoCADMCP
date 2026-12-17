"""SendCommand is fire-and-forget, so "the file exists" is not "the file is finished"."""
from __future__ import annotations

import threading
import time

import pytest

from cadkit import lisp
from cadkit.results import Refused


def test_the_sentinel_is_what_proves_completeness(tmp_path):
    """LISP opens the file, writes lines, and closes it. A poll that fires in between reads a
    truncated harvest -- and the writer here pauses for LONGER than the settle window, which
    is exactly the case a size-settling heuristic gets wrong."""
    target = tmp_path / "harvest.txt"

    def writer():
        target.write_text("E 10=", encoding="utf-8")   # a partial line
        time.sleep(0.5)                                 # longer than `settle`
        target.write_text(f"E 10=(1.0 2.0 0.0)\n{lisp.SENTINEL}\n", encoding="utf-8")

    th = threading.Thread(target=writer)
    th.start()
    try:
        text = lisp.wait_for_file(str(target), timeout=6.0, poll=0.05, settle=0.1)
    finally:
        th.join()
    assert lisp.parse_dxf(text) == [{"10": [1.0, 2.0, 0.0]}]


def test_a_settle_window_alone_would_have_read_the_partial_file(tmp_path):
    """Why the sentinel exists. With `sentinel=None` the same timing returns a truncated
    harvest and nothing notices -- so strict parsing is all that stands behind it."""
    target = tmp_path / "partial.txt"
    target.write_text("E 10=", encoding="utf-8")
    text = lisp.wait_for_file(str(target), timeout=2.0, poll=0.02, settle=0.05,
                              sentinel=None)
    assert text == "E 10="
    with pytest.raises(Refused):
        lisp.parse_dxf(text)


def test_output_before_the_sentinel_is_returned_without_it(tmp_path):
    target = tmp_path / "h.txt"
    target.write_text(f"E 40=1.0\n{lisp.SENTINEL}\n", encoding="utf-8")
    assert lisp.SENTINEL not in lisp.wait_for_file(str(target), timeout=1.0, poll=0.02)


def test_a_file_that_never_gets_its_terminator_is_a_failed_harvest(tmp_path):
    (tmp_path / "trunc.txt").write_text("E 40=1.0\n", encoding="utf-8")
    with pytest.raises(Refused) as ex:
        lisp.wait_for_file(str(tmp_path / "trunc.txt"), timeout=0.3, poll=0.05)
    assert "terminator" in str(ex.value)
    assert "not an empty one" in str(ex.value)


def test_a_missing_file_is_a_failed_harvest_not_an_empty_one(tmp_path):
    with pytest.raises(Refused) as ex:
        lisp.wait_for_file(str(tmp_path / "never.txt"), timeout=0.3, poll=0.05)
    assert "not an empty one" in str(ex.value)


def test_an_empty_file_is_refused(tmp_path):
    (tmp_path / "empty.txt").write_text("", encoding="utf-8")
    with pytest.raises(Refused):
        lisp.wait_for_file(str(tmp_path / "empty.txt"), timeout=0.3, poll=0.05)


# ------------------------------------------------------------------ parsing
def test_entities_split_on_a_repeat_of_the_first_code():
    text = ("E 10=(1.0 2.0 0.0)\nE 40=3.0\n"
            "E 10=(5.0 6.0 0.0)\nE 40=7.0\n")
    rows = lisp.parse_dxf(text)
    assert rows == [{"10": [1.0, 2.0, 0.0], "40": 3.0},
                    {"10": [5.0, 6.0, 0.0], "40": 7.0}]


def test_values_keep_their_types():
    rows = lisp.parse_dxf('E 1="TEXT HERE"\nE 70=3\nE 40=1.5\n')
    assert rows[0] == {"1": "TEXT HERE", "70": 3, "40": 1.5}


def test_tag_filters_other_entity_kinds():
    text = 'LAYOUT 10=(0.0 0.0)\nVP 10=(1.0 1.0)\n'
    assert lisp.parse_dxf(text, tag="VP") == [{"10": [1.0, 1.0]}]


@pytest.mark.parametrize("bad", [
    "E 10\n",                  # no '='
    "nonsense\n",              # no tag/value split
    "E abc=1\n",               # non-numeric code
    "E 10=(1.0 oops 0.0)\n",   # unparseable point
])
def test_a_malformed_harvest_raises_rather_than_returning_part_of_itself(bad):
    """The source parses this with `ast.literal_eval` on string munging and a bare `eval`.
    Neither raises on a short read -- and a short read of a viewport harvest yields a
    believable viewport, which crops the wrong part of a sheet."""
    with pytest.raises(Refused):
        lisp.parse_dxf(bad)


def test_parse_point_refuses_a_short_read():
    with pytest.raises(Refused) as ex:
        lisp.parse_point([1.0], want=2)
    assert "short point" in str(ex.value)


def test_parse_point_truncates_a_long_read_to_what_was_asked():
    assert lisp.parse_point([1.0, 2.0, 3.0], want=2) == (1.0, 2.0)


def test_parse_point_rejects_a_string():
    with pytest.raises(Refused):
        lisp.parse_point("not a point")


# ------------------------------------------------------------------ programs
def test_entget_program_quotes_the_path_for_lisp():
    prog = lisp.entget_program(r"C:\out\vp.txt", '(quote ((0 . "VIEWPORT")))', (10, 12, 17))
    assert "C:/out/vp.txt" in prog
    assert "VIEWPORT" in prog
    assert "(list 10 12 17)" in prog


def test_entget_program_always_writes_its_terminator():
    """Including on an empty selection set, or a legitimately empty harvest would be
    indistinguishable from a failed one."""
    prog = lisp.entget_program("x.txt", "(quote ((0 . \"VIEWPORT\")))", (10,))
    assert lisp.SENTINEL in prog
    assert prog.index("(if _ss") < prog.index(lisp.SENTINEL) < prog.index("(close _f)")


def test_entget_program_survives_an_empty_selection_set():
    """`ssget` returns nil when nothing matches; the program must still close the file, or
    the poll loop waits out its timeout on a legitimately empty harvest."""
    prog = lisp.entget_program("x.txt", "(quote ((0 . \"VIEWPORT\")))", (10,))
    assert "(if _ss" in prog
    assert prog.index("(close _f)") > prog.index("(if _ss")


def test_lisp_path_uses_forward_slashes():
    assert lisp.lisp_path(r"C:\a\b.pdf") == "C:/a/b.pdf"


# ------------------------------------------------------------------ command-line chunking
class _Doc:
    """Records every SendCommand, so a test can see the lines AutoCAD would receive."""

    def __init__(self):
        self.sent: list[str] = []

    def SendCommand(self, s):
        self.sent.append(s)


def test_one_line_strips_comments_but_not_strings():
    src = '(princ "a ; not a comment")  ; real comment\n;| block\ncomment |;\n(princ   1)'
    assert lisp.one_line(src) == '(princ "a ; not a comment") (princ 1)'


def test_one_line_keeps_escaped_quotes_and_spaces_inside_strings():
    assert lisp.one_line('(princ "say \\"hi\\"   there")') == '(princ "say \\"hi\\"   there")'


def test_a_short_program_goes_as_one_line():
    doc = _Doc()
    lisp.send(doc, "(progn\n  (setq a 1)\n  (princ a))")
    assert doc.sent == ["(progn (setq a 1) (princ a))\n"]


def test_a_long_program_is_split_on_whole_forms_and_every_line_fits():
    #: The 2026-12-08 hang: one ~3,000 char eval left AutoCAD at "(_>".
    forms = [f'(defun c:t{i} () (princ "{"x" * 150}"))' for i in range(20)]
    doc = _Doc()
    lisp.send(doc, "\n".join(forms))
    assert len(doc.sent) > 1
    assert all(len(line) <= lisp.MAX_LINE + 1 for line in doc.sent)
    assert " ".join(l.rstrip("\n") for l in doc.sent) == " ".join(forms)


def test_a_single_form_over_the_limit_is_refused_and_nothing_is_sent():
    doc = _Doc()
    with pytest.raises(Refused, match="Split it into smaller defuns"):
        lisp.send(doc, f'(princ "{"x" * (lisp.MAX_LINE + 10)}")')
    assert doc.sent == []


@pytest.mark.parametrize("bad", ["(progn (princ 1)", "(princ 1))", '(princ "open)'])
def test_unbalanced_source_is_refused_rather_than_left_at_the_continuation_prompt(bad):
    doc = _Doc()
    with pytest.raises(Refused):
        lisp.send(doc, bad)
    assert doc.sent == []


def test_parens_inside_strings_do_not_count():
    assert lisp.top_level_forms('(princ ")(") (princ 2)') == ['(princ ")(")', "(princ 2)"]


def test_the_generated_programs_still_go_as_one_line():
    from cadkit.render import _plot_program

    for prog in (lisp.entget_program("C:\\t\\out.txt", '(quote ((0 . "VIEWPORT")))', (10, 40)),
                 _plot_program("A4.1", "ARCH full bleed D (36.00 x 24.00 Inches)", "0,0",
                               "C:\\t\\r.pdf")):
        doc = _Doc()
        lisp.send(doc, prog)
        assert doc.sent == [prog + "\n"]
