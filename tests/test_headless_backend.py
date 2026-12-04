"""cad_plan / cad_modify / cad_undo with backend="headless", without AutoCAD.

A fake console stands in for accoreconsole. Its "drawing" is a text file in the dump format, so
`(ckd:dump ...)` just writes the current state out, and a handful of FAKE-* lines edit it:

    FAKE-ADD <handle> <layer>        add a LINE
    FAKE-SET <handle> <code> <value> change a tag
    FAKE-DEL <handle>                delete an object
    FAKE-COUNTER                     add a LINE whose handle changes on every run
    EXIT3                            exit 3

`_.QSAVE` writes the state back to the drawing, as the real one does. The end-to-end run against
the real console is recorded in docs/headless/HANDOFF.md.
"""
from __future__ import annotations

import functools
import json
import os
import sys
import textwrap

import pytest

from cadkit import headless, workspace
from cadkit.headless import file_hash
from cadmcp import server as srv

FAKE = textwrap.dedent(r'''
    import os, re, sys
    a = sys.argv[1:]
    dwg, scr = a[a.index("/i") + 1], a[a.index("/s") + 1]
    text = open(scr, encoding="mbcs").read()

    def load(path):
        objs, cur = {}, None
        for ln in open(path, encoding="utf-8").read().splitlines():
            if ln.startswith("@"):
                cur = ln[1:]; objs[cur] = []
            elif "=" in ln and cur:
                objs[cur].append(ln)
        return objs

    def write(objs, path):
        with open(path, "w", encoding="utf-8") as fh:
            for h, tags in objs.items():
                fh.write("@" + h + "\n" + "".join(t + "\n" for t in tags))

    state = load(dwg)
    vars_, log = {}, None
    counter = os.path.join(os.path.dirname(scr), "counter")
    for ln in text.splitlines():
        m = re.match(r'^\(setq (ckd:\w+) (\(strcat ckd:\w+ )?"((?:[^"\\]|\\.)*)"', ln)
        if m:
            piece = re.sub(r"\\(.)", r"\1", m.group(3))
            vars_[m.group(1)] = (vars_.get(m.group(1), "") if m.group(2) else "") + piece
        elif ln.startswith("(setq *LOG* (open"):
            log = open(vars_["ckd:logp"], "w")
        elif ln.startswith("(ckd:dump"):
            write(state, vars_["ckd:dp"] + ".0")
            open(vars_["ckd:dp"] + ".0", "a").write("END\n")
        elif ln.startswith("(cklog") and log:
            log.write(re.search(r'"(.*)"', ln).group(1) + "\n")
        elif ln.startswith("FAKE-ADD"):
            _, h, layer = ln.split()
            state[h + "|LINE"] = ["0=LINE", "8=" + layer, "10=0.0,0.0,0.0"]
        elif ln.startswith("FAKE-SET"):
            _, h, code, value = ln.split()
            key = next(k for k in state if k.startswith(h + "|"))
            state[key] = [t for t in state[key] if not t.startswith(code + "=")] + [code + "=" + value]
        elif ln.startswith("FAKE-DEL"):
            h = ln.split()[1]
            state = {k: v for k, v in state.items() if not k.startswith(h + "|")}
        elif ln == "FAKE-COUNTER":
            n = int(open(counter).read()) + 1 if os.path.exists(counter) else 1
            open(counter, "w").write(str(n))
            state["C%03d|LINE" % n] = ["0=LINE", "8=0"]
        elif ln == "EXIT3":
            sys.exit(3)
        elif ln == "_.QSAVE":
            write(state, dwg)
    if log:
        log.close()
    sys.stdout.buffer.write("Command: done\n".encode("utf-16-le"))
''')

DRAWING = "@A1|LINE\n0=LINE\n8=0\n10=0.0,0.0,0.0\n@B2|TEXT\n0=TEXT\n8=A-ANNO\n1=NOTE\n"


