"""A scratch copy of a drawing and everything it needs to resolve, for headless work.

`cadkit.headless` may save, but only inside a scratch root. This module builds that root so that
what is saved there is *useful*: the sheet opens with its xrefs resolved against the scratch
copies, so an edit to a staged xref shows on the staged sheet, and a render of it is a render of
the edit.

The scar it is built around: on the Awad job (20-3383) the A3.1 sheet's xref paths were
`.\\20-X- Floor Plans.dwg`, but the files live in `xref\\`. In the job, AutoCAD found them by
search. In a scratch tree it would not, so the xrefs had to be copied next to the sheet as well.
A second copy of a file is a second place an edit can go, and only one of them gets promoted.

So every job file has exactly **one canonical copy**, at its job-relative path. Where a host's
saved xref path does not reach that copy, an **alias** copy goes where the path points, and is
re-copied from the canonical copy before every run (`refresh_aliases`). Aliases are derived, are
never edited, and are never promoted.

Roles, recorded in `workspace.json` beside the copies:

    target      a file the caller means to edit
    resolution  staged only so a target resolves; an edit to it is flagged
    alias       a copy of a canonical file at the path a host expects

**Promotion is the user's action.** `promotions()` lists what changed and where it came from,
and says when the original also changed since staging. Nothing here copies back into the job.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import time
from dataclasses import asdict, dataclass, field
from typing import Callable, Iterable

from .headless import file_hash, run
from .log import get_logger
from .results import Refused

log = get_logger(__name__)

MANIFEST = "workspace.json"

#: Folders never searched when looking for an xref by name: other copies of the job's files,
#: not the files themselves. `_working` is where the Awad session archived its scratch tree.
SEARCH_SKIP = frozenset({"_claude", "_working", ".git", "__pycache__"})

#: Lists the drawing's xrefs, one `XREF|name|flags|path` line each, through cklog. tblnext
#: works without ActiveX, which the console does not have. Flag 4 is "is an xref", 8 overlay.
XREF_LISP = [
    '(setq b (tblnext "BLOCK" T))',
    '(while b',
    '  (if (= 4 (logand 4 (cdr (assoc 70 b))))',
    '    (cklog (strcat "XREF|" (cdr (assoc 2 b)) "|" (itoa (cdr (assoc 70 b)))',
    '                   "|" (cond ((cdr (assoc 1 b))) (""))))',
    '  )',
    '  (setq b (tblnext "BLOCK"))',
    ')',
]


@dataclass
class Xref:
    name: str
    path: str        # as saved in the host
    overlay: bool


def parse_xrefs(log_text: str | None) -> list[Xref]:
    out: list[Xref] = []
    for ln in (log_text or "").splitlines():
        if not ln.startswith("XREF|"):
            continue
        _, name, flags, path = (ln.split("|", 3) + [""])[:4]
        out.append(Xref(name=name, path=path.strip(), overlay=bool(int(flags or 0) & 8)))
    return out


def list_xrefs(dwg: str, *, work_dir: str, cfg=None, exe=None) -> list[Xref]:
    """Ask the console for a drawing's xrefs. Refuses if the run fails: a staging built on a
    failed listing would be a workspace that silently shows the original xrefs."""
    r = run(dwg, XREF_LISP, work_dir=work_dir, cfg=cfg, exe=exe)
    if not r.ok:
        raise Refused(f"could not list xrefs of {os.path.basename(dwg)}: {r.flags}",
                      tail=r.stdout_tail)
    return parse_xrefs(r.log_text)


def _norm(p: str) -> str:
    return os.path.normpath(os.path.abspath(p))


def _under(path: str, root: str) -> bool:
    path, root = os.path.normcase(_norm(path)), os.path.normcase(_norm(root))
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def find_by_name(job: str, filename: str, *, skip_roots: Iterable[str] = (),
                 prefer_under: str | None = None) -> str:
    """The one file under `job` called `filename`. Refuses on none, and on several unless
    exactly one of them is under `prefer_under` (the host's own folder tree)."""
    skip_roots = [_norm(s) for s in skip_roots]
    hits: list[str] = []
    want = filename.casefold()
    for dirpath, dirnames, filenames in os.walk(job):
        dirnames[:] = [d for d in dirnames if d not in SEARCH_SKIP
                       and not any(_under(os.path.join(dirpath, d), s) for s in skip_roots)]
        hits += [os.path.join(dirpath, f) for f in filenames if f.casefold() == want]
    if prefer_under and len(hits) > 1:
        near = [h for h in hits if _under(h, prefer_under)]
        if len(near) == 1:
            return near[0]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise Refused(f"xref {filename!r} is not anywhere in the job; pass it in hints "
                      "(cad_plan: xref_hints=).", filename=filename)
    raise Refused(f"xref {filename!r} is ambiguous: {len(hits)} files in the job have that name. "
                  "Pass the right one in hints (cad_plan: xref_hints=).", candidates=hits)


def resolve_xref(host_origin: str, saved: str, job: str, *, skip_roots: Iterable[str] = (),
                 hints: dict | None = None) -> tuple[str, str]:
    """Where in the job a host's xref really is, and how it was found.

    Mirrors AutoCAD's order closely enough for staging: the saved path (relative to the host's
    folder if relative), then the host's own folder by filename, then a search of the job.
    """
    name = saved.replace("\\", "/").rsplit("/", 1)[-1]
    for key in (saved, name, os.path.splitext(name)[0]):
        if hints and key in hints:
            return _norm(hints[key]), "hint"
    host_dir = os.path.dirname(host_origin)
    as_saved = saved if os.path.isabs(saved) else os.path.join(host_dir, saved)
    if os.path.isfile(as_saved):
        return _norm(as_saved), "saved path"
    beside = os.path.join(host_dir, name)
    if os.path.isfile(beside):
        return _norm(beside), "host folder"
    return _norm(find_by_name(job, name, skip_roots=skip_roots, prefer_under=host_dir)), "search"


@dataclass
class Entry:
    staged: str                 # relative to the workspace root
    origin: str | None          # absolute path in the job (None for an alias)
    role: str                   # target | resolution | alias
    sha_staged: str | None
    alias_of: str | None = None  # staged path of the canonical copy, for an alias
    note: str = ""


@dataclass
class Workspace:
    root: str
    job: str
    entries: list[Entry] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    created: str = ""

    # -- creating -----------------------------------------------------------------------------
    @classmethod
    def create(cls, paths, name: str) -> "Workspace":
        """A new, empty workspace under `<scratch>/workspaces/`."""
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in name)[:60]
        base = os.path.join(paths.scratch, "workspaces", time.strftime("%Y%m%d_%H%M%S_") + safe)
        root, n = base, 1
        while True:   # two in the same second must not share a folder
            try:
                os.makedirs(root, exist_ok=False)
                break
            except FileExistsError:
                n += 1
                root = f"{base}_{n}"
        ws = cls(root=root, job=paths.job, created=time.strftime("%Y-%m-%dT%H:%M:%S"))
        ws.save()
        return ws

    @classmethod
    def load(cls, root: str) -> "Workspace":
        with open(os.path.join(root, MANIFEST), encoding="utf-8") as fh:
            d = json.load(fh)
        return cls(root=root, job=d["job"], created=d.get("created", ""),
                   flags=d.get("flags", []), entries=[Entry(**e) for e in d["entries"]])

    def save(self) -> None:
        d = {"job": self.job, "created": self.created, "flags": self.flags,
             "entries": [asdict(e) for e in self.entries]}
        tmp = os.path.join(self.root, MANIFEST + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(d, fh, indent=1)
        os.replace(tmp, os.path.join(self.root, MANIFEST))

    # -- lookups ------------------------------------------------------------------------------
    def path(self, e: Entry | str) -> str:
        return os.path.join(self.root, e.staged if isinstance(e, Entry) else e)

    def entry_for_origin(self, origin: str) -> Entry | None:
        o = os.path.normcase(_norm(origin))
        return next((e for e in self.entries
                     if e.origin and os.path.normcase(e.origin) == o), None)

    def entry_for_staged(self, staged_abs: str) -> Entry | None:
        s = os.path.normcase(_norm(staged_abs))
        return next((e for e in self.entries if os.path.normcase(_norm(self.path(e))) == s), None)

    # -- staging ------------------------------------------------------------------------------
    def _copy(self, src: str, dst: str) -> None:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        os.chmod(dst, os.stat(dst).st_mode | stat.S_IWRITE)  # OneDrive copies can be read-only

    def _stage_file(self, origin: str, role: str) -> Entry:
        origin = _norm(origin)
        if not _under(origin, self.job):
            raise Refused(f"{origin} is outside the job {self.job}")
        have = self.entry_for_origin(origin)
        if have:
            if role == "target" and have.role == "resolution":
                have.role = "target"     # a file can be both; the stronger role wins
            return have
        rel = os.path.relpath(origin, self.job)
        dst = self.path(rel)
        self._copy(origin, dst)
        e = Entry(staged=rel, origin=origin, role=role, sha_staged=file_hash(dst))
        self.entries.append(e)
        return e

    def _place_alias(self, canonical: Entry, at_abs: str, note: str) -> None:
        at_abs = _norm(at_abs)
        if not _under(at_abs, self.root):
            self._flag(f"{note}: the saved path {at_abs} is outside the workspace, so the staged "
                       "host will load the ORIGINAL file, not the scratch copy. Its render will "
                       "not show edits to that xref.")
            return
        if os.path.normcase(at_abs) == os.path.normcase(_norm(self.path(canonical))):
            return
        if self.entry_for_staged(at_abs):
            return
        self._copy(self.path(canonical), at_abs)
        self.entries.append(Entry(staged=os.path.relpath(at_abs, self.root), origin=None,
                                  role="alias", sha_staged=file_hash(at_abs),
                                  alias_of=canonical.staged, note=note))

    def _flag(self, msg: str) -> None:
        if msg not in self.flags:
            self.flags.append(msg)
            log.warning("workspace: %s", msg)

    def stage(self, dwg: str, *, role: str = "target", nested: bool = True,
              hints: dict | None = None,
              lister: Callable[[str], list[Xref]] | None = None,
              reached: list | None = None) -> Entry:
        """Copy `dwg` in, and every xref it needs so that it resolves inside the workspace.

        `lister(staged_path)` returns a drawing's xrefs; the default asks the console, about ten
        seconds a drawing. `nested` follows xrefs of xrefs (attachments only: an overlay inside
        an xref is not loaded by AutoCAD either). `reached`, if given, collects the staged path
        of every canonical copy this drawing loads, itself included -- already staged or not.
        """
        if role not in ("target", "resolution"):
            raise Refused(f"role must be target or resolution, not {role!r}")
        lister = lister or (lambda p: list_xrefs(p, work_dir=os.path.join(self.root, "_runs")))
        try:
            top = self._stage_file(dwg, role)
            todo, seen = [(top, True)], set()
            while todo:
                host, is_top = todo.pop()
                if host.staged in seen:
                    continue
                seen.add(host.staged)
                if reached is not None and host.staged not in reached:
                    reached.append(host.staged)
                for x in lister(self.path(host)):
                    if not is_top and x.overlay:
                        continue
                    origin, how = resolve_xref(host.origin, x.path, self.job,
                                               skip_roots=[self.root], hints=hints)
                    if not _under(origin, self.job):
                        self._flag(f"xref {x.name!r} of {host.staged} is outside the job "
                                   f"({origin}); not staged, so it loads from there.")
                        continue
                    child = self._stage_file(origin, "resolution")
                    if reached is not None and child.staged not in reached:
                        reached.append(child.staged)
                    note = f"xref {x.name!r} of {host.staged} (saved as {x.path!r}, found by {how})"
                    if os.path.isabs(x.path) and _under(x.path, self.job):
                        self._flag(f"{note}: absolute path into the job, so the staged host will "
                                   "load the ORIGINAL file, not the scratch copy.")
                    elif not os.path.isabs(x.path):
                        self._place_alias(child, os.path.join(os.path.dirname(self.path(host)),
                                                              x.path), note)
                    if nested:
                        todo.append((child, False))
        finally:
            self.save()
        return top

    def refresh_aliases(self) -> list[str]:
        """Re-copy every alias from its canonical copy. Call before each run, so a host sees the
        current state of an xref edited in an earlier step. Returns the aliases refreshed."""
        done = []
        for e in self.entries:
            if e.role != "alias":
                continue
            src, dst = self.path(e.alias_of), self.path(e)
            if file_hash(src) != file_hash(dst):
                self._copy(src, dst)
                done.append(e.staged)
            e.sha_staged = file_hash(dst)
        self.save()
        return done

    # -- reporting ----------------------------------------------------------------------------
    def status(self) -> dict:
        """What changed in the workspace, and in the job, since staging. Flags first."""
        flags = list(self.flags)
        rows = []
        for e in self.entries:
            now = file_hash(self.path(e))
            row = {"staged": e.staged, "role": e.role, "edited": now != e.sha_staged}
            if e.role == "alias":
                canon = file_hash(self.path(e.alias_of))
                row["stale"] = canon != now
                if row["edited"] and not row["stale"]:
                    row["edited"] = False      # refreshed from its canonical copy: not an edit
                elif row["edited"]:
                    flags.append(f"ALIAS EDITED: {e.staged} is a copy of {e.alias_of} and was "
                                 "changed directly. That edit will not be promoted; make it in "
                                 "the canonical copy.")
            else:
                row["origin"] = e.origin
                row["origin_changed"] = file_hash(e.origin) != e.sha_staged
                if row["edited"] and e.role == "resolution":
                    flags.append(f"RESOLUTION FILE EDITED: {e.staged} was staged only so a "
                                 "target resolves. Re-stage it as a target if the edit is meant.")
                if row["edited"] and row["origin_changed"]:
                    flags.append(f"CONFLICT: {e.staged} was edited here AND its original changed "
                                 "since staging. Promoting it would overwrite that change.")
            rows.append(row)
        return {**({"flags": flags} if flags else {}), "ok": not flags, "root": self.root,
                "files": rows}

    def promotions(self) -> list[dict]:
        """Edited canonical copies and where each came from. A list for the user to act on:
        nothing here copies into the job."""
        st = {r["staged"]: r for r in self.status()["files"]}
        return [{"from": self.path(e), "to": e.origin, "role": e.role,
                 "conflict": st[e.staged]["origin_changed"]}
                for e in self.entries
                if e.role != "alias" and st[e.staged]["edited"]]
