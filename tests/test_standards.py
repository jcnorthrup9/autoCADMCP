"""cadkit.standards: the office-standards check, on a hand-written dump.

The dump format is the console's (see `cadkit.standards.DUMP_LISP`). The drawing below is
small, but every case in it was met on a real sheet on 2026-12-05 (Awad A3.1, Ajit A4.1):
xrefs whose entities share handles, a rotated xref insert, text on a layer frozen in one
viewport, attributes on a block whose layer is off, dimension text that lives in a *D block.
"""
from __future__ import annotations

import pytest

from cadkit import headless, standards as S
from cadkit.config import Config
from cadkit.results import Refused

TOML = '''
[standards]
name = "Test Office"
status = "test"
[text]
style = "Arial Baltic"
fonts = ["arial.ttf"]
families = ["Arial"]
min_plotted = "3/32"
[heights]
title = "1/4"
[plot]
ctb = "PJCPlot.ctb"
media_hint = "ARCH"
[pdf]
fonts = ["ArialMT", "Arial-"]
'''


@pytest.fixture
def std(tmp_path):
    p = tmp_path / "office.toml"
    p.write_text(TOML, encoding="utf-8")
    return S.load(p)


def o(handle, kind, *pairs):
    lines = [f"@{handle}|{kind}"]
    for code, value in pairs:
        if isinstance(value, tuple):
            value = ",".join(f"{v:.6f}" for v in (list(value) + [0.0])[:3])
        lines.append(f"{code}={value}")
    return lines


def text(handle, layer, pos, h, content, style="Arial Baltic", space="Model", kind="TEXT",
         *extra):
    pairs = [("67", "1" if space != "Model" else "0")]
    if space is not None:
        pairs.append(("410", space))
    pairs += [("8", layer), ("10", pos), ("40", h), ("1", content), ("7", style), *extra]
    return o(handle, kind, *pairs)


def layer(handle, name, color=7, flags=0, plot=1):
    return o(handle, "LAYER", ("2", name), ("70", flags), ("62", color), ("290", plot))


def style(handle, name, file, family=None, height=0.0):
    pairs = [("2", name), ("70", 0), ("40", height), ("3", file)]
    if family:
        pairs.append(("xACAD:1000", family))
    return o(handle, "STYLE", *pairs)


def layout(handle, name, ctb, media="ARCH_full_bleed_D_(36.00_x_24.00_Inches)"):
    return o(handle, "LAYOUT", ("1", ""), ("2", "DWG To PDF.pc3"), ("4", media), ("7", ctb),
             ("1", name))


VIEWPORT = o("V1", "VIEWPORT", ("67", "1"), ("410", "A1"), ("8", "VP"), ("10", (18, 12)),
             ("40", 24.0), ("41", 16.0), ("12", (0, 0)), ("16", (0, 0, 1)),
             ("17", (500, 500)), ("45", 768.0), ("51", 0.0), ("69", 2), ("90", 0),
             ("341", "#L6"))
PSEUDO = o("V0", "VIEWPORT", ("67", "1"), ("410", "A1"), ("10", (18, 12)), ("40", 36.0),
           ("41", 24.0), ("12", (18, 12)), ("17", (0, 0)), ("45", 24.0), ("69", 1))


