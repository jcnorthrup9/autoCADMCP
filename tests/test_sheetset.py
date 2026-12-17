"""cadkit.sheetset without AutoCAD: the Dropbox fence, frames, sheet names, images, scripts.

The real-console run (Earlham / Sultan, 2026-12-07: 11 sheets in ~8 s of console time, 26
images laid in, the source byte-identical after) is recorded in docs/headless/HANDOFF.md.
"""
from __future__ import annotations

import os

import pytest

from cadkit import headless, sheetset
from cadkit.results import Refused
from cadkit.sheetset import Frame, Image, Probe, Viewport


# ------------------------------------------------------------------ the Dropbox fence
@pytest.mark.parametrize("path", [
    r"C:\Users\bletch\Hervedaridan Dropbox\HD STUDIO\x.dwg",
    r"C:\Users\someone\Dropbox\job",
    "D:/DROPBOX (Office)/a.dwg",
])
def test_dropbox_paths_are_forbidden(path):
    assert sheetset.forbidden(path)
    with pytest.raises(Refused, match="Dropbox"):
        sheetset.guard("the drawing", path)


def test_ordinary_paths_pass():
    assert not sheetset.forbidden(r"C:\Users\bletch\OneDrive\Employment\01-HerveDaridan\EARLHAM\x.dwg")


def test_plot_set_refuses_a_dropbox_source_before_running_anything(tmp_path):
    src = r"C:\Users\x\Hervedaridan Dropbox\a.dwg"
    with pytest.raises(Refused, match="Dropbox"):
        sheetset.plot_set(src, str(tmp_path), work_dir=str(tmp_path / "w"))


def test_plot_set_refuses_a_dropbox_image_root(tmp_path):
    dwg = tmp_path / "a.dwg"
    dwg.write_bytes(b"x")
    with pytest.raises(Refused, match="image search folder"):
        sheetset.plot_set(str(dwg), str(tmp_path / "out"), work_dir=str(tmp_path / "w"),
                          image_roots=[r"C:\Users\x\Dropbox\renders"])


def test_image_search_skips_dropbox_and_scratch_folders(tmp_path):
    from PIL import Image as PImage
    for sub in ("Some Dropbox", "_working", "JohnExport"):
        (tmp_path / sub).mkdir()
        PImage.new("RGB", (4, 4)).save(tmp_path / sub / "pic.png")
    path, cands = sheetset.find_image("pic", [str(tmp_path)])
    assert path is None and cands == []


# ------------------------------------------------------------------ the probe log
LOG = "\n".join([
    "LAYOUT|Model|0||",
    "LAYOUT|SET (DEC7)|1|DesignJet.pc3|ARCH_expand_D",
    "LAY|viewport|0|0|0",
    "LAY|1|0|0|1",
    "LAY|frozen-one|0|1|1",
    # two frames, the lower one listed first, plus a duplicate and a small rectangle
    "FRAME|SET (DEC7)|-205.7|-30.7|-169.67|-6.68",
    "FRAME|SET (DEC7)|-205.7|-1.1|-169.67|22.92",
    "FRAME|SET (DEC7)|-205.69|-1.1|-169.66|22.92",
    "FRAME|SET (DEC7)|0|0|10|5",
    "TXT|SET (DEC7)|-172|0.5|0.5|A-0.0",
    "TXT|SET (DEC7)|-200|0.5|0.1|A-9.9",
    r"TXT|SET (DEC7)|-172|-29|0.5|{\fArial|b1;A-1.1}",
    "TXT|SET (DEC7)|-190|5|0.1|NOTES | with a bar",
    "VPT|SET (DEC7)|-190|-20|10|8|0|0|96|1000|2000|0|7",
    "IMG|SET (DEC7)|1|-200|2|0.01|0|0|0.01|400|300|0|cover photo",
    "IMG|SET (DEC7)|1|-195|2|0.01|0|0|0.01|400|300|1|clipped",
    "CLIP|0|-0.5|-0.5",
    "CLIP|1|199.5|149.5",
    "IMG|Model|1|1000|2000|0.1|0|0|0.1|1000|800|0|model pic",
    "IMG|Model|frozen-one|1000|2000|0.1|0|0|0.1|1000|800|0|hidden pic",
])


def test_parse_probe_reads_every_record():
    p = sheetset.parse_probe(LOG)
    assert [l["name"] for l in p.layouts] == ["Model", "SET (DEC7)"]
    assert len(p.frames) == 4 and len(p.viewports) == 1 and len(p.images) == 4
    assert p.texts[-1][4] == "NOTES | with a bar"          # a bar in the text survives
    assert p.images[1].boundary == [(-0.5, -0.5), (199.5, 149.5)]
    assert p.layers["frozen-one"]["frozen"] and not p.layers["1"]["frozen"]


def test_frames_sorted_top_down_deduped_and_named():
    p = sheetset.parse_probe(LOG)
    frames, flags = sheetset.pick_frames(p, "SET (DEC7)", 36.0, 24.0)
    assert [f.sheet for f in frames] == ["A-0.0", "A-1.1"]   # biggest sheet number wins
    assert not flags


