"""Headless AutoCAD: one `accoreconsole.exe` run on one drawing, with a timeout that is not optional.

The live backend (`cadkit.com`) drives the AutoCAD the user has open, which means it contends
with them. This one starts a separate process per step:

    accoreconsole.exe /i <dwg> /s <scr> /l en-US

so the user keeps working while a batch export, a multi-file edit or an xref-resolving
read runs beside them. It was proven on the Awad job (20-3383, 2026-12-03/04), where every
A3.1 revision was made this way on scratch copies. `docs/headless/HANDOFF.md` has the record;
the pitfalls below each cost a run there.

* **A wrong prompt answer hangs the process forever.** So `run` always has a timeout, and on
  timeout it kills *its own PID* -- never by image name, which would take down every other
  accoreconsole on the machine, including one the user started.
* **A long command line is silently truncated**, and the console then waits for closing
  parens until the timeout. `build_script` refuses any line over `MAX_LINE` rather than let
  that happen; split data across lines instead.
* **FILEDIA left at 0 by a script stays at 0**, and breaks the file dialogs in the user's GUI
  session. Every script `build_script` emits ends `(setvar "FILEDIA" 1)`.
* **QUIT asks whether to discard changes.** Every script ends `QUIT` / `Y`, after `_.QSAVE`
  only when saving.
* **SECURELOAD blocks `(load "x.lsp")` from untrusted folders.** Inline the LISP; do not
  change SECURELOAD.
* **No ActiveX.** `vlax-ename->vla-object` returns nil and `layoutlist` is undefined. Use
  `entget`/`entmod`/`entmake`/`ssget "X"`/`tblobjname`.
* **Output is UTF-16 with NULs.** Decoded and stripped here.

Invariant 8 -- the server never saves a drawing -- is the one this module bends, and only in
one direction: it may `_.QSAVE` a drawing that sits inside a scratch root the caller names,
and refuses everything else. A scratch copy is not the user's drawing; promoting an edit back
into the job is the user's action. `tests/test_structural.py` holds that the save line is
spelled only here.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from typing import Sequence

from .log import get_logger
from .results import Refused

log = get_logger(__name__)

#: The longest script line that is known to survive. 134 characters worked on Awad; the
#: truncation point itself was never measured, so this is the proven figure, not the limit.
MAX_LINE = 134

#: The one spelling of the save command in the package. See the module docstring.
_SAVE = "_.QSAVE"

#: Opens the run's log file and defines `cklog`. `log` is AutoLISP's natural logarithm, so the
#: seed's `(defun log ...)` shadowed a builtin; this name does not.
_LOG_OPEN = '(setq *LOG* (open ckd:logp "w"))'
_LOG_DEFUN = '(defun cklog (s) (if *LOG* (write-line s *LOG*)) (princ (strcat "\\n" s)))'
_LOG_CLOSE = '(if *LOG* (close *LOG*)) (setq *LOG* nil)'
_FILEDIA = '(setvar "FILEDIA" 1)'


def lisp_path(p: str | os.PathLike) -> str:
    """A path for inside a LISP string or a prompt answer: absolute, forward slashes."""
    return os.path.abspath(str(p)).replace("\\", "/")


def set_string(var: str, text: str, width: int = 80) -> list[str]:
    """Script lines that leave `text` in the LISP variable `var`, each line well under MAX_LINE.

    A job path under OneDrive is easily 150 characters before a filename is added, so a path
    cannot be spelled inline in one form: `(open "<path>" "w")` would be refused by
    `build_script` -- or, without that check, truncated into a hang. Built up in chunks it
    fits. The text is split first and each chunk escaped after, so an escape is never cut in
    half (a chunk ending in a lone backslash would escape its own closing quote).
    """
    def esc(t: str) -> str:
        return t.replace("\\", "\\\\").replace('"', '\\"')
    chunks = [esc(text[i:i + width // 2]) for i in range(0, len(text), width // 2)]
    out = [f'(setq {var} "{chunks[0] if chunks else ""}")']
    out += [f'(setq {var} (strcat {var} "{c}"))' for c in chunks[1:]]
    return out


def build_script(body: Sequence[str] | str, *, log_path: str | os.PathLike | None = None,
                 save: bool = False) -> str:
    """Assemble a complete .scr: [log open + cklog] + body + [log close] + FILEDIA + [save] + QUIT/Y.

    `body` is the operation: LISP forms and command-line prompt answers, one per line. Lines
    whose first non-blank characters are `;` are dropped -- a comment is not a command, and the
    console would try to answer a prompt with it. Blank lines are kept, because in a script a
    blank line is ENTER and some prompt sequences need one.

    Refuses a line longer than MAX_LINE, and a body that tries to save or quit on its own:
    those are this function's job, and a body that does them skips the FILEDIA reset.
    """
    lines = body.splitlines() if isinstance(body, str) else [
        ln for chunk in body for ln in (str(chunk).splitlines() or [""])]
    kept = [ln.rstrip() for ln in lines if not ln.lstrip().startswith(";")]

    for i, ln in enumerate(kept, 1):
        if len(ln) > MAX_LINE:
            raise Refused(
                f"script line {i} is {len(ln)} characters; the console silently truncates long "
                f"lines and then hangs waiting for the closing parens. Split it (<= {MAX_LINE}).",
                line=i, length=len(ln), text=ln[:80] + "...")
        word = ln.strip().upper()
        if word in ("QUIT", "_QUIT", "_.QUIT", "QSAVE", "_QSAVE", _SAVE, "SAVE", "_.SAVE",
                    "SAVEAS", "_.SAVEAS", "_SAVEAS"):
            raise Refused(
                f"script line {i} is {ln.strip()!r}: saving and quitting belong to build_script "
                "(save=True), so the FILEDIA reset cannot be skipped and a save is always "
                "guarded.", line=i)

    out: list[str] = []
    if log_path is not None:
        out += set_string("ckd:logp", lisp_path(log_path)) + [_LOG_OPEN, _LOG_DEFUN]
    else:
        out += ["(setq *LOG* nil)", _LOG_DEFUN]
    out += kept
    out.append(_LOG_CLOSE)
    out.append(_FILEDIA)
    if save:
        out.append(_SAVE)
    out += ["QUIT", "Y"]
    return "\n".join(out) + "\n"


def library(names: Sequence[str], lisp_dir: str | os.PathLike) -> tuple[list[str], list[dict]]:
    """AutoLISP library files, as script lines, and a manifest of what was read.

    The console refuses `(load "x.lsp")` from an untrusted folder (SECURELOAD), and changing
    SECURELOAD is not ours to do, so a library is inlined. Names only, resolved in `lisp_dir`:
    that folder is the boundary of what a headless run may paste in. Blank lines are dropped --
    in a script a blank line is ENTER, and inside an unfinished defun that is a stray answer --
    and so are whole-line comments. A line the console would truncate, or a character it cannot
    read, is refused here with the file and line, not later with a script line number.
    """
    lines: list[str] = []
    manifest: list[dict] = []
    for name in names:
        if not name or os.path.basename(name) != name or name in (".", ".."):
            raise Refused(f"lisp library {name!r}: give a file name in {lisp_dir}, not a path.")
        fname = name if name.lower().endswith(".lsp") else name + ".lsp"
        path = os.path.join(str(lisp_dir), fname)
        if not os.path.isfile(path):
            raise Refused(f"no lisp library {fname} in {lisp_dir}.", lisp_dir=str(lisp_dir))
        raw = open(path, "rb").read()
        try:
            text = raw.decode("mbcs" if os.name == "nt" else "cp1252", errors="strict")
            text.encode("mbcs" if os.name == "nt" else "cp1252", errors="strict")
        except UnicodeError:
            raise Refused(f"{fname} has a character the console cannot read.") from None
        for i, ln in enumerate(text.splitlines(), 1):
            ln = ln.rstrip()
            if not ln.strip() or ln.lstrip().startswith(";"):
                continue
            if len(ln) > MAX_LINE:
                raise Refused(f"{fname} line {i} is {len(ln)} characters; the console truncates "
                              f"lines over {MAX_LINE} and then hangs. Wrap it.", line=i)
            lines.append(ln)
        manifest.append({"name": fname, "path": path,
                         "sha256": hashlib.sha256(raw).hexdigest()})
    return lines, manifest


def file_hash(path: str | os.PathLike) -> str | None:
    """sha256 of a file, or None if it does not exist. After any timeout, this is the check
    that says whether the drawing was touched."""
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        return h.hexdigest()
    except FileNotFoundError:
        return None


def _within(path: str, root: str) -> bool:
    path = os.path.normcase(os.path.realpath(path))
    root = os.path.normcase(os.path.realpath(root))
    return os.path.commonpath([path, root]) == root and path != root


def guard_save(dwg: str, scratch_root: str | os.PathLike | None) -> None:
    """Invariant 8's headless form: a save is allowed only inside the named scratch root."""
    if not scratch_root:
        raise Refused("save=True needs a scratch_root: the server saves scratch copies only, "
                      "never the user's drawing. Copy it into a scratch workspace first.")
    if not os.path.isdir(scratch_root):
        raise Refused(f"scratch_root does not exist: {scratch_root}")
    if not _within(dwg, str(scratch_root)):
        raise Refused(f"{dwg} is not inside the scratch root {scratch_root}; refusing to save "
                      "it. Promoting an edit into the job is the user's action.",
                      dwg=dwg, scratch_root=str(scratch_root))
    lock = os.path.splitext(dwg)[0] + ".dwl"
    if os.path.exists(lock):
        raise Refused(f"{os.path.basename(dwg)} has a lock file ({os.path.basename(lock)}): "
                      "something has it open. Refusing to save over it.", lock=lock)


