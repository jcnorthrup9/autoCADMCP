"""cad_compare: the overlay, its regions, and the proof behind a 0.

The core is tested on PDFs drawn here with pymupdf, where where every change is known to the
pixel. The workspace mode runs a fake console (as in test_headless_render) whose drawings are
JSON: each has layouts, its own `marks` (rectangles, sheet inches) and `xrefs`, whose marks
are drawn only inside the host's `clip` -- a stand-in for the viewport that shows part of a
plan on one sheet and another part on the next. That is what a side-effect check is about.
"""
from __future__ import annotations

import json
import os
import sys
import textwrap

import pytest

from cadkit import compare, headless, workspace
from cadkit.headless import file_hash
from cadkit.results import Refused
from cadmcp import headless as hl
from cadmcp import server as srv


# ---- PDFs drawn here -------------------------------------------------------------------------

def sheet(path, marks=(), circles=(), size=(36, 24), title="", lines=True):
    """A sheet with a grid of lines (so it is not blank) plus rectangles and circles, all in
    sheet inches from the bottom-left. `title` only changes the file's bytes."""
    import pymupdf

    w, h = size
    doc = pymupdf.open()
    pg = doc.new_page(width=w * 72, height=h * 72)
    if lines:
        for i in range(12):
            pg.draw_line((72 + i * 150, 72), (72 + i * 150, (h - 4) * 72), width=1)
    for x0, y0, x1, y1 in marks:
        pg.draw_rect(pymupdf.Rect(x0 * 72, (h - y1) * 72, x1 * 72, (h - y0) * 72), width=2)
    for cx, cy, r in circles:
        pg.draw_circle((cx * 72, (h - cy) * 72), r * 72, width=2)
    doc.set_metadata({"title": title or os.path.basename(str(path))})
    doc.save(str(path))
    return str(path)


def run(tmp_path, a, b, **kw):
    return compare.compare(a, b, str(tmp_path / "out"), **kw)


def inside(inner, outer, slack=0.0):
    return (inner[0] >= outer[0] - slack and inner[1] >= outer[1] - slack
            and inner[2] <= outer[2] + slack and inner[3] <= outer[3] + slack)


def test_a_render_compared_with_itself_is_zero_and_says_that_proves_nothing(tmp_path):
    a = sheet(tmp_path / "a.pdf")
    out = run(tmp_path, a, a)
    assert out["count"] == 0 and out["changed_px"] == 0
    assert not out["zero_is_meaningful"]
    assert any(f.startswith("SAME FILE") for f in out["flags"])


def test_two_renders_of_the_same_sheet_are_a_meaningful_zero(tmp_path):
    a = sheet(tmp_path / "a.pdf", title="one")
    b = sheet(tmp_path / "b.pdf", title="two")
    assert file_hash(a) != file_hash(b)
    out = run(tmp_path, a, b)
    assert out["count"] == 0 and out["zero_is_meaningful"] and out["flags"] == []
    assert out["verdict"].startswith("NO CHANGES")
    assert out["ink_pct"]["before"] > compare.BLANK_INK_PCT


def test_byte_identical_copies_are_flagged(tmp_path):
    a = sheet(tmp_path / "a.pdf")
    b = tmp_path / "b.pdf"
    b.write_bytes(open(a, "rb").read())
    out = run(tmp_path, a, str(b))
    assert any(f.startswith("IDENTICAL BYTES") for f in out["flags"])
    assert not out["zero_is_meaningful"]


def test_blank_pages_make_zero_meaningless(tmp_path):
    a = sheet(tmp_path / "a.pdf", lines=False, title="1")
    b = sheet(tmp_path / "b.pdf", lines=False, title="2")
    out = run(tmp_path, a, b)
    assert out["count"] == 0 and not out["zero_is_meaningful"]
    assert any(f.startswith("BLANK BEFORE") for f in out["flags"])
    assert "PROVES NOTHING" in out["verdict"]


def test_an_added_circle_is_one_added_region_where_it_was_drawn(tmp_path):
    a = sheet(tmp_path / "a.pdf")
    b = sheet(tmp_path / "b.pdf", circles=[(18, 12, 2)])
    out = run(tmp_path, a, b)
    assert out["count"] == 1
    r = out["regions"][0]
    assert r["kind"] == "added" and r["removed_px"] == 0
    # The circle's box is 16..20 x 10..14; a region is whole cells, so up to one cell more.
    assert inside([16.05, 10.05, 19.95, 13.95], r["paper_window"])
    assert inside(r["paper_window"], [16, 10, 20, 14], slack=compare.CELL_IN + 0.02)
    assert all(isinstance(v, float) for v in r["paper_window"])
    json.dumps(out)


