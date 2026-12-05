"""cadkit.headless without AutoCAD: a fake console stands in for accoreconsole.exe.

The fake reads the same command line (`/i dwg /s scr /l en-US`), answers in UTF-16 with NULs
the way the real one does, writes the script's log, appends to the drawing only when the
script says `_.QSAVE`, and hangs when the script asks it to -- which is what a wrong prompt
answer does to the real one.
"""
from __future__ import annotations

import os
import sys
import textwrap

import pytest

from cadkit import headless
from cadkit.results import Refused

FAKE = textwrap.dedent(r'''
    import re, sys, time
    a = sys.argv[1:]
    dwg, scr = a[a.index("/i") + 1], a[a.index("/s") + 1]
    text = open(scr, encoding="mbcs").read()
    # The log path arrives in chunks: (setq ckd:logp "..") then (setq ckd:logp (strcat ..)).
    chunks = re.findall(r'^\(setq ckd:logp (?:\(strcat ckd:logp )?"((?:[^"\\]|\\.)*)"',
                        text, re.M)
    if chunks:
        path = re.sub(r'\\(.)', r'\1', "".join(chunks))
        open(path, "w").write("logged " + dwg.replace("\\", "/") + "\n")
    if "PLOTLOG" in text:
        open("plot.log", "a").write("plotted\n")   # -EXPORT does this, relative to its cwd
    if "HANG" in text:
        time.sleep(60)
    if "_.QSAVE" in text.splitlines():
        open(dwg, "ab").write(b"saved")
    out = "Command: " + "\n".join(text.splitlines()[-3:]) + "\nexit\n"
    sys.stdout.buffer.write(out.encode("utf-16-le").replace(b"C\x00", b"C\x00\x00\x00", 1))
    sys.exit(3 if "EXIT3" in text else 0)
''')


@pytest.fixture
def env(tmp_path):
    fake = tmp_path / "fake_acc.py"
    fake.write_text(FAKE, encoding="utf-8")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    dwg = scratch / "sheet.dwg"
    dwg.write_bytes(b"DWG")
    return dict(exe=[sys.executable, str(fake)], scratch=scratch, dwg=dwg, tmp=tmp_path)


# ---- build_script ---------------------------------------------------------------------------

def test_every_script_ends_by_restoring_filedia_and_quitting():
    s = headless.build_script(["(princ 1)"]).splitlines()
    assert s[-3:] == ['(setvar "FILEDIA" 1)', "QUIT", "Y"]
    assert "_.QSAVE" not in s


def test_save_goes_after_filedia_and_before_quit():
    s = headless.build_script(["(princ 1)"], save=True).splitlines()
    assert s[-4:] == ['(setvar "FILEDIA" 1)', "_.QSAVE", "QUIT", "Y"]


def test_log_is_opened_first_and_closed_before_filedia(tmp_path):
    s = headless.build_script("(cklog \"hi\")", log_path=tmp_path / "x.log").splitlines()
    opened = s.index('(setq *LOG* (open ckd:logp "w"))')
    assert all(ln.startswith("(setq ckd:logp ") for ln in s[:opened])
    assert not any("\\" in ln for ln in s[:opened])
    assert s.index("(if *LOG* (close *LOG*)) (setq *LOG* nil)") < s.index('(setvar "FILEDIA" 1)')


def test_comment_lines_are_dropped_and_blank_lines_kept():
    s = headless.build_script(["; a comment", "  ;; another", "-EXPORT", "", "P"]).splitlines()
    assert not any(ln.lstrip().startswith(";") for ln in s)
    assert ["-EXPORT", "", "P"] == s[2:5]


def test_a_long_line_is_refused_not_truncated():
    with pytest.raises(Refused, match="truncates"):
        headless.build_script(["(setq x '(" + "1.0 " * 40 + "))"])
    headless.build_script(["x" * headless.MAX_LINE])  # the proven length itself is fine


@pytest.mark.parametrize("word", ["QUIT", "_.QSAVE", "qsave", "_.SAVEAS"])
def test_a_body_may_not_save_or_quit_on_its_own(word):
    with pytest.raises(Refused, match="belong to build_script"):
        headless.build_script(["(princ)", word])


# ---- the save guard -------------------------------------------------------------------------

def test_save_without_a_scratch_root_is_refused(env):
    with pytest.raises(Refused, match="scratch copies only"):
        headless.run(env["dwg"], "(princ)", exe=env["exe"], save=True)


