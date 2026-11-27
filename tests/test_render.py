"""Invariant 3: a render must prove its page size.

This file is PLAYBOOK 43 as a unit test. The scar: `-PLOT`'s paper-size prompt was answered
with `""`, the OS default became Letter, and every 36x24 sheet came back 11x8.5 with the plan
missing -- while the plot succeeded and the PNG appeared. So the test builds both papers for
real and demands that one passes and the other raises.
"""
from __future__ import annotations

import os

import pytest

from cadkit import render
from cadkit.config import Config

pymupdf = pytest.importorskip("pymupdf")


def _pdf(tmp_path, name, w_in, h_in, ink=False):
    """A real one-page PDF at a given paper size."""
    doc = pymupdf.open()
    page = doc.new_page(width=w_in * 72, height=h_in * 72)
    if ink:
        page.draw_rect(pymupdf.Rect(10, 10, w_in * 72 - 10, h_in * 72 - 10),
                       fill=(0, 0, 0))
    path = str(tmp_path / name)
    doc.save(path)
    doc.close()
    return path


@pytest.fixture
def arch_d(tmp_path):
    return _pdf(tmp_path, "archd.pdf", 36, 24)


@pytest.fixture
def letter(tmp_path):
    return _pdf(tmp_path, "letter.pdf", 8.5, 11)


# ------------------------------------------------------------------ the assertion
def test_page_size_is_measured_in_inches(arch_d):
    w, h = render.page_size_in(arch_d)
    assert (round(w), round(h)) == (36, 24)


def test_the_expected_paper_passes(arch_d):
    assert render.assert_page_size(arch_d, Config())


def test_letter_raises_instead_of_being_measured(letter):
    """The whole scar in one assertion."""
    with pytest.raises(render.PageSizeWrong) as ex:
        render.assert_page_size(letter, Config())
    msg = str(ex.value)
    assert "8.50" in msg and "36.00" in msg
    assert "SUCCEEDED" in msg, "the message must say the plot worked and the paper is wrong"


def test_either_orientation_passes(tmp_path):
    rotated = _pdf(tmp_path, "rot.pdf", 24, 36)
    assert render.assert_page_size(rotated, Config())


def test_a_config_override_changes_what_is_accepted(letter):
    assert render.assert_page_size(letter, Config(sheet_w=8.5, sheet_h=11.0))


def test_tolerance_is_tight_enough_to_catch_a_wrong_sheet(tmp_path):
    """ANSI D is 34x22 -- close to ARCH D, and not the same paper."""
    ansi_d = _pdf(tmp_path, "ansid.pdf", 34, 22)
    with pytest.raises(render.PageSizeWrong):
        render.assert_page_size(ansi_d, Config())


# ------------------------------------------------------------------ unique names
def test_output_names_are_unique_per_call():
    """PLAYBOOK 41: a guard that writes to a fixed filename can pass on the PREVIOUS run's
    file. Three bands returned byte-identical ink before anyone noticed."""
    names = {render.unique_name("band", "png") for _ in range(3)}
    import time
    time.sleep(0.002)
    names.add(render.unique_name("band", "png"))
    assert len(names) > 1
    assert all(n.startswith("band_") and n.endswith(".png") for n in names)


# ------------------------------------------------------------------ ink
def test_a_blank_page_has_almost_no_ink(tmp_path, arch_d):
    png = str(tmp_path / "blank.png")
    render.rasterize(arch_d, png, dpi=20)
    assert render.ink_fraction(png)["ink_pct"] < 0.05


def test_an_inked_page_is_not_clear(tmp_path):
    inked = _pdf(tmp_path, "inked.pdf", 36, 24, ink=True)
    png = str(tmp_path / "inked.png")
    render.rasterize(inked, png, dpi=20)
    out = render.is_clear(png)
    assert out["ink_pct"] > 50
    assert out["clear"] is False


def test_a_blank_band_reads_as_clear(tmp_path, arch_d):
    png = str(tmp_path / "band.png")
    render.rasterize(arch_d, png, dpi=20)
    assert render.is_clear(png)["clear"] is True