def test_swapped_order_makes_the_same_region_removed(tmp_path):
    a = sheet(tmp_path / "a.pdf")
    b = sheet(tmp_path / "b.pdf", circles=[(18, 12, 2)])
    out = run(tmp_path, b, a)
    assert [r["kind"] for r in out["regions"]] == ["removed"]


def test_a_moved_mark_is_one_changed_region(tmp_path):
    a = sheet(tmp_path / "a.pdf", marks=[(10, 5, 10.3, 5.3)])
    b = sheet(tmp_path / "b.pdf", marks=[(10.1, 5, 10.4, 5.3)])
    out = run(tmp_path, a, b)
    assert out["count"] == 1 and out["regions"][0]["kind"] == "changed"


def test_regions_are_numbered_in_reading_order(tmp_path):
    a = sheet(tmp_path / "a.pdf")
    # Bottom-left first in the drawing, but the top one must be region 1.
    b = sheet(tmp_path / "b.pdf", marks=[(2, 2, 3, 3), (30, 20, 31, 21)])
    out = run(tmp_path, a, b)
    assert out["count"] == 2
    assert out["regions"][0]["paper_window"][1] > 19
    assert [r["n"] for r in out["regions"]] == [1, 2]


def test_a_speck_is_discarded_and_counted(tmp_path):
    import pymupdf

    a = sheet(tmp_path / "a.pdf")
    b = sheet(tmp_path / "b.pdf")
    doc = pymupdf.open(b)
    doc[0].draw_rect(pymupdf.Rect(800, 800, 800.6, 800.6), color=(0, 0, 0), fill=(0, 0, 0),
                     width=0)
    doc.save(str(tmp_path / "b2.pdf"))
    out = run(tmp_path, a, str(tmp_path / "b2.pdf"))
    assert out["count"] == 0
    assert out["noise_discarded"]["groups"] == 1 and 0 < out["noise_discarded"]["px"] < compare.MIN_PX
    assert "1 group" in out["verdict"]


def test_a_paper_window_reports_sheet_coordinates(tmp_path):
    a = sheet(tmp_path / "a.pdf")
    b = sheet(tmp_path / "b.pdf", circles=[(18, 12, 2)])
    out = run(tmp_path, a, b, paper_window=[15, 9, 21, 15], dpi=300)
    r = out["regions"][0]
    assert inside([16.05, 10.05, 19.95, 13.95], r["paper_window"])
    assert out["paper_window"] == [15, 9, 21, 15]


def test_a_window_off_the_sheet_is_refused(tmp_path):
    a = sheet(tmp_path / "a.pdf")
    with pytest.raises(Refused, match="not inside"):
        run(tmp_path, a, a, paper_window=[30, 20, 40, 30])


def test_different_paper_is_refused(tmp_path):
    a = sheet(tmp_path / "a.pdf")
    b = sheet(tmp_path / "b.pdf", size=(11, 8.5))
    with pytest.raises(Refused, match="different paper"):
        run(tmp_path, a, b)


def test_a_missing_pdf_is_refused(tmp_path):
    with pytest.raises(Refused, match="no such PDF"):
        run(tmp_path, str(tmp_path / "a.pdf"), str(tmp_path / "b.pdf"))


def test_the_outputs_are_written_and_the_title_cannot_break_the_viewer(tmp_path):
    a = sheet(tmp_path / "a.pdf")
    b = sheet(tmp_path / "b.pdf", circles=[(18, 12, 2)])
    out = run(tmp_path, a, b, title="</script><b>A3.1")
    for k in ("overlay_pdf", "html"):
        assert os.path.isfile(out[k]) and os.path.dirname(out[k]) == str(tmp_path / "out")
    html = open(out["html"], encoding="utf-8").read()
    assert html.count("</script>") == 1          # the template's own
    assert "/*DATA*/null" not in html
    assert compare.page_size_in(out["overlay_pdf"]) == pytest.approx((36, 24), abs=0.02)


def test_a_hairline_change_survives_the_downscale_to_the_sent_copy(tmp_path):
    """A 36x24 sheet at 200 dpi goes out at ~1400 px; a one-pixel line would average away."""
    import numpy as np
    from PIL import Image

    a = sheet(tmp_path / "a.pdf", title="1")
    import pymupdf
    doc = pymupdf.open(sheet(tmp_path / "b.pdf", title="2"))
    doc[0].draw_line((20 * 72, 6 * 72), (26 * 72, 6 * 72), width=0.3)
    doc.save(str(tmp_path / "b2.pdf"))
    out = run(tmp_path, a, str(tmp_path / "b2.pdf"), html=False, overlay_pdf=False)
    assert out["count"] == 1 and out["attach"]["attachable"]
    assert max(out["attach"]["px"]) <= 1400
    im = np.asarray(Image.open(out["attach"]["png"]).convert("RGB")).astype(int)
    blue = (im[..., 2] > 180) & (im[..., 0] < 80) & (im[..., 1] < 140)
    assert blue.sum() > 100