@pytest.fixture
def env(tmp_path, monkeypatch):
    fake = tmp_path / "fake_acc.py"
    fake.write_text(FAKE, encoding="utf-8")
    exe = [sys.executable, str(fake)]
    real_run = headless.run

    def patched(*a, **k):   # forced: list_xrefs passes exe=None explicitly
        return real_run(*a, **{**k, "exe": exe})
    monkeypatch.setattr(headless, "run", patched)
    monkeypatch.setattr(workspace, "run", patched)

    job = tmp_path / "job"
    (job / "cad").mkdir(parents=True)
    (job / "cadkit.toml").write_text("")
    dwg = job / "cad" / "A1.1.dwg"
    dwg.write_text(DRAWING, encoding="utf-8")
    sess = srv.Session(job=str(job))
    srv.cad_get_skill(sess)
    return {"sess": sess, "dwg": str(dwg), "job": job}


def plan(env, code, **kw):
    kw.setdefault("dwg", env["dwg"])
    return srv.cad_plan(env["sess"], code=code, backend="headless", **kw)


def modify(env, p, code, **kw):
    return srv.cad_modify(env["sess"], plan_id=p["plan_id"], plan_hash=p["plan_hash"],
                          code=code, **kw)


# ---- plan ---------------------------------------------------------------------------------

def test_a_plan_is_the_measured_diff_and_writes_nothing(env):
    before = file_hash(env["dwg"])
    p = plan(env, "FAKE-ADD F1 D-NEW\nFAKE-SET B2 1 CHANGED\n(cklog \"hello\")")
    assert p["ok"], p
    assert p["counts"] == {"modify": 1, "create": 1, "delete": 0}
    assert {(o["kind"], o["handle"]) for o in p["ops"]} == {("create", "F1"), ("modify", "B2")}
    assert p["log"] == "hello\n"
    assert file_hash(p["workspace"]["staged"]) == file_hash(env["dwg"]) == before
    assert p["workspace"]["origin"] == os.path.abspath(env["dwg"])


def test_a_plan_that_changes_nothing_says_so(env):
    p = plan(env, '(cklog "just reading")')
    assert p["ok"] and p["counts"] == {"modify": 0, "create": 0, "delete": 0}
    assert p["flags"][0].startswith("ZERO")


def test_a_failed_run_is_a_refusal_and_no_plan(env):
    p = plan(env, "EXIT3")
    assert not p["ok"] and "exited 3" in p["refused"]
    assert not os.listdir(env["sess"].paths.plans)


def test_the_console_rules_are_refusals_before_any_run(env):
    assert "characters" in plan(env, "(princ \"" + "x" * 200 + "\")")["refused"]
    assert "saving and quitting" in plan(env, "_.QSAVE")["refused"]


def test_headless_refuses_live_only_arguments(env):
    assert "layout=" in plan(env, "FAKE-ADD F1 0", layout="A1")["refused"]
    r = srv.cad_plan(env["sess"], code="x", workspace="somewhere")
    assert "backend='headless'" in r["refused"]


def test_a_plan_needs_the_skill_first(env, tmp_path):
    fresh = srv.Session(job=str(env["job"]))
    r = srv.cad_plan(fresh, code="FAKE-ADD F1 0", dwg=env["dwg"], backend="headless")
    assert not r["ok"] and "cad_get_skill" in r["refused"]


def test_the_workspace_can_be_reused_by_root_or_by_staged_path(env):
    p = plan(env, "FAKE-ADD F1 0")
    root, staged = p["workspace"]["root"], p["workspace"]["staged"]
    assert plan(env, "FAKE-ADD F1 0", dwg=None, workspace=root)["workspace"]["staged"] == staged
    assert plan(env, "FAKE-ADD F1 0", dwg=staged)["workspace"]["root"] == root


# ---- modify -------------------------------------------------------------------------------

