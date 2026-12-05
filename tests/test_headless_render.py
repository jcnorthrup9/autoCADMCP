"""cad_render(backend="headless") without AutoCAD.

A fake console stands in for accoreconsole. Its "drawing" is JSON naming the layouts (with the
paper each one exports on) and the viewports. It answers the three things a render asks:

* the layout listing (`ACAD_LAYOUT` in the script)  -> `LAYOUT|...` log lines;
* the viewport listing (`VIEWPORT` in the script)   -> `VP code=value` log lines;
* `-EXPORT` of `ckr:lay` to `ckr:pdf`               -> a real PDF of that layout's paper.

A layout whose `export` is false writes no PDF, the way a failed plot does. The real-console
run is recorded in docs/headless/HANDOFF.md.
"""
from __future__ import annotations

import json
import os
import sys
import textwrap

import pytest

from cadkit import headless, headless_render, render, workspace
from cadkit.config import Config
from cadkit.headless import file_hash
from cadkit.results import Refused
from cadmcp import server as srv

FAKE = textwrap.dedent(r'''
    import json, re, sys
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
    if "ACAD_LAYOUT" in text:
        for l in d["layouts"]:
            out.append("LAYOUT|%s|%d|%s|%s" % (l["name"], l["tab"], l["device"], l["media"]))
    if '"VIEWPORT"' in text:
        for v in d.get("viewports", []):
            for k, val in v.items():
                if isinstance(val, str):
                    val = '"%s"' % val
                elif isinstance(val, list):
                    val = "(" + " ".join(str(x) for x in val) + ")"
                out.append("VP %s=%s" % (k, val))
    if "_.-EXPORT" in text:
        lay = [l for l in d["layouts"] if l["name"].upper() == vars_["ckr:lay"].upper()]
        if not lay:
            out.append("EXPORT|wrong-tab|" + d["layouts"][-1]["name"])
        elif lay[0].get("export", True):
            import pymupdf
            doc = pymupdf.open()
            w, h = lay[0]["paper"]
            doc.new_page(width=w * 72, height=h * 72).draw_rect(
                pymupdf.Rect(36, 36, 144, 144), color=(0, 0, 0), width=4)
            doc.save(vars_["ckr:pdf"])
            out.append("EXPORT|done")
        else:
            out.append("EXPORT|missing")
    if log:
        log.write("".join(ln + "\n" for ln in out))
        log.close()
    sys.stdout.buffer.write("Command: done\n".encode("utf-16-le"))
''')

VP = {"5": "52CD", "410": "A1.1 Plan", "10": [18.0, 12.0, 0.0], "12": [0.0, 0.0, 0.0],
      "16": [0.0, 0.0, 1.0], "17": [500.0, 500.0, 0.0], "40": 24.0, "41": 16.0,
      "45": 768.0, "51": 0.0, "69": 2, "90": 0}

DRAWING = {
    "layouts": [
        {"name": "Model", "tab": 0, "device": "none_device", "media": "ANSI_A", "paper": [11, 8.5]},
        {"name": "A1.2 Elev", "tab": 2, "device": "DWG To PDF.pc3", "media": "ARCH_D",
         "paper": [36, 24]},
        {"name": "A1.1 Plan", "tab": 1, "device": "DWG To PDF.pc3", "media": "ARCH_D",
         "paper": [36, 24]},
        {"name": "Letter", "tab": 3, "device": "DWG To PDF.pc3", "media": "ANSI_A",
         "paper": [11, 8.5]},
        {"name": "Broken", "tab": 4, "device": "DWG To PDF.pc3", "media": "ARCH_D",
         "paper": [36, 24], "export": False},
    ],
    "viewports": [{"5": "1A", "410": "A1.1 Plan", "69": 1}, VP],
}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    path = tmp_path / "fake_acc.py"
    path.write_text(FAKE, encoding="utf-8")
    exe = [sys.executable, str(path)]
    real_run = headless.run
    calls = []

    def patched(*a, **k):
        calls.append(a[0])
        return real_run(*a, **{**k, "exe": exe})
    monkeypatch.setattr(headless, "run", patched)
    monkeypatch.setattr(workspace, "run", patched)
    return calls


@pytest.fixture
def dwg(tmp_path):
    p = tmp_path / "scratch" / "A1.dwg"
    p.parent.mkdir()
    p.write_text(json.dumps(DRAWING), encoding="utf-8")
    return str(p)


def go(dwg, tmp_path, **kw):
    return headless_render.render(dwg, str(tmp_path / "out"), work_dir=str(tmp_path / "runs"),
                                  cfg=Config(), **kw)


# ---- cadkit.headless_render -----------------------------------------------------------------

def test_a_named_layout_is_one_run_and_its_paper_is_asserted(fake, dwg, tmp_path):
    out = go(dwg, tmp_path, layout="A1.1 Plan", attach=True)
    assert len(fake) == 1
    assert out["asserted"] and out["page_size_in"] == [36.0, 24.0]
    assert out["layout"] == "A1.1 Plan" and out["media"] == "ARCH_D"
    assert os.path.isfile(out["png"]) and out["attach"]["attachable"]
    assert out["flags"] == []