# ---- workspace mode: a fake console ----------------------------------------------------------

FAKE = textwrap.dedent(r'''
    import json, os, re, sys
    a = sys.argv[1:]
    dwg, scr = a[a.index("/i") + 1], a[a.index("/s") + 1]
    text = open(scr, encoding="mbcs").read()
    vars_ = {}
    for m in re.finditer(r'^\(setq (ck\w+:\w+) (\(strcat ck\w+:\w+ )?"((?:[^"\\]|\\.)*)"',
                         text, re.M):
        piece = re.sub(r"\\(.)", r"\1", m.group(3))
        vars_[m.group(1)] = (vars_.get(m.group(1), "") if m.group(2) else "") + piece
    log = open(vars_["ckd:logp"], "w") if "ckd:logp" in vars_ else None
    d = json.load(open(dwg, encoding="utf-8"))
    out = []
    if '"XREF|"' in text:
        for x in d.get("xrefs", []):
            out.append("XREF|%s|4|%s" % (x["name"], x["path"]))
    if "ACAD_LAYOUT" in text:
        for l in d["layouts"]:
            out.append("LAYOUT|%s|%d|DWG To PDF.pc3|ARCH_D" % (l["name"], l["tab"]))
    if "_.-EXPORT" in text:
        import pymupdf
        doc = pymupdf.open()
        pg = doc.new_page(width=36 * 72, height=24 * 72)
        def rect(r):
            x0, y0, x1, y1 = r
            pg.draw_rect(pymupdf.Rect(x0 * 72, (24 - y1) * 72, x1 * 72, (24 - y0) * 72), width=2)
        for r in d.get("marks", []):
            rect(r)
        for x in d.get("xrefs", []):
            p = os.path.join(os.path.dirname(dwg), x["path"])
            if os.path.isfile(p):
                cx0, cy0, cx1, cy1 = x["clip"]
                for r in json.load(open(p, encoding="utf-8")).get("marks", []):
                    if r[0] >= cx0 and r[1] >= cy0 and r[2] <= cx1 and r[3] <= cy1:
                        rect(r)
        doc.save(vars_["ckr:pdf"])
        out.append("EXPORT|done")
    if log:
        log.write("".join(ln + "\n" for ln in out))
        log.close()
    sys.stdout.buffer.write("Command: done\n".encode("utf-16-le"))
''')

GRID = [[1 + i * 2.5, 2, 1.5 + i * 2.5, 22] for i in range(12)]   # ink, so no sheet is blank
LAYOUTS = [{"name": "Model", "tab": 0}, {"name": "Sheet", "tab": 1}]
PLAN = {"layouts": [LAYOUTS[0]], "marks": [[5, 5, 6, 6], [25, 5, 26, 6]]}   # Model only
XREF_LEFT = {"name": "PLAN", "path": "xref\\PLAN.dwg", "clip": [0, 0, 18, 24]}
XREF_RIGHT = {"name": "PLAN", "path": "xref\\PLAN.dwg", "clip": [18, 0, 36, 24]}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    path = tmp_path / "fake_acc.py"
    path.write_text(FAKE, encoding="utf-8")
    exe = [sys.executable, str(path)]
    real_run = headless.run

    def patched(*a, **k):
        return real_run(*a, **{**k, "exe": exe})
    monkeypatch.setattr(headless, "run", patched)
    monkeypatch.setattr(workspace, "run", patched)


def put(p, d):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d), encoding="utf-8")
    return str(p)


@pytest.fixture
def job(tmp_path, fake):
    """A3 (the target) and B2 show opposite halves of the same plan; C1 xrefs nothing."""
    root = tmp_path / "job"
    (root / "cadkit.toml").parent.mkdir(parents=True, exist_ok=True)
    (root / "cadkit.toml").write_text("")
    j = {"root": root,
         "plan": put(root / "cad" / "xref" / "PLAN.dwg", PLAN),
         "a": put(root / "cad" / "A3.dwg", {"layouts": LAYOUTS, "marks": GRID,
                                            "xrefs": [XREF_LEFT]}),
         "b": put(root / "cad" / "B2.dwg", {"layouts": LAYOUTS, "marks": GRID,
                                            "xrefs": [XREF_RIGHT]}),
         "c": put(root / "cad" / "C1.dwg", {"layouts": LAYOUTS, "marks": GRID})}
    j["sess"] = srv.Session(job=str(root))
    ws, _, _, _ = hl.resolve_target(j["sess"], j["a"], None)
    j["ws"] = ws
    return j