# ------------------------------------------------------------------ cropping
def test_crop_measures_from_the_bottom_left_in_sheet_inches(tmp_path):
    """Sheet inches run up from the bottom-left; PDF y runs down from the top. Getting this
    backwards crops the wrong half of the sheet and looks plausible."""
    doc = pymupdf.open()
    page = doc.new_page(width=36 * 72, height=24 * 72)
    #: Ink the BOTTOM 6 inches: PDF y from 18in to 24in down from the top.
    page.draw_rect(pymupdf.Rect(0, 18 * 72, 36 * 72, 24 * 72), fill=(0, 0, 0))
    src = str(tmp_path / "bottom.pdf")
    doc.save(src)
    doc.close()

    low = str(tmp_path / "low.png")
    high = str(tmp_path / "high.png")
    render.rasterize(src, low, dpi=20, crop=(0, 0, 36, 6))
    render.rasterize(src, high, dpi=20, crop=(0, 18, 36, 24))
    assert render.ink_fraction(low)["ink_pct"] > 90, "y=0..6 must be the inked bottom"
    assert render.ink_fraction(high)["ink_pct"] < 5, "y=18..24 must be the blank top"


def test_crop_is_smaller_than_the_full_sheet(tmp_path, arch_d):
    full = str(tmp_path / "full.png")
    crop = str(tmp_path / "crop.png")
    render.rasterize(arch_d, full, dpi=20)
    render.rasterize(arch_d, crop, dpi=20, crop=(0, 0, 6, 4))
    assert os.path.getsize(crop) < os.path.getsize(full)
    assert render.ink_fraction(crop)["pixels"] < render.ink_fraction(full)["pixels"]


# ------------------------------------------------------------------ the plot program
def test_the_plot_program_names_the_media_explicitly():
    """The bug was `""` here, meaning "accept the default"."""
    prog = render._plot_program("S3.1", "ARCH D (36.00 x 24.00 Inches)", "0,0", r"C:\o\x.pdf")
    assert "ARCH D (36.00 x 24.00 Inches)" in prog
    assert "C:/o/x.pdf" in prog, "LISP needs forward slashes"
    assert "BACKGROUNDPLOT" in prog, "a background plot returns before the file exists"
    assert prog.count('"_N"') >= 1, "page setup changes must not be saved"


# ------------------------------------------------------------------ the attachment
def test_a_big_render_is_downscaled_for_sending(tmp_path, arch_d):
    """A 36x24 sheet at 60 dpi is 2160x1440. What goes on the wire should not be."""
    png = str(tmp_path / "full.png")
    render.rasterize(arch_d, png, dpi=60)
    att = render.attachment(png, str(tmp_path / "att.png"), max_px=1400)

    assert att["source_px"] == [2160, 1440]
    assert max(att["px"]) == 1400
    assert att["px"] == [1400, 933], "the aspect ratio must survive"
    assert 0 < att["scale"] < 1
    assert att["attachable"] is True
    assert os.path.getsize(att["png"]) < os.path.getsize(png)


def test_the_measured_png_is_never_the_one_resized(tmp_path, arch_d):
    """Resampling moves ink, so the file ink_fraction counts must come back untouched."""
    png = str(tmp_path / "full.png")
    render.rasterize(arch_d, png, dpi=60)
    before = render.ink_fraction(png)

    att = render.attachment(png, str(tmp_path / "att.png"), max_px=200)

    assert att["png"] != png
    assert render.ink_fraction(png) == before


def test_a_small_render_is_sent_as_it_is(tmp_path, arch_d):
    png = str(tmp_path / "small.png")
    render.rasterize(arch_d, png, dpi=10)
    att = render.attachment(png, str(tmp_path / "att.png"), max_px=1400)

    assert att["scale"] == 1.0
    assert att["px"] == att["source_px"]


def test_too_many_bytes_is_reported_not_sent(tmp_path, arch_d):
    """An enormous render is a result worth seeing, not a reason to wedge the client."""
    png = str(tmp_path / "full.png")
    render.rasterize(arch_d, png, dpi=60)
    att = render.attachment(png, str(tmp_path / "att.png"), max_px=1400, max_bytes=10)

    assert att["attachable"] is False
    assert "attach cap" in att["why"]
    assert os.path.exists(att["png"]), "the file is still written, and still correct"
    assert png in att["why"], "the refusal has to say where the good copy is"