def test_modify_saves_the_scratch_copy_and_never_the_job_drawing(env):
    code = "FAKE-ADD F1 D-NEW"
    job_before = file_hash(env["dwg"])
    p = plan(env, code)
    m = modify(env, p, code)
    assert m["ok"], m
    staged = p["workspace"]["staged"]
    assert "F1|LINE" in open(staged, encoding="utf-8").read()
    assert file_hash(env["dwg"]) == job_before
    assert m["promote"] == [{"from": staged, "to": os.path.abspath(env["dwg"]),
                             "role": "target", "conflict": False}]
    assert "SAVED THE SCRATCH COPY" in m["flags"][0]

    sc = json.load(open(m["sidecar"], encoding="utf-8"))
    assert sc["backend"] == "headless" and sc["counts"]["create"] == 1
    assert os.path.isfile(sc["headless"]["snapshot"])
    assert sc["headless"]["sha_after"] == file_hash(staged)


def test_the_backend_comes_from_the_plan(env):
    code = "FAKE-ADD F1 0"
    p = plan(env, code)
    r = modify(env, p, code, backend="live")
    assert not r["ok"] and "backend='headless'" in r["refused"]
    assert modify(env, p, code, backend="headless")["ok"]


def test_a_plan_cannot_be_applied_twice(env):
    code = "FAKE-ADD F1 0"
    p = plan(env, code)
    assert modify(env, p, code)["ok"]
    assert "already applied" in modify(env, p, code)["refused"]


def test_edited_code_is_refused_before_anything_runs(env):
    p = plan(env, "FAKE-ADD F1 0")
    staged = p["workspace"]["staged"]
    before = file_hash(staged)
    r = modify(env, p, "FAKE-ADD F2 0")
    assert "code differs" in r["refused"] and file_hash(staged) == before


def test_a_copy_written_since_the_plan_is_refused(env):
    code = "FAKE-ADD F1 0"
    p = plan(env, code)
    with open(p["workspace"]["staged"], "a", encoding="utf-8") as fh:
        fh.write("@Z9|LINE\n0=LINE\n")
    assert "written since" in modify(env, p, code)["refused"]


def test_a_run_that_does_other_work_than_planned_is_rolled_back(env):
    """Gate 5, deferred: the write happened, did something else, and is undone at once."""
    code = "FAKE-COUNTER"
    p = plan(env, code)
    staged = p["workspace"]["staged"]
    before = file_hash(staged)
    r = modify(env, p, code)
    assert not r["ok"] and "changed under plan" in r["refused"]
    assert "restored from its snapshot" in r["refused"] and r["detail"]["restored"]
    assert file_hash(staged) == before
    assert not os.listdir(os.path.join(p["workspace"]["root"], "_snapshots"))
    #: Not claimed, so a fresh plan of the same thing is possible.
    assert json.load(open(os.path.join(env["sess"].paths.plans, p["plan_id"] + ".json")))[
        "claimed_by"] is None


def test_a_staged_copy_open_somewhere_is_not_saved_over(env):
    code = "FAKE-ADD F1 0"
    p = plan(env, code)
    lock = os.path.splitext(p["workspace"]["staged"])[0] + ".dwl"
    open(lock, "w").close()
    assert "lock file" in modify(env, p, code)["refused"]


# ---- undo ---------------------------------------------------------------------------------

def test_undo_restores_the_snapshot_and_is_itself_undoable(env):
    code = "FAKE-DEL A1\nFAKE-SET B2 1 X"
    p = plan(env, code)
    staged = p["workspace"]["staged"]
    before = file_hash(staged)
    m = modify(env, p, code)
    after = file_hash(staged)

    dry = srv.cad_undo(env["sess"], op_id=m["op_id"])
    assert dry["ok"] and dry["dry"] and file_hash(staged) == after

    u = srv.cad_undo(env["sess"], op_id=m["op_id"], dry=False)
    assert u["ok"], u
    assert file_hash(staged) == before
    sc = json.load(open(u["sidecar"], encoding="utf-8"))
    assert sc["kind"] == "undo" and sc["counts"] == {
        "modify": 1, "create": 1, "delete": 0, "total": 2}

    assert "already undone" in srv.cad_undo(env["sess"], op_id=m["op_id"], dry=False)["refused"]
    redo = srv.cad_undo(env["sess"], op_id=u["op_id"], dry=False)
    assert redo["ok"] and file_hash(staged) == after