def edit_plan(j, mark):
    """What a headless cad_modify of the plan's canonical copy would leave behind."""
    e = j["ws"].entry_for_origin(j["plan"])
    d = dict(PLAN, marks=PLAN["marks"] + [mark])
    put(__import__("pathlib").Path(j["ws"].path(e)), d)


def by_sheet(out):
    return {os.path.basename(r["sheet"]): r for r in out["compares"]}


def test_nothing_edited_is_a_control_and_every_sheet_is_zero(job):
    out = srv.cad_compare(job["sess"], workspace=job["ws"].root, sheets=[job["a"], job["b"]])
    assert out["ok"], out
    assert all(r["count"] == 0 and r["zero_is_meaningful"] for r in out["compares"])
    assert any(f.startswith("NOTHING IS EDITED") for f in out["flags"])
    assert out["side_effects_clear"] is True


def test_an_edit_shows_on_the_target_and_not_on_a_sheet_that_does_not_see_it(job):
    edit_plan(job, [8, 8, 9, 9])                       # in the left half: A3 only
    out = srv.cad_compare(job["sess"], workspace=job["ws"].root,
                          sheets=[job["a"], job["b"], job["c"]])
    assert out["ok"], out
    s = by_sheet(out)
    assert s["A3.dwg"]["role"] == "target" and s["A3.dwg"]["count"] == 1
    assert inside([8, 8, 9, 9], s["A3.dwg"]["regions"][0]["paper_window"])
    assert s["B2.dwg"]["role"] == "side_effect" and s["B2.dwg"]["count"] == 0
    assert s["B2.dwg"]["loads_edited"] == [os.path.join("cad", "xref", "PLAN.dwg")]
    assert s["C1.dwg"]["count"] == 0
    assert any("loads none of the edited files" in f for f in s["C1.dwg"]["flags"])
    assert out["side_effects_clear"] is True
    assert out["edited"] == [os.path.join("cad", "xref", "PLAN.dwg")]


def test_an_edit_another_sheet_shows_is_a_side_effect(job):
    edit_plan(job, [30, 8, 31, 9])                     # in the right half: B2 sees it
    out = srv.cad_compare(job["sess"], workspace=job["ws"].root, sheets=[job["a"], job["b"]])
    s = by_sheet(out)
    assert s["B2.dwg"]["count"] == 1
    assert out["side_effects_clear"] is False
    assert any("SIDE EFFECT" in f for f in out["flags"])
    assert any("the edit does not show" in f for f in s["A3.dwg"]["flags"])


def test_the_job_is_untouched_and_the_baseline_is_thrown_away(job):
    edit_plan(job, [8, 8, 9, 9])
    hashes = {k: file_hash(job[k]) for k in ("a", "b", "c", "plan")}
    listing = sorted(os.listdir(job["root"] / "cad"))
    out = srv.cad_compare(job["sess"], workspace=job["ws"].root)   # default: the targets
    assert [os.path.basename(r["sheet"]) for r in out["compares"]] == ["A3.dwg"]
    assert {k: file_hash(job[k]) for k in hashes} == hashes
    assert sorted(os.listdir(job["root"] / "cad")) == listing
    assert not [n for n in os.listdir(job["ws"].root) if n.startswith("_baseline")]
    r = out["compares"][0]
    for k in ("before", "after", "overlay_pdf", "html"):
        assert r[k].startswith(out["out_dir"]) and os.path.isfile(r[k])


def test_an_edit_already_promoted_is_refused(job):
    edit_plan(job, [8, 8, 9, 9])
    put(__import__("pathlib").Path(job["plan"]), dict(PLAN, marks=PLAN["marks"] + [[8, 8, 9, 9]]))
    out = srv.cad_compare(job["sess"], workspace=job["ws"].root)
    assert not out["ok"] and "originals have changed" in out["refused"]


def test_pdfs_and_workspace_together_are_refused(job):
    out = srv.cad_compare(job["sess"], before="a.pdf", after="b.pdf", workspace=job["ws"].root)
    assert not out["ok"] and "not both" in out["refused"]
    out = srv.cad_compare(job["sess"], before="a.pdf")
    assert not out["ok"] and "needs before= and after=" in out["refused"]
    out = srv.cad_compare(job["sess"], before="a.pdf", after="b.pdf", sheets=["x"])
    assert not out["ok"] and "for workspace=" in out["refused"]


