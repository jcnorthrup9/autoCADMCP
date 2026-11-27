"""Invariant 3, plotted for real: the page size is proved, and the picture comes back.

`tests/test_render.py` builds PDFs with pymupdf and checks the arithmetic. Nothing there
drives `-PLOT`, and `-PLOT` is where the scar is: its paper-size prompt was answered with
`""`, the OS default became Letter after a reinstall, and every 36x24 sheet came back 11x8.5
with the plan missing -- while the plot SUCCEEDED and the PNG appeared. Only a real plot can
show that the fix holds.

Three things are checked here that only exist live:

* the plot really comes back ARCH D, and `assert_page_size` really raises when told to expect
  something else -- the deliberate wrong-paper case, with no need to break the drawing;
* the image really arrives as a second content block, which is the whole point of the tool and
  is invisible to any test that calls the Python function;
* `model_window` really finds a viewport in a real sheet and crops through it, which is the
  one part of `cadkit.viewport` that unit tests cannot reach: they feed it a harvested row,
  and the harvest itself is an AutoLISP round trip through a file.
"""
from __future__ import annotations

import base64
import os

import pytest

from ..stdio import Server


def test_a_full_sheet_render_proves_its_page_size(server, scratch_dwg):
    payload = server.call("cad_render", {"dwg": scratch_dwg, "attach": False})

    assert payload["ok"] is True, payload.get("refused")
    assert payload["asserted"] is True, "a render that did not assert its paper is invariant 3 off"
    w, h = payload["page_size_in"]
    assert sorted([round(w), round(h)]) == [24, 36], f"came back {w} x {h}"
    assert "ARCH" in payload["media"]
    assert os.path.exists(payload["png"])
    assert os.path.exists(payload["pdf"])


def test_the_picture_comes_back_as_an_image_block(server, scratch_dwg):
    """A path is not a confirmation: a model cannot look at `C:\\...\\render_1763.png`."""
    blocks = server.blocks("cad_render", {"dwg": scratch_dwg})

    assert len(blocks) == 2, f"expected a payload and an image, got {[b['type'] for b in blocks]}"
    assert blocks[0]["type"] == "text"
    image = blocks[1]
    assert image["type"] == "image"
    assert image["mimeType"] == "image/png"
    raw = base64.b64decode(image["data"])
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(raw) > 5_000, "an image this small is a blank or failed plot"


def test_the_attached_copy_is_smaller_than_the_file_on_disk(server, scratch_dwg):
    """The copy is downscaled for the wire; the full raster stays on disk, because that is
    what ink is measured on and resampling moves ink."""
    payload = server.call("cad_render", {"dwg": scratch_dwg})
    att = payload["attach"]

    assert att["attachable"] is True
    assert max(att["px"]) <= 1400
    assert att["source_px"][0] > att["px"][0], "a 36in sheet at 60dpi is 2160px wide"
    assert att["png"] != payload["png"]
    assert os.path.getsize(att["png"]) < os.path.getsize(payload["png"])
    assert os.path.exists(payload["png"]), "the measured original must survive"


def test_a_paper_window_crops_and_measures_ink(server, scratch_dwg):
    """Count ink, never bounding boxes: a dimension's box spans its extension lines, a beam
    tag's box is its leader, and a paper-space box is blind to what shows through a viewport."""
    full = server.call("cad_render", {"dwg": scratch_dwg, "attach": False})
    crop = server.call("cad_render", {
        "dwg": scratch_dwg, "paper_window": [0.0, 0.0, 6.0, 4.0],
        "measure_ink": True, "attach": False})

    assert crop["ok"] is True
    assert crop["paper_window"] == [0.0, 0.0, 6.0, 4.0]
    assert "ink_pct" in crop and "clear" in crop
    assert 0.0 <= crop["ink_pct"] <= 100.0
    assert crop["pixels"] < full["pixels"] if "pixels" in full else True
    assert crop["dpi"] == 150, "a window is a crop, so it gets crop dpi, not full-sheet dpi"