def test_save_outside_the_scratch_root_is_refused(env, tmp_path):
    real = tmp_path / "job.dwg"
    real.write_bytes(b"DWG")
    with pytest.raises(Refused, match="not inside the scratch root"):
        headless.run(real, "(princ)", exe=env["exe"], save=True, scratch_root=env["scratch"])
    assert real.read_bytes() == b"DWG"


def test_save_of_a_locked_drawing_is_refused(env):
    (env["scratch"] / "sheet.dwl").write_bytes(b"")
    with pytest.raises(Refused, match="lock file"):
        headless.run(env["dwg"], "(princ)", exe=env["exe"], save=True,
                     scratch_root=env["scratch"])


# ---- running --------------------------------------------------------------------------------

def test_a_read_only_run_reports_ok_and_leaves_the_drawing_alone(env):
    r = headless.run(env["dwg"], "(cklog \"hi\")", exe=env["exe"], work_dir=env["tmp"] / "w")
    assert r.ok and r.status == "ok" and not r.changed, r.to_dict()
    assert r.log_text.startswith("logged ")
    assert any("QUIT" in ln for ln in r.stdout_tail)
    assert not any("\0" in ln for ln in r.stdout_tail)
    assert os.path.dirname(r.script) == str(env["tmp"] / "w")


def test_the_console_runs_in_the_work_dir_so_its_plot_log_lands_there(env, monkeypatch):
    elsewhere = env["tmp"] / "server_cwd"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    headless.run(env["dwg"], "PLOTLOG", exe=env["exe"], work_dir=env["tmp"] / "w")
    assert (env["tmp"] / "w" / "plot.log").exists()
    assert not os.listdir(elsewhere)


def test_a_saving_run_changes_only_the_scratch_copy(env):
    r = headless.run(env["dwg"], "(princ)", exe=env["exe"], save=True,
                     scratch_root=env["scratch"])
    assert r.ok and r.changed
    assert env["dwg"].read_bytes() == b"DWGsaved"


def test_a_hang_is_killed_and_flagged_with_the_drawing_state(env):
    r = headless.run(env["dwg"], "HANG", exe=env["exe"], timeout=2)
    assert r.timed_out and r.status == "TIMEOUT" and not r.ok
    assert "unchanged on disk" in r.flags[0]
    assert r.seconds < 30


def test_a_nonzero_exit_is_a_flag(env):
    r = headless.run(env["dwg"], "EXIT3", exe=env["exe"])
    assert r.status == "exit=3" and not r.ok


def test_a_character_the_console_cannot_read_is_refused(env):
    with pytest.raises(Refused, match="cannot read"):
        headless.run(env["dwg"], '(cklog "→")', exe=env["exe"])


def test_decode_console_strips_nuls_and_tolerates_an_odd_byte():
    raw = "ab\0c\r\nd".encode("utf-16-le") + b"\x00"
    assert headless.decode_console(raw) == "abc\nd"


# ---- library ------------------------------------------------------------------------------

def test_a_library_is_inlined_without_comments_or_blank_lines(tmp_path):
    (tmp_path / "LIB.lsp").write_text(";;; header\n\n(defun f (x)\n\n  ;; inner\n  (* x 2)) ; tail\n")
    lines, manifest = headless.library(["LIB"], tmp_path)
    assert lines == ["(defun f (x)", "  (* x 2)) ; tail"]
    assert manifest[0]["name"] == "LIB.lsp" and len(manifest[0]["sha256"]) == 64
    headless.build_script(lines)


@pytest.mark.parametrize("name", ["..\LIB", "C:/x/LIB.lsp", "sub/LIB", ""])
def test_a_library_is_a_name_in_the_lisp_folder_never_a_path(tmp_path, name):
    with pytest.raises(Refused):
        headless.library([name], tmp_path)


def test_a_missing_library_is_refused(tmp_path):
    with pytest.raises(Refused, match="no lisp library"):
        headless.library(["NOPE"], tmp_path)


def test_a_library_line_the_console_would_truncate_names_the_file(tmp_path):
    (tmp_path / "LONG.lsp").write_text("(princ \"" + "x" * 200 + "\")\n")
    with pytest.raises(Refused, match="LONG.lsp line 1"):
        headless.library(["LONG.lsp"], tmp_path)