def test_two_pdfs_from_outside_scratch_write_into_scratch_not_beside_them(job, tmp_path):
    a = sheet(tmp_path / "a.pdf", title="1")
    b = sheet(tmp_path / "b.pdf", circles=[(18, 12, 2)], title="2")
    out = srv.cad_compare(job["sess"], before=a, after=b)
    assert out["ok"] and out["count"] == 1
    assert out["html"].startswith(os.path.join(job["sess"].paths.scratch, "_compare"))


def test_an_edited_xref_with_only_model_is_skipped_not_refused(job):
    """Default sheets are the targets; an xref staged as a target has no sheet of its own."""
    hl.resolve_target(job["sess"], job["plan"], job["ws"].root)
    out = srv.cad_compare(job["sess"], workspace=job["ws"].root)
    assert out["ok"], out
    assert [os.path.basename(r["sheet"]) for r in out["compares"]] == ["A3.dwg"]
    assert any("PLAN.dwg: no plotted layout" in f for f in out["flags"])


def test_nothing_comparable_is_refused(job):
    put(__import__("pathlib").Path(job["c"]), {"layouts": [LAYOUTS[0]], "marks": GRID})
    out = srv.cad_compare(job["sess"], workspace=job["ws"].root, sheets=[job["c"]])
    assert not out["ok"] and "nothing was compared" in out["refused"]


# ---- the viewer's built-in pdf.js ------------------------------------------------------------

def _literal(html, start, end):
    """The JS literal between `start` and `end`, decoded: our escapes are all valid JSON."""
    i = html.index(start) + len(start)
    return json.loads(html[i:html.index(end, i)])


def test_the_viewer_carries_pdfjs_so_picking_pdfs_works_offline(tmp_path):
    a = sheet(tmp_path / "a.pdf")
    b = sheet(tmp_path / "b.pdf", circles=[(18, 12, 2)])
    html = open(run(tmp_path, a, b)["html"], encoding="utf-8").read()
    src = _literal(html, "const PDFJS_SRC = ", ";\nlet pdfjs")
    assert src == compare.pdfjs_source()            # byte-for-byte, after the escaping
    assert html.count("</script>") == 1 and "<!--" not in html
    data = _literal(html, "let D = ", ";\n")
    assert data["verdict"] == "1 CHANGED REGION(S)" and data["names"] == ["a.pdf", "b.pdf"]
    assert data["kinds"] == ["added"]


def test_the_standalone_viewer_opens_at_the_picker_with_pdfjs(tmp_path):
    html = open(compare.standalone(str(tmp_path / "Sheet compare.html")), encoding="utf-8").read()
    assert "let D = null;" in html
    assert _literal(html, "const PDFJS_SRC = ", ";\nlet pdfjs")["version"] == compare.PDFJS_VERSION


def test_the_vendored_pdfjs_matches_its_recorded_checksums():
    """A CRLF checkout or a hand edit would change the bytes the README vouches for."""
    import hashlib
    import re
    from importlib.resources import files

    d = files("cadkit").joinpath(compare.PDFJS_DIR)
    readme = d.joinpath("README.md").read_text(encoding="utf-8")
    assert f"**{compare.PDFJS_VERSION}**" in readme
    for name in ("pdf.min.mjs", "pdf.worker.min.mjs"):
        want = re.search(rf"`{re.escape(name)}` \| [^|]+\| ([0-9a-f]{{64}})", readme).group(1)
        assert hashlib.sha256(d.joinpath(name).read_bytes()).hexdigest() == want, name


def test_the_viewer_never_starts_a_web_worker():
    """Opened from disk (file://), Chrome never starts a worker and pdf.js waits forever: the
    Compare button did nothing. pdf.js runs on the page through globalThis.pdfjsWorker."""
    from importlib.resources import files

    html = files("cadkit").joinpath(compare.TEMPLATE).read_text(encoding="utf-8")
    assert "new Worker(" not in html and "workerPort" not in html
    assert "globalThis.pdfjsWorker" in html


def test_the_viewer_draws_glyphs_itself_so_a_sheet_compares_clean_against_itself():
    """With browser fonts (FontFace), pdf.js rendered one sheet of a real set differently the
    second time in a session: 3 regions comparing a page with itself. Glyphs as paths: 0."""
    from importlib.resources import files

    html = files("cadkit").joinpath(compare.TEMPLATE).read_text(encoding="utf-8")
    opens = [ln for ln in html.splitlines() if "getDocument(" in ln and "const " in ln]
    assert opens and all("disableFontFace: true" in ln for ln in opens)