def test_undo_refuses_to_throw_away_a_later_edit(env):
    code1, code2 = "FAKE-ADD F1 0", "FAKE-ADD F2 0"
    m1 = modify(env, p1 := plan(env, code1), code1)
    root = p1["workspace"]["root"]
    m2 = modify(env, plan(env, code2, dwg=None, workspace=root), code2)
    assert m1["ok"] and m2["ok"]
    r = srv.cad_undo(env["sess"], op_id=m1["op_id"], dry=False)
    assert "changed since" in r["refused"]
    assert srv.cad_undo(env["sess"], op_id=m2["op_id"], dry=False)["ok"]
    assert srv.cad_undo(env["sess"], op_id=m1["op_id"], dry=False)["ok"]
    assert file_hash(p1["workspace"]["staged"]) == file_hash(env["dwg"])


def test_a_fresh_workspace_says_so_and_names_the_ones_already_holding_the_drawing(env):
    first = plan(env, "FAKE-ADD F1 0")
    assert any(f.startswith("NEW WORKSPACE") for f in first["flags"])
    second = plan(env, "FAKE-ADD F1 0")
    assert second["workspace"]["root"] != first["workspace"]["root"]
    assert any("1 other workspace(s)" in f and first["workspace"]["root"] in f
               for f in second["flags"])
    again = plan(env, "FAKE-ADD F1 0", workspace=first["workspace"]["root"])
    assert not any(f.startswith("NEW WORKSPACE") for f in again["flags"])


def test_a_staging_that_fails_leaves_no_workspace_behind(env, monkeypatch):
    from cadkit.workspace import Xref
    from cadmcp import headless as hl
    monkeypatch.setattr(hl, "list_xrefs",
                        lambda *a, **k: [Xref("gone", ".\gone.dwg", overlay=False)])
    r = plan(env, "FAKE-ADD F1 0")
    assert not r["ok"] and "not anywhere in the job" in r["refused"]
    top = os.path.join(env["sess"].paths.scratch, "workspaces")
    assert os.path.isdir(top) and not os.listdir(top)


# ---- lisp libraries -----------------------------------------------------------------------

@pytest.fixture
def lib(env, tmp_path, monkeypatch):
    d = tmp_path / "lisp"
    d.mkdir()
    (d / "ADD.lsp").write_text(";; adds a line\n(defun add:it () (princ))\n")
    import dataclasses
    env["sess"].cfg = dataclasses.replace(env["sess"].cfg, lisp_dir=str(d))
    return d


def test_a_plan_records_the_libraries_it_inlined(env, lib):
    p = plan(env, "FAKE-ADD F1 0", lisp=["ADD"])
    assert p["ok"], p
    rec = json.load(open(os.path.join(env["sess"].paths.plans, p["plan_id"] + ".json")))
    assert [m["name"] for m in rec["lisp"]] == ["ADD.lsp"]
    script = open(p["run"]["script"], encoding="mbcs").read().splitlines()
    assert script.index("(defun add:it () (princ))") > next(
        i for i, l in enumerate(script) if l.startswith("(ckd:dump")), "library before dump"


def test_a_library_changed_since_the_plan_is_refused(env, lib):
    p = plan(env, "FAKE-ADD F1 0", lisp=["ADD"])
    (lib / "ADD.lsp").write_text("(defun add:it () (princ 2))\n")
    r = modify(env, p, "FAKE-ADD F1 0")
    assert not r["ok"] and "changed since plan" in r["refused"]


def test_lisp_is_a_headless_argument(env):
    r = srv.cad_plan(env["sess"], code="x", lisp=["ADD"])
    assert "backend='headless'" in r["refused"]