def test_the_attach_caps_come_from_config(tmp_path, arch_d, monkeypatch):
    """render() must read the knobs, not the module defaults."""
    calls: list = []

    def spy(png, out, max_px, max_bytes):
        calls.append((max_px, max_bytes))
        return {"png": out, "attachable": True}

    monkeypatch.setattr(render, "attachment", spy)
    monkeypatch.setattr(render, "plot_to_pdf",
                        lambda *a, **k: {"pdf": arch_d, "layout": "S3.1"})
    cfg = Config(attach_max_px=640, attach_max_bytes=99)
    out = render.render(object(), str(tmp_path), cfg=cfg, attach=True)

    assert calls == [(640, 99)]
    assert out["attach"]["attachable"] is True


def test_no_attachment_unless_asked(tmp_path, arch_d, monkeypatch):
    monkeypatch.setattr(render, "plot_to_pdf",
                        lambda *a, **k: {"pdf": arch_d, "layout": "S3.1"})
    out = render.render(object(), str(tmp_path), attach=False)
    assert "attach" not in out


# ------------------------------------------------------------------ the model window
def _vp_row(**over) -> dict:
    """The same 1:48 viewport `tests/test_viewport.py` uses, as a harvest row."""
    base = {"5": "2A7", "410": "S3.1", "10": [18.0, 12.0, 0.0],
            "12": [900.0, 450.0, 0.0], "17": [100.0, 50.0, 0.0],
            "40": 4.0, "41": 4.0, "45": 192.0, "69": 2}
    base.update(over)
    return base


def test_a_model_window_becomes_a_paper_window_and_names_its_viewport(monkeypatch):
    monkeypatch.setattr("cadkit.state.harvest_dxf", lambda doc, scratch=None: {
        "VP": [_vp_row(**{"69": 1}), _vp_row()]})

    out = render.resolve_model_window(object(), [952.0, 452.0, 1048.0, 548.0])

    assert out["paper_window"] == [17.0, 11.0, 19.0, 13.0]
    assert out["layout"] == "S3.1", "the covering viewport decides the sheet"
    assert out["through"]["handle"] == "2A7"
    assert out["viewports_harvested"] == 2, "including the pseudo-viewport it then dropped"


def test_an_empty_harvest_is_a_failed_harvest_not_an_empty_drawing(monkeypatch):
    monkeypatch.setattr("cadkit.state.harvest_dxf", lambda doc, scratch=None: {"VP": []})

    with pytest.raises(render.Refused, match="failed harvest"):
        render.resolve_model_window(object(), [0.0, 0.0, 1.0, 1.0])


def test_the_model_window_overrides_the_layout_it_was_given(tmp_path, arch_d, monkeypatch):
    """A paper window from one sheet's viewport is meaningless on another, so the covering
    viewport's layout wins -- and silently plotting the asked-for one would crop the right
    inches of the wrong drawing."""
    monkeypatch.setattr("cadkit.state.harvest_dxf",
                        lambda doc, scratch=None: {"VP": [_vp_row()]})
    seen: dict = {}

    def fake_plot(doc, out_dir, layout=None, **kw):
        seen["layout"] = layout
        return {"pdf": arch_d, "layout": layout or "?"}

    monkeypatch.setattr(render, "plot_to_pdf", fake_plot)
    out = render.render(object(), str(tmp_path),
                        model_window=[952.0, 452.0, 1048.0, 548.0])

    assert seen["layout"] == "S3.1"
    assert out["paper_window"] == [17.0, 11.0, 19.0, 13.0]
    assert out["model_window"] == [952.0, 452.0, 1048.0, 548.0]
    assert out["through"]["handle"] == "2A7"
    assert out["dpi"] == Config().dpi_crop, "a window is a crop, so it gets crop dpi"


def test_both_windows_at_once_is_refused(tmp_path):
    with pytest.raises(render.Refused, match="not both"):
        render.render(object(), str(tmp_path), model_window=[0.0, 0.0, 1.0, 1.0],
                      paper_window=[0.0, 0.0, 1.0, 1.0])