def test_no_layout_renders_the_first_plotted_tab_and_says_which(fake, dwg, tmp_path):
    out = go(dwg, tmp_path)
    assert len(fake) == 2
    assert out["layout"] == "A1.1 Plan"
    assert "first by tab order" in out["flags"][0] and "Model" not in out["flags"][0]


def test_model_space_is_refused_before_any_run(fake, dwg, tmp_path):
    # On the real console Model passes the CTAB check and -EXPORT then hangs to the timeout.
    with pytest.raises(Refused, match="does not render Model"):
        go(dwg, tmp_path, layout="model")
    assert fake == []


def test_an_unknown_layout_is_refused_with_the_ones_there_are(fake, dwg, tmp_path):
    with pytest.raises(Refused, match="no plotted layout named 'Nope'") as ex:
        go(dwg, tmp_path, layout="Nope")
    assert "A1.2 Elev" in str(ex.value)
    assert not os.listdir(tmp_path / "out")


def test_the_wrong_paper_is_refused_although_the_export_succeeded(fake, dwg, tmp_path):
    with pytest.raises(render.PageSizeWrong, match="paper is wrong"):
        go(dwg, tmp_path, layout="Letter")


def test_an_export_that_wrote_nothing_is_a_failure_not_an_empty_sheet(fake, dwg, tmp_path):
    with pytest.raises(Refused, match="failed export"):
        go(dwg, tmp_path, layout="Broken")


def test_a_model_window_picks_the_viewport_and_its_layout(fake, dwg, tmp_path):
    # 768 model units over 16 paper inches: 48 per inch, centred on (500, 500) at (18, 12).
    out = go(dwg, tmp_path, model_window=[452, 476, 548, 524])
    assert out["layout"] == "A1.1 Plan" and out["through"]["handle"] == "52CD"
    assert out["paper_window"] == pytest.approx([17.0, 11.5, 19.0, 12.5])


def test_model_and_paper_window_together_are_refused(fake, dwg, tmp_path):
    with pytest.raises(Refused, match="not both"):
        go(dwg, tmp_path, model_window=[0, 0, 1, 1], paper_window=[0, 0, 1, 1])
    assert fake == []


def test_the_export_checks_ctab_in_lisp_before_plotting():
    lines = headless_render.export_lines("C:/x/y.pdf", "A1.1 Plan")
    i_ctab = next(i for i, ln in enumerate(lines) if '(setvar "CTAB"' in ln)
    i_check = next(i for i, ln in enumerate(lines) if "(strcase (getvar \"CTAB\"))" in ln
                   and '(getvar "TILEMODE")' in ln)
    i_export = next(i for i, ln in enumerate(lines) if "_.-EXPORT" in ln)
    assert i_ctab < i_check < i_export
    headless.build_script(lines + headless_render.LAYOUTS_LISP + headless_render.VIEWPORTS_LISP)


def test_a_long_output_path_still_fits_the_console():
    lines = headless_render.export_lines("C:/" + "deep folder/" * 20 + "r.pdf", "A1.1 Plan")
    assert max(len(ln) for ln in lines) <= headless.MAX_LINE


def test_a_listing_without_layouts_is_a_failed_listing():
    with pytest.raises(Refused, match="listing failed"):
        headless_render.parse_layouts("something else\n")


# ---- cad_render(backend="headless") ---------------------------------------------------------

@pytest.fixture
def job(tmp_path, fake):
    root = tmp_path / "job"
    (root / "cad").mkdir(parents=True)
    (root / "cadkit.toml").write_text("")
    d = root / "cad" / "A1.1.dwg"
    d.write_text(json.dumps(DRAWING), encoding="utf-8")
    return {"sess": srv.Session(job=str(root)), "dwg": str(d), "root": root}


def test_a_job_drawing_is_rendered_from_a_staged_copy_never_in_place(job):
    before = file_hash(job["dwg"])
    listing = sorted(os.listdir(job["root"] / "cad"))
    out = srv.cad_render(job["sess"], dwg=job["dwg"], layout="A1.1 Plan", backend="headless")
    assert out["ok"], out
    assert out["backend"] == "headless" and out["page_size_in"] == [36.0, 24.0]
    ws = out["workspace"]["root"]
    assert out["pdf"].startswith(os.path.join(ws, "_renders"))
    assert out["workspace"]["staged"] != os.path.abspath(job["dwg"])
    assert any(f.startswith("NEW WORKSPACE") for f in out["flags"])
    assert file_hash(job["dwg"]) == before
    assert sorted(os.listdir(job["root"] / "cad")) == listing


def test_a_workspace_render_reuses_its_copy(job):
    first = srv.cad_render(job["sess"], dwg=job["dwg"], layout="A1.1 Plan", backend="headless")
    again = srv.cad_render(job["sess"], workspace=first["workspace"]["root"],
                           layout="A1.2 Elev", backend="headless")
    assert again["ok"], again
    assert again["workspace"]["staged"] == first["workspace"]["staged"]
    assert not any(f.startswith("NEW WORKSPACE") for f in again["flags"])


def test_media_is_refused_headless_and_workspace_is_refused_live(job):
    out = srv.cad_render(job["sess"], dwg=job["dwg"], media="ARCH D", backend="headless")
    assert not out["ok"] and "page setup" in out["refused"]
    out = srv.cad_render(job["sess"], dwg=job["dwg"], workspace="x")
    assert not out["ok"] and "backend='headless'" in out["refused"]