def decode_console(raw: bytes) -> str:
    """accoreconsole writes UTF-16LE with stray NULs; this is the readable text."""
    if not raw:
        return ""
    if len(raw) % 2:
        raw = raw[:-1]
    return raw.decode("utf-16-le", errors="replace").replace("\0", "").replace("\r\n", "\n")


#: What the console prints when a drawing (or one of its xrefs) names a font this PC lacks,
#: as seen on the real console with the Awad A3.1 sheet (2026-12-05):
#:
#:     Substituting [simplex.shx] for [archs.shx].
#:     Missing font.  Text may not plot[arch-ss.shx] could not be located.
#:
#: They come at load time, long before the stdout tail, so the whole output is searched.
_SUBST = re.compile(r"Substituting \[([^\]]+)\] for \[([^\]]+)\]")
_MISSING = re.compile(r"\[([^\]]+)\] could not be located")


def font_problems(text: str) -> list[dict]:
    """Each font the console reported missing, once: `{"missing", "substitute"}`.

    `substitute` is None where AutoCAD found nothing to swap in ("could not be located");
    that text may not plot at all.
    """
    out: dict[str, dict] = {}
    for sub, missing in _SUBST.findall(text or ""):
        out.setdefault(missing.casefold(), {"missing": missing, "substitute": sub})
    for missing in _MISSING.findall(text or ""):
        out.setdefault(missing.casefold(), {"missing": missing, "substitute": None})
    if not out and "Missing font" in (text or ""):
        out["?"] = {"missing": "?", "substitute": None}
    return list(out.values())