# ------------------------------------------------------------------ the greyscale finding
def _sheet_pdf(tmp_path, name="sheet.pdf", step=120, colour=False):
    """Sparse linework and notes at ARCH D: roughly what a plotted sheet is.

    `step` is the grid pitch in points. Density matters to what this measures, so it is a
    parameter rather than a constant -- see the note in the size test below.
    """
    doc = pymupdf.open()
    page = doc.new_page(width=36 * 72, height=24 * 72)
    ink = (0.9, 0.1, 0.1) if colour else (0, 0, 0)
    for i in range(0, 36 * 72, step):
        page.draw_line(pymupdf.Point(i, 0), pymupdf.Point(i, 24 * 72), color=ink, width=0.4)
    for j in range(0, 24 * 72, step):
        page.draw_line(pymupdf.Point(0, j), pymupdf.Point(36 * 72, j), color=ink, width=0.4)
    for n in range(60):
        page.insert_text(pymupdf.Point(40 + (n % 10) * 240, 60 + (n // 10) * 180),
                         f"NOTE {n}: 2X6 @ 16 O.C.", fontsize=9, color=ink)
    path = str(tmp_path / name)
    doc.save(path)
    doc.close()
    return path


def test_dropping_colour_is_what_makes_the_copy_small(tmp_path):
    """The measured regression and its fix, stated so that it cannot depend on the fixture.

    On a real ARCH D sheet a naive downscale to 1400px came back 351KB against the original's
    328KB -- LARGER, at 42% of the pixels. LANCZOS replaces every crisp edge with a band of
    unique anti-aliased greys, and PNG stored the original as long identical runs. Measured
    across densities, the greyscale copy is 45-62% of the RGB copy of the SAME resize, so
    that comparison is the claim being made here; "smaller than the original" is a property
    of the drawing, which the next test covers separately.
    """
    from PIL import Image

    png = str(tmp_path / "full.png")
    render.rasterize(_sheet_pdf(tmp_path), png, dpi=60)
    att = render.attachment(png, str(tmp_path / "att.png"), max_px=1400)

    assert att["mode"] == "L", "a monochrome plot has no business being sent as RGB"
    with Image.open(png) as im:
        scale = 1400 / max(im.width, im.height)
        rgb = im.resize((round(im.width * scale), round(im.height * scale)), Image.LANCZOS)
    rgb_path = str(tmp_path / "rgb.png")
    rgb.save(rgb_path, optimize=True)

    assert att["bytes"] < os.path.getsize(rgb_path) * 0.8, (
        f"greyscale saved nothing: {att['bytes']} against RGB's {os.path.getsize(rgb_path)}")


def test_the_attachment_is_smaller_than_the_original_on_a_normal_sheet(tmp_path):
    """What the caller actually wants, on sheet-like content.

    Deliberately not asserted for every input: a pathologically periodic original -- a dense
    grid at exactly the pixel pitch -- compresses better than any downscale of it can, and no
    choice of filter changes that. That is what `max_bytes` and `attachable: false` are for,
    rather than a promise this cannot keep.
    """
    png = str(tmp_path / "full.png")
    render.rasterize(_sheet_pdf(tmp_path, step=120), png, dpi=60)
    att = render.attachment(png, str(tmp_path / "att.png"), max_px=1400)

    assert att["bytes"] < att["source_bytes"]
    assert att["source_bytes"] == os.path.getsize(png)


def test_a_render_with_colour_in_it_keeps_its_colour(tmp_path):
    """`is_greyscale` decides exactly rather than assuming every plot is monochrome: a plot
    style that really does keep colour must not be flattened to grey behind the caller."""
    png = str(tmp_path / "colour.png")
    render.rasterize(_sheet_pdf(tmp_path, "colour.pdf", colour=True), png, dpi=40)
    att = render.attachment(png, str(tmp_path / "att.png"), max_px=800)

    assert att["mode"] in ("RGB", "P"), "colour was discarded"


def test_is_greyscale_is_exact_not_a_sample(tmp_path):
    from PIL import Image

    grey = Image.new("RGB", (8, 8), (40, 40, 40))
    assert render.is_greyscale(grey) is True
    #: ONE off-grey pixel is enough. A sampling check would miss it.
    grey.putpixel((7, 7), (40, 41, 40))
    assert render.is_greyscale(grey) is False
    assert render.is_greyscale(Image.new("L", (4, 4), 200)) is True


def test_an_already_small_render_is_still_shrunk_by_dropping_colour(tmp_path):
    """Scale 1.0 is not a reason to send three identical channels."""
    png = str(tmp_path / "small.png")
    render.rasterize(_sheet_pdf(tmp_path, "small.pdf"), png, dpi=10)
    att = render.attachment(png, str(tmp_path / "att.png"), max_px=4000)

    assert att["scale"] == 1.0
    assert att["px"] == att["source_px"]
    assert att["mode"] == "L"