def test_every_render_gets_its_own_filename(server, scratch_dwg):
    """A guard once checked that `bandchk.png` EXISTED, so once plotting began failing it
    measured the previous run's picture, and three different bands returned byte-identical
    ink before anyone noticed."""
    first = server.call("cad_render", {"dwg": scratch_dwg, "attach": False})
    second = server.call("cad_render", {"dwg": scratch_dwg, "attach": False})

    assert first["png"] != second["png"]
    assert first["pdf"] != second["pdf"]
    assert os.path.exists(first["png"]) and os.path.exists(second["png"])


def test_the_wrong_paper_is_caught_even_though_the_plot_succeeds(job, scratch_dwg):
    """The scar itself. Told to expect Letter, a real ARCH D plot must REFUSE -- and the
    refusal has to say that the plot succeeded, because that is what made the original bug
    survive for days: the file existed and nothing looked wrong."""
    with Server(job=job, env={"CADKIT_SHEET_W": "8.5", "CADKIT_SHEET_H": "11"}) as server:
        payload = server.call("cad_render", {"dwg": scratch_dwg, "attach": False})

    assert payload["ok"] is False
    refused = payload["refused"]
    assert "SUCCEEDED" in refused, f"the refusal must name the trap: {refused}"
    assert "8.50" in refused and "11.00" in refused
    assert payload.get("attach") is None, "nothing to look at when the paper is wrong"


def test_a_model_window_crops_through_a_real_viewport(server, scratch_dwg):
    """The `render_m.py` port, against a harvest that really came from AutoLISP.

    The window is derived from the viewport the harvest reports, rather than guessed: a
    hardcoded model window would only be a test of this one drawing's plan position.
    """
    #: Ask the server where the viewport looks, then crop the middle of it. A snippet cannot
    #: `import`, so `viewport` is in the injected namespace -- which is the whole reason it is
    #: there: you have to know what a viewport covers before you can name a window it covers.
    bounds = server.call("cad_query", {"dwg": scratch_dwg, "code": (
        "out.expect('view')\n"
        "rows = state.harvest_dxf(doc)['VP']\n"
        "out.note('harvested %d viewport rows' % len(rows))\n"
        "for v in viewport.views(rows):\n"
        "    b = v.model_bounds\n"
        "    out.add('view', layout=v.layout, handle=v.handle,\n"
        "            x0=b[0], y0=b[1], x1=b[2], y1=b[3])\n")})
    if not bounds["rows"]:
        pytest.skip(f"no usable viewport in this drawing: {bounds.get('refused')}")

    view = bounds["rows"][0]
    cx = (view["x0"] + view["x1"]) / 2
    cy = (view["y0"] + view["y1"]) / 2
    span = min(view["x1"] - view["x0"], view["y1"] - view["y0"]) / 8.0
    window = [cx - span, cy - span, cx + span, cy + span]

    payload = server.call("cad_render", {
        "dwg": scratch_dwg, "model_window": window, "measure_ink": True, "attach": False})

    assert payload["ok"] is True, payload.get("refused")
    assert payload["model_window"] == pytest.approx(window)
    assert payload["through"]["handle"], "the reply must name the viewport it went through"
    assert payload["layout"] == payload["through"]["layout"], (
        "the covering viewport decides the sheet; plotting another would crop the right "
        "inches of the wrong drawing")
    #: The paper window it computed has to land ON the sheet.
    px0, py0, px1, py1 = payload["paper_window"]
    assert 0 <= px0 < px1 <= 36.01 and 0 <= py0 < py1 <= 24.01, payload["paper_window"]


def test_both_windows_at_once_is_refused(server, scratch_dwg):
    payload = server.call("cad_render", {
        "dwg": scratch_dwg, "model_window": [0, 0, 10, 10],
        "paper_window": [0, 0, 6, 4], "attach": False})

    assert payload["ok"] is False
    assert "not both" in payload["refused"]


def test_a_model_window_nothing_covers_names_the_closest(server, scratch_dwg):
    payload = server.call("cad_render", {
        "dwg": scratch_dwg, "model_window": [1e7, 1e7, 1e7 + 10, 1e7 + 10], "attach": False})

    assert payload["ok"] is False
    assert "no viewport" in payload["refused"].casefold()
    assert "short by" in payload["refused"], "the margin is the thing you need"