def _tail(text: str, n: int) -> list[str]:
    return [ln for ln in text.splitlines() if ln.strip()][-n:]


@dataclass
class RunResult:
    dwg: str
    script: str
    status: str                      # "ok" | "exit=<n>" | "TIMEOUT"
    exit_code: int | None
    timed_out: bool
    seconds: float
    stdout_tail: list[str]
    log_text: str | None
    hash_before: str | None
    hash_after: str | None
    saved_requested: bool
    flags: list[str] = field(default_factory=list)
    #: Fonts the console reported missing while loading the drawing and its xrefs
    #: (`font_problems`). Not a flag here: a run that only reads or edits is fine with a
    #: substituted font. A PDF made by such a run is not a deliverable; the renderer decides.
    fonts: list[dict] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return self.hash_before != self.hash_after

    @property
    def ok(self) -> bool:
        return not self.flags

    def to_dict(self) -> dict:
        d: dict = {}
        if self.flags:
            d["flags"] = self.flags
        d.update(ok=self.ok, status=self.status, exit_code=self.exit_code,
                 seconds=round(self.seconds, 1), dwg=self.dwg, script=self.script,
                 dwg_changed=self.changed, log=self.log_text, stdout_tail=self.stdout_tail)
        if self.fonts:
            d["fonts_missing"] = self.fonts
        return d