def drawing() -> str:
    lines = ["@@S"]
    lines += PSEUDO + VIEWPORT
    # paper space, A1: under, exact, within tolerance; a non-Arial style; a family-only Arial
    lines += text("P1", "A-NOTE", (2, 2), 0.0625, "TINY", space="A1")
    lines += text("P2", "A-NOTE", (2, 3), 0.09375, "EXACT", space="A1")
    lines += text("P3", "A-NOTE", (2, 4), 0.0930, "NEARLY", space="A1")
    lines += text("P4", "A-NOTE", (2, 5), 0.125, "ROMAN NOTE", "Roman", space="A1")
    lines += text("P5", "A-NOTE", (2, 6), 0.125, "FAMILY", "Fam", space="A1")
    lines += text("P6", "A-NOTE", (2, 7), 0.125, "{\\fFelix Titling|b0;HELLO}", "Arial Baltic",
                  "A1", "MTEXT")
    # model space, through V1 at 1:48 (shows x 500 +- 576, y 500 +- 384)
    lines += text("M1", "A-NOTE", (500, 500), 3.0, "THREE INCH")          # 1/16"
    lines += text("M2", "VPF", (500, 500), 3.0, "FROZEN IN V1")           # not in V1
    lines += text("M3", "OFFL", (500, 500), 3.0, "LAYER OFF")
    lines += text("M4", "A-NOTE", (5000, 5000), 3.0, "OUTSIDE")           # prints nowhere
    lines += text("M5", "A-NOTE", (520, 520), 6.0, "SIX INCH")            # 1/8", fine
    # xrefs X and Y: their text shares handle 1F, as real xrefs do
    lines += o("IX", "INSERT", ("67", "0"), ("410", "Model"), ("8", "0"), ("2", "X"),
               ("10", (400, 400)), ("41", 1.0), ("42", 1.0), ("50", 1.5707963267948966))
    lines += o("IY", "INSERT", ("67", "0"), ("410", "Model"), ("8", "XREFS"), ("2", "Y"),
               ("10", (500, 450)), ("41", 2.0), ("42", 2.0), ("50", 0.0))
    # a block on an OFF layer: its layer-0 text and attribute inherit OFF; an invisible attrib
    lines += o("IT", "INSERT", ("67", "0"), ("410", "Model"), ("8", "OFFL"), ("66", 1),
               ("2", "TAG"), ("10", (520, 520)), ("41", 1.0), ("42", 1.0), ("50", 0.0))
    lines += ["@AT1|ATTRIB", "330=#IT", "410=Model", "8=0", "10=520,520,0", "40=3.0",
              "1=INHERITS OFF", "7=Arial Baltic", "70=0"]
    lines += o("IV", "INSERT", ("67", "0"), ("410", "Model"), ("8", "A-NOTE"), ("66", 1),
               ("2", "ATTONLY"), ("10", (530, 530)), ("41", 1.0), ("42", 1.0), ("50", 0.0))
    lines += ["@AV1|ATTRIB", "330=#IV", "410=Model", "8=A-NOTE", "10=530,530,0", "40=1.0",
              "1=HIDDEN", "7=Arial Baltic", "70=1"]
    lines += ["@AV2|ATTRIB", "330=#IV", "410=Model", "8=A-NOTE", "10=531,531,0", "40=6.0",
              "1=SHOWN", "7=Arial Baltic", "70=0"]
    # a block on a FROZEN layer is not walked at all
    lines += o("IF", "INSERT", ("67", "0"), ("410", "Model"), ("8", "FRZ"), ("2", "TAG"),
               ("10", (500, 500)), ("41", 1.0), ("42", 1.0), ("50", 0.0))
    # a dimension: its text is the MTEXT in its *D block, at 2.4" -> 0.05" at 1:48
    lines += o("D1", "DIMENSION", ("67", "0"), ("410", "Model"), ("8", "A-NOTE"), ("2", "*D1"))
    # a layout on the wrong plot style, with nothing on it
    lines += ["@@B|X"] + o("BX", "BLOCK", ("2", "X"), ("10", (0, 0)), ("70", 36))
    lines += text("1F", "X|TEXT", (100, 0), 4.5, "XREF FELIX", "X|Felix", "Model", "MTEXT")
    lines += ["@@B|Y"] + o("BY", "BLOCK", ("2", "Y"), ("10", (0, 0)), ("70", 36))
    lines += text("1F", "Y|TEXT", (0, 0), 2.0, "XREF SMALL", "Y|Arial", "Model", "MTEXT")
    lines += ["@@B|TAG"] + o("BT", "BLOCK", ("2", "TAG"), ("10", (0, 0)), ("70", 2))
    lines += text("T1", "0", (0, 0), 3.0, "TAG BODY", space=None)
    lines += ["@@B|ATTONLY"] + o("BA", "BLOCK", ("2", "ATTONLY"), ("10", (0, 0)), ("70", 2))
    lines += ["@@B|*D1"] + o("BD", "BLOCK", ("2", "*D1"), ("10", (0, 0)), ("70", 1))
    lines += text("DT", "0", (510, 510), 2.4, "8'-10\"", "Arial Baltic", None, "MTEXT")
    lines += ["@@T"]
    lines += layer("L0", "0") + layer("L1", "A-NOTE") + layer("L2", "OFFL", color=-7)
    lines += layer("L3", "FRZ", flags=1) + layer("L5", "X|TEXT") + layer("L6", "VPF")
    lines += layer("L7", "Y|TEXT") + layer("L8", "XREFS")
    lines += style("S1", "Arial Baltic", "arial.ttf", "Arial Baltic")
    lines += style("S2", "Roman", "romans")
    lines += style("S3", "Fam", "", "Arial")
    lines += style("S4", "X|Felix", "", "Felix Titling")
    lines += style("S5", "Y|Arial", "Arial.TTF")
    lines += layout("LM", "Model", "")
    lines += layout("LA", "A1", "PJCPlot.ctb") + layout("LB", "A2", "acad.ctb")
    lines += layout("LC", "Layout1", "")       # the skip_layout fence: not checked
    return "\n".join(lines + ["END"]) + "\n"


@pytest.fixture
def result(std):
    return S.check(S.parse(drawing()), std, Config())


def by(result, rule):
    return [f for f in result["findings"] if f["rule"] == rule]


def small_samples(result):
    return {s for f in by(result, "small_text") for s in f["sample"]}


def test_the_standards_file_reads_fractions(std):
    assert std.min_plotted == 0.09375 and std.heights["title"] == 0.25
    assert std.ctb == "PJCPlot.ctb" and std.style == "Arial Baltic"