def test_frame_without_a_number_is_named_and_flagged():
    p = Probe([], [Frame("L", 0, 0, 36, 24)], [], [], [], {})
    frames, flags = sheetset.pick_frames(p, "L", 36.0, 24.0)
    assert frames[0].sheet == "SHEET 01" and "no sheet number" in flags[0]


def test_window_is_exactly_sheet_size_around_the_frame():
    f = Frame("L", -205.7, -1.1, -169.67, 22.92)
    x0, y0, x1, y1 = f.window(36.0, 24.0)
    assert x1 - x0 == pytest.approx(36.0) and y1 - y0 == pytest.approx(24.0)
    assert (x0 + x1) / 2 == pytest.approx((f.x0 + f.x1) / 2)


# ------------------------------------------------------------------ images
def test_unclipped_image_covers_its_whole_pixel_size():
    img = Image("L", "1", 10, 20, 0.01, 0, 0, 0.01, 400, 300, 0, "a")
    assert img.pixel_box() == (0, 0, 400, 300)
    assert img.world_box() == pytest.approx((10, 20, 14, 23))


def test_clip_boundary_counts_rows_from_the_top():
    # the top-left quarter of a 400x300 image
    img = Image("L", "1", 0, 0, 1, 0, 0, 1, 400, 300, 1, "a", [(-0.5, -0.5), (199.5, 149.5)])
    assert img.pixel_box() == pytest.approx((0, 150, 200, 300))


def test_placements_paper_and_model_space_and_hidden_layers():
    p = sheetset.parse_probe(LOG)
    frames, _ = sheetset.pick_frames(p, "SET (DEC7)", 36.0, 24.0)
    top, lower = frames
    names = [it["image"].name for it in sheetset.placements(p, "SET (DEC7)", top)]
    assert names == ["cover photo", "clipped"]
    low = sheetset.placements(p, "SET (DEC7)", lower)
    assert [it["image"].name for it in low] == ["model pic"]     # the frozen one is skipped
    it = low[0]
    # an 8"-high viewport showing 96 model units is 1:12, centred on model (1000, 2000): the
    # image's corner lands at the vp centre, and it is cropped to the viewport's top-right
    # quarter (10 x 8 paper inches, so 5 x 4 shown)
    assert it["paper"] == pytest.approx((-190, -20, -185, -16))
    s = 8 / 96
    assert it["pixels"] == pytest.approx((0, 0, 5 / s / 0.1, 4 / s / 0.1))


def test_viewport_to_paper_uses_target_and_view_centre():
    vp = Viewport("L", 5, 5, 10, 8, 10, 0, 96, 100, 0, 0, 2)
    assert vp.to_paper(110, 0) == pytest.approx((5, 5))
    assert vp.scale == pytest.approx(8 / 96)               # 8" of paper shows 96 units: 1:12
    assert vp.to_paper(110 + 12, 0) == pytest.approx((6, 5))


def test_find_image_settles_duplicates_by_pixel_size(tmp_path):
    from PIL import Image as PImage
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    PImage.new("RGB", (10, 10)).save(tmp_path / "a" / "pic.png")
    PImage.new("RGB", (20, 10)).save(tmp_path / "b" / "PIC.jpg")
    path, cands = sheetset.find_image("pic", [str(tmp_path)], 20, 10)
    assert len(cands) == 2 and path.endswith(os.path.join("b", "PIC.jpg"))


def test_lay_images_puts_the_crop_under_the_page(tmp_path):
    import pymupdf
    from PIL import Image as PImage
    src = tmp_path / "p.png"
    PImage.new("RGB", (400, 300), (255, 0, 0)).save(src)
    doc = pymupdf.open()
    page = doc.new_page(width=36 * 72, height=24 * 72)
    img = Image("L", "1", 1, 1, 0.01, 0, 0, 0.01, 400, 300, 0, "p")
    n = sheetset.lay_images(page, (0, 0, 36, 24), [{"image": img, "paper": img.world_box(),
                                                     "pixels": img.pixel_box()}], {"p": str(src)}, 24.0)
    assert n == 1
    (info,) = page.get_image_info()
    # 1" from the left, and (24 - 4) = 20" from the top in PDF space
    assert info["bbox"][0] == pytest.approx(72, abs=0.5)
    assert info["bbox"][1] == pytest.approx(20 * 72, abs=0.5)


# ------------------------------------------------------------------ scripts
def test_every_script_line_fits_the_console():
    frames = [Frame("SET (DEC7)", -205.7, -1.1, -169.67, 22.92)]
    pdf = "C:/Users/bletch/OneDrive/Employment/01-HerveDaridan/EARLHAM/DECEMBER/JohnExport/_working/sheetset/pages_20261207_150000/01 A-0.0.pdf"
    lines = sheetset.probe_lisp("viewport") + sheetset.plot_lines(
        "SET (DEC7)", frames, [pdf], device="DWG To PDF.pc3", media=sheetset.MEDIA[(36.0, 24.0)],
        ctb="monochrome.ctb", sheet_w=36.0, sheet_h=24.0)
    text = headless.build_script(lines)          # refuses any line over MAX_LINE
    assert '"_W"' in text and '"1:1"' in text and "monochrome.ctb" in text
    assert '"_N" "_Y")' in text                   # never saves the page setup
    assert "QSAVE" not in text and "_.SAVE" not in text