def run(dwg: str | os.PathLike, body: Sequence[str] | str, *,
        exe: str | Sequence[str] | None = None, timeout: float | None = None,
        save: bool = False, scratch_root: str | os.PathLike | None = None,
        work_dir: str | os.PathLike | None = None, cfg=None, tail: int = 15) -> RunResult:
    """Run one script on one drawing in a separate accoreconsole process.

    `work_dir` receives the .scr, the run's log and nothing else; it defaults to the folder
    beside the drawing's scratch root, or the drawing's own folder. The log is whatever the
    script wrote with `(cklog "...")`, and is the reliable channel: stdout is the console's
    echo, useful mainly for seeing where a hung script stopped.

    Flags, never exceptions, for what happened in the run: a timeout, a nonzero exit, a drawing
    that changed when no save was asked for, or one that did not change when it was.
    """
    if cfg is None:
        from .config import Config
        cfg = Config()
    dwg = os.path.abspath(str(dwg))
    if not os.path.isfile(dwg):
        raise Refused(f"no such drawing: {dwg}")
    if save:
        guard_save(dwg, scratch_root)

    exe = exe or cfg.acc_exe
    cmd_prefix = [exe] if isinstance(exe, str) else list(exe)
    if isinstance(exe, str) and not os.path.isfile(exe):
        raise Refused(f"accoreconsole not found at {exe}; set acc_exe in cadkit.toml or "
                      "CADKIT_ACC.")
    timeout = float(timeout if timeout is not None else cfg.acc_timeout)

    work = os.path.abspath(str(work_dir or scratch_root or os.path.dirname(dwg)))
    os.makedirs(work, exist_ok=True)
    stem = f"cadkit_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    scr = os.path.join(work, stem + ".scr")
    log_path = os.path.join(work, stem + ".log")

    text = build_script(body, log_path=log_path, save=save)
    # The console reads a script in the ANSI code page. Strict, so a character it cannot
    # represent (the Awad notes are full of 1/2 and arrows) is a refusal here, not mojibake
    # in a drawing.
    try:
        data = text.encode("mbcs" if os.name == "nt" else "cp1252", errors="strict")
    except UnicodeEncodeError as e:
        raise Refused(f"script has a character the console cannot read: {e.object[e.start:e.end]!r}"
                      " at position %d. Use a LISP (chr n) or an ASCII spelling." % e.start)
    with open(scr, "wb") as fh:
        fh.write(data)

    before = file_hash(dwg)
    cmd = cmd_prefix + ["/i", dwg, "/s", scr, "/l", "en-US"]
    log.info("headless: %s on %s (timeout %.0fs)", os.path.basename(scr),
             os.path.basename(dwg), timeout)
    flags: list[str] = []
    t0 = time.monotonic()
    #: cwd is the work dir, never inherited: -EXPORT appends to a `plot.log` in the console's
    #: working directory, and the server's may be the job folder, which is not ours to write.
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, cwd=work,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        raw, _ = proc.communicate(timeout=timeout)
        timed_out = False
    except subprocess.TimeoutExpired:
        # Popen.kill is TerminateProcess on this one handle: our PID, nobody else's.
        proc.kill()
        raw, _ = proc.communicate()
        timed_out = True
    seconds = time.monotonic() - t0
    after = file_hash(dwg)
    out = decode_console(raw)

    log_text = None
    if os.path.exists(log_path):
        with open(log_path, "r", encoding="mbcs" if os.name == "nt" else "cp1252",
                  errors="replace") as fh:
            log_text = fh.read()

    if timed_out:
        status = "TIMEOUT"
        flags.append(
            f"TIMEOUT after {timeout:.0f}s: the console was killed (its own PID only). The usual "
            "causes are a prompt answered wrong, or a line truncated so the LISP never closed; "
            "the stdout tail shows where it stopped. Drawing "
            + ("CHANGED on disk -- inspect it." if before != after else "unchanged on disk."))
    else:
        status = "ok" if proc.returncode == 0 else f"exit={proc.returncode}"
        if proc.returncode != 0:
            flags.append(f"accoreconsole exited {proc.returncode}")
    if not save and before != after:
        flags.append("DRAWING CHANGED ON DISK although no save was requested")
    if save and not timed_out and before == after:
        flags.append("SAVE REQUESTED BUT THE DRAWING IS UNCHANGED on disk: the edit or the "
                     "QSAVE did not happen. Read the stdout tail.")

    res = RunResult(dwg=dwg, script=scr, status=status, exit_code=proc.returncode,
                    timed_out=timed_out, seconds=seconds, stdout_tail=_tail(out, tail),
                    log_text=log_text, hash_before=before, hash_after=after,
                    saved_requested=save, flags=flags, fonts=font_problems(out))
    for f in flags:
        log.warning("headless: %s", f)
    return res