def test_a_missing_or_short_standards_file_is_refused(tmp_path):
    with pytest.raises(Refused, match="not there"):
        S.load(tmp_path / "nope.toml")
    (tmp_path / "short.toml").write_text("[text]\nstyle = 'Arial Baltic'\n")
    with pytest.raises(Refused, match="required key"):
        S.load(tmp_path / "short.toml")


def test_fonts_are_judged_by_file_then_family(std):
    assert std.font_ok("arial.ttf") and std.font_ok("C:\\Windows\\Fonts\\ARIAL.TTF")
    assert std.font_ok("", "Arial") and not std.font_ok("", "Felix Titling")
    assert not std.font_ok("romans") and not std.font_ok("archs.shx")
    assert std.pdf_font_ok("ABCDEF+ArialMT") and not std.pdf_font_ok("FelixTitling")


def test_paper_text_under_the_minimum_is_found_and_the_line_itself_is_not(result):
    paper = [f for f in by(result, "small_text") if f["where"] == "paper space"]
    assert [f["sample"] for f in paper] == [["TINY"]]
    assert paper[0]["printed"] == '1/16"' and paper[0]["minimum"] == '3/32"'


def test_model_text_is_measured_through_the_viewport_scale(result):
    three = [f for f in by(result, "small_text") if "THREE INCH" in f["sample"]]
    assert len(three) == 1 and three[0]["printed_in"] == pytest.approx(3 / 48, abs=1e-4)
    assert three[0]["where"] == "viewport V1 at 1:48"
    assert "SIX INCH" not in small_samples(result)


def test_hidden_text_is_not_checked(result):
    found = small_samples(result)
    assert not found & {"FROZEN IN V1", "LAYER OFF", "INHERITS OFF", "TAG BODY", "HIDDEN"}


def test_text_outside_every_viewport_is_counted_not_checked(result):
    assert "OUTSIDE" not in small_samples(result)
    assert any("outside every plotted viewport" in n for n in result["notes"])


def test_xrefs_that_share_handles_are_both_seen_through_their_inserts(result):
    # Y is inserted at scale 2: 2.0 drawn -> 4.0 in the host -> 1/12" at 1:48.
    y = [f for f in by(result, "small_text") if "XREF SMALL" in f["sample"]]
    assert y and y[0]["printed_in"] == pytest.approx(4 / 48, abs=1e-4)
    assert y[0]["via"] == {"Y": 1}
    # X is rotated 90 degrees about (400, 400): (100, 0) lands at (400, 500), inside V1.
    felix = [f for f in by(result, "font") if f["style"] == "X|Felix"]
    assert felix and felix[0]["sample"] == ["XREF FELIX"]


def test_dimension_text_is_the_mtext_in_its_block(result):
    assert any(f["sample"] == ["8'-10\""] and f["printed_in"] == pytest.approx(0.05, abs=1e-4)
               for f in by(result, "small_text"))


def test_attributes_follow_their_insert(result):
    used = {f["style"] for f in by(result, "font")}
    assert "SHOWN" not in small_samples(result)          # 6" at 1:48 is 1/8"
    assert "Arial Baltic" not in used


def test_non_arial_styles_and_inline_fonts_are_found(result):
    fonts = {f["style"]: f for f in by(result, "font")}
    assert set(fonts) == {"Roman", "X|Felix"}
    assert fonts["Roman"]["font"] == "romans" and fonts["Roman"]["items"] == 1
    inline = by(result, "inline_font")
    assert inline and inline[0]["font"] == "Felix Titling" and inline[0]["sample"] == ["HELLO"]


def test_layouts_off_the_office_plot_style_are_found_and_fenced_ones_skipped(result):
    assert [(f["layout"], f["ctb"]) for f in by(result, "ctb")] == [("A2", "acad.ctb")]
    assert result["checked"]["layouts"] == ["A1", "A2"]


def test_flags_are_one_line_per_layout_for_small_text(result, std):
    lines = S.flags(result, std)
    small = [ln for ln in lines if "print under" in ln]
    assert len(small) == 1 and small[0].startswith("STANDARDS: ")
    assert 'the smallest 0.0500"' in small[0]
    assert "viewport V1 at 1:48: 3" in small[0] and "paper space: 1" in small[0]


def test_a_dump_that_did_not_finish_is_refused():
    with pytest.raises(Refused, match="did not finish"):
        S.parse(drawing().replace("END\n", ""))


def test_fractions_read_as_a_drafter_writes_them():
    assert S.frac(0.0625) == '1/16"' and S.frac(0.09375) == '3/32"'
    assert S.frac(1.5) == '1-1/2"' and S.frac(0.05) == '0.0500"'


def test_the_dump_script_fits_the_console():
    script = headless.build_script(S.DUMP_LISP + S.dump_call("C:/" + "deep/" * 30 + "d"))
    assert max(len(ln) for ln in script.splitlines()) <= headless.MAX_LINE
