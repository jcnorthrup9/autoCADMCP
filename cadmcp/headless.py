"""`cad_plan`, `cad_modify` and `cad_undo` with `backend="headless"`.

The live tools drive the AutoCAD the user has open. These drive `accoreconsole.exe` on a
**scratch copy** (`cadkit.workspace`), so the user keeps working while they run, and the
user's drawing is never the one written. `docs/headless/HANDOFF.md` is the why.

The invariants carry over, each in a headless form:

* **No write without a dry run (2).** `cad_plan` runs the writer on the staged copy without
  saving, and dumps the drawing before and after the body (`cadkit.entdump`): the per-handle
  difference is the plan. `cad_modify` runs gates 1-4, then the same script with a save, and
  matches the digest of what it actually did against the plan. That run *is* the write, so
  gate 5 comes after it: on a mismatch the copy is restored from its snapshot and the call
  refuses. Fail-closed, as on the live side.
* **Every write has a sidecar (1).** The ops are the dump diff, so they record what the
  drawing holds afterwards, not what the writer said it would do. There is no "SIDECAR
  INCOMPLETE" here because there is nothing unrecorded to find. What the dump does not
  cover (header variables, dictionaries, views) is not seen; `cadkit.entdump` lists it.
* **Undo (also 1).** A headless sidecar points at a byte copy of the scratch drawing taken
  before the run, and `cad_undo` restores it -- exact, where replaying LISP backwards would
  not be. It refuses if the copy has changed since, because a restore would throw that change
  away: undo later ops first.
* **The server never saves the user's drawing (8).** It saves the scratch copy, behind
  `cadkit.headless.guard_save`. Moving the edit into the job is the user's action; every
  `cad_modify` here returns the copy to make.
"""
from __future__ import annotations

import os
import shutil
import uuid

from cadkit import entdump, headless
from cadkit.headless import file_hash
from cadkit.log import get_logger
from cadkit.results import Refused
from cadkit.sidecar import Op, Sidecar, mark_undone, new_op_id
from cadkit.workspace import MANIFEST, Workspace, list_xrefs

from . import planstore

log = get_logger(__name__)

BACKEND = "headless"

#: Ops shown inline in a reply. A hatch rewrite can be hundreds; the sidecar holds them all.
SHOW_OPS = 200


# ------------------------------------------------------------------ the target
def _workspaces(session) -> str:
    return os.path.join(session.paths.scratch, "workspaces")


def _under(path: str, root: str) -> bool:
    path = os.path.normcase(os.path.abspath(path))
    root = os.path.normcase(os.path.abspath(root)).rstrip(os.sep)
    return path.startswith(root + os.sep)


def _containing_workspace(session, path: str) -> str | None:
    """The workspace root a path sits in, if it sits in one."""
    top = _workspaces(session)
    if not _under(path, top):
        return None
    d = os.path.dirname(os.path.abspath(path))
    while _under(d, top):
        if os.path.isfile(os.path.join(d, MANIFEST)):
            return d
        d = os.path.dirname(d)
    return None


def load_workspace(session, root: str) -> Workspace:
    root = os.path.abspath(root)
    if not _under(root, _workspaces(session)):
        raise Refused(f"{root} is not a workspace of this job: workspaces live under "
                      f"{_workspaces(session)}. Pass dwg= instead to stage a new one.")
    if not os.path.isfile(os.path.join(root, MANIFEST)):
        raise Refused(f"{root} has no {MANIFEST}; it is not a workspace.")
    return Workspace.load(root)


def _lister(session, ws: Workspace):
    run_dir = os.path.join(ws.root, "_runs")
    return lambda p: list_xrefs(p, work_dir=run_dir, cfg=session.cfg)


def resolve_target(session, dwg: str | None, workspace: str | None,
                   hints: dict | None = None, read_only: bool = False):
    """The workspace, and the staged drawing in it to run on.

    * `dwg` inside a workspace: that staged copy, which must be a target -- unless the run is
      `read_only` (a render), which may look at any staged copy.
    * `dwg` a job drawing: its copy in `workspace`, staged there if it is not yet; with no
      `workspace`, a new one is created. Staging copies every xref it needs too.
    * only `workspace`: its one target.

    Returns the workspace, the entry, the staged path, and notes for the reply's flags.
    """
    notes: list[str] = []
    if dwg and _containing_workspace(session, dwg):
        ws = load_workspace(session, _containing_workspace(session, dwg))
        entry = ws.entry_for_staged(dwg)
        if entry is None:
            raise Refused(f"{dwg} is in workspace {ws.root} but not in its manifest.")
    elif dwg:
        dwg = os.path.abspath(dwg)
        if not os.path.isfile(dwg):
            raise Refused(f"no such drawing: {dwg}")
        if workspace:
            ws = load_workspace(session, workspace)
            entry = ws.stage(dwg, role="target", hints=hints, lister=_lister(session, ws))
        else:
            others = holding(session, dwg)
            ws = Workspace.create(session.paths, os.path.splitext(os.path.basename(dwg))[0])
            log.info("headless: new workspace %s", ws.root)
            try:
                entry = ws.stage(dwg, role="target", hints=hints, lister=_lister(session, ws))
            except BaseException:
                #: A workspace that never staged is litter, and would show up in `holding`.
                shutil.rmtree(ws.root, ignore_errors=True)
                raise
            notes.append(f"NEW WORKSPACE {ws.root}: pass workspace= with that root to keep "
                         "working in it. Without it, every cad_plan(dwg=<job drawing>) stages a "
                         "fresh copy, and an edit made in an earlier one is not in it.")
            if others:
                notes.append(f"{len(others)} other workspace(s) already hold a copy of this "
                             f"drawing; the newest is {others[0]}.")
    elif workspace:
        ws = load_workspace(session, workspace)
        targets = [e for e in ws.entries if e.role == "target"]
        if len(targets) != 1:
            raise Refused(f"workspace {ws.root} has {len(targets)} targets; pass dwg= to say "
                          "which.", targets=[ws.path(e) for e in targets])
        entry = targets[0]
    else:
        raise Refused("backend='headless' needs dwg= (a job drawing to stage, or a staged copy) "
                      "or workspace=.",
                      fix="Pass dwg=<the job drawing>; a scratch workspace is made for it.")

    if read_only:
        return ws, entry, ws.path(entry), notes
    if entry.role == "alias":
        raise Refused(f"{entry.staged} is an alias copy of {entry.alias_of}, refreshed before "
                      "every run; an edit to it would be overwritten. Target the canonical copy.",
                      canonical=ws.path(entry.alias_of))
    if entry.role != "target":
        raise Refused(f"{entry.staged} was staged only so another drawing resolves. Pass its job "
                      f"path as dwg= with workspace= to stage it as a target.",
                      origin=entry.origin)
    return ws, entry, ws.path(entry), notes


def holding(session, origin: str) -> list[str]:
    """Workspaces that hold a copy of the job drawing `origin`, newest first."""
    top = _workspaces(session)
    if not os.path.isdir(top):
        return []
    out = []
    for name in sorted(os.listdir(top), reverse=True):
        root = os.path.join(top, name)
        if not os.path.isfile(os.path.join(root, MANIFEST)):
            continue
        try:
            if Workspace.load(root).entry_for_origin(origin):
                out.append(root)
        except (OSError, ValueError, KeyError):  # pragma: no cover - a damaged manifest
            continue
    return out


# ------------------------------------------------------------------ one run
def _lines(code: str) -> list[str]:
    return code.splitlines() or [""]


def run_with_dumps(session, ws: Workspace, staged: str, code: str, *, save: bool,
                   lib: list[str] | None = None):
    """Run `code` between two dumps. Returns the run and the ops it made.

    Raises Refused, with the run attached, if the run failed or a dump is unreadable: a
    diff of a failed run would be a plan for something that did not happen.
    """
    ws.refresh_aliases()
    run_dir = os.path.join(ws.root, "_runs")
    os.makedirs(run_dir, exist_ok=True)
    stem = os.path.join(run_dir, "dump_" + uuid.uuid4().hex[:8])
    pre, post = stem + ".pre", stem + ".post"
    #: Libraries go AFTER the first dump: if a library's top-level code touched the drawing,
    #: that is part of the measured change, not hidden before it.
    body = (entdump.DUMP_LISP + entdump.dump_call(pre) + list(lib or []) + _lines(code)
            + entdump.dump_call(post))
    r = headless.run(staged, body, save=save, scratch_root=ws.root, work_dir=run_dir,
                     cfg=session.cfg)
    try:
        if not r.ok:
            raise Refused("the headless run failed: " + "; ".join(r.flags),
                          run=run_summary(r))
        try:
            ops = entdump.diff(entdump.read(pre, source="dump before the body"),
                               entdump.read(post, source="dump after the body"))
        except Refused as ex:
            raise Refused(str(ex).removeprefix("REFUSED: "), run=run_summary(r)) from None
    finally:
        entdump.remove(pre)
        entdump.remove(post)
    return r, ops


def run_summary(r: headless.RunResult) -> dict:
    return {"status": r.status, "seconds": round(r.seconds, 1), "dwg_changed": r.changed,
            "log": r.log_text, "stdout_tail": r.stdout_tail, "script": r.script,
            **({"flags": r.flags} if r.flags else {})}


def counts(ops: list) -> dict:
    out = {"modify": 0, "create": 0, "delete": 0}
    for op in ops:
        out[op["kind"]] += 1
    return out


def _shown(ops: list) -> dict:
    if len(ops) <= SHOW_OPS:
        return {"ops": ops}
    return {"ops": ops[:SHOW_OPS], "ops_truncated": len(ops) - SHOW_OPS}


def _ws_info(ws: Workspace, entry) -> dict:
    st = ws.status()
    return {"root": ws.root, "staged": ws.path(entry), "origin": entry.origin,
            **({"flags": st["flags"]} if st.get("flags") else {})}


# ------------------------------------------------------------------ plan
def libraries(session, names) -> tuple[list[str], list[dict]]:
    return headless.library(list(names or []), session.cfg.lisp_dir)


def plan(session, code: str, dwg: str | None, workspace: str | None, intent: str,
         ttl_s: float | None, hints: dict | None = None, lisp: list | None = None) -> dict:
    ws, entry, staged, notes = resolve_target(session, dwg, workspace, hints)
    lib, manifest = libraries(session, lisp)
    r, ops = run_with_dumps(session, ws, staged, code, save=False, lib=lib)
    record = session.plans.save(code, staged, ops, intent=intent, skill_sha=session.gate.sha,
                                ttl=ttl_s, extra={"backend": BACKEND, "workspace": ws.root,
                                                  "lisp": manifest})
    flags: list[str] = []
    if not ops:
        flags.append("ZERO: this plan proposes no changes at all")
    info = _ws_info(ws, entry)
    flags += notes + info.get("flags", [])
    return {"plan_id": record["plan_id"], "plan_hash": record["plan_hash"],
            "ttl_s": record["ttl_s"], "ops_digest": record["ops_digest"],
            "backend": BACKEND, "counts": counts(ops), **_shown(ops),
            "log": r.log_text, "run": run_summary(r), "workspace": info,
            "next": "cad_modify(plan_id=..., plan_hash=..., code=<the same code>)",
            "flags": flags}


# ------------------------------------------------------------------ modify
def _restore(src: str, dst: str) -> None:
    #: copyfile, not copy2: the restored file gets a NEW mtime, so a plan made against the
    #: state being thrown away fails gate 4 instead of matching by accident.
    shutil.copyfile(src, dst)


def modify(session, record: dict, code: str, plan_hash: str | None, dwg: str | None) -> dict:
    plan_id = record["plan_id"]
    staged = dwg or record["target"]["dwg"]
    ws = load_workspace(session, record.get("workspace") or "")
    entry = ws.entry_for_staged(staged)
    if entry is None:
        raise Refused(f"{staged} is not in workspace {ws.root}.")
    if not record.get("ops"):
        raise Refused(f"plan {plan_id} proposes no changes; there is nothing to apply.")

    # Gates 1-4 now; gate 5 is the digest of the run itself, below.
    session.plans.claim(plan_id, code, staged, None, given_hash=plan_hash)
    planned_lib = record.get("lisp") or []
    lib, manifest = libraries(session, [m["name"] for m in planned_lib])
    for was, now in zip(planned_lib, manifest):
        if was["sha256"] != now["sha256"]:
            raise Refused(f"{now['name']} changed since plan {plan_id} was made; the plan "
                          "describes the old library. Re-plan.", library=now["path"])
    headless.guard_save(staged, ws.root)

    op_id = new_op_id()
    snap_dir = os.path.join(ws.root, "_snapshots")
    os.makedirs(snap_dir, exist_ok=True)
    snapshot = os.path.join(snap_dir, f"{op_id}__{os.path.basename(staged)}")
    shutil.copy2(staged, snapshot)
    sha_before = file_hash(staged)

    try:
        r, ops = run_with_dumps(session, ws, staged, code, save=True, lib=lib)
        planstore.match(record, ops)
    except Refused as ex:
        restored = file_hash(staged) != sha_before
        if restored:
            _restore(snapshot, staged)
        os.remove(snapshot)
        detail = dict(getattr(ex, "detail", {}))
        detail["restored"] = restored
        raise Refused(str(ex).removeprefix("REFUSED: ")
                      + (" The scratch copy was restored from its snapshot." if restored
                         else " The scratch copy is unchanged."), **detail) from None

    sha_after = file_hash(staged)
    sc = Sidecar(staged, tool="cad_modify", intent=record.get("intent", ""),
                 plan={"plan_id": plan_id, "plan_hash": record.get("plan_hash"),
                       "code": code, "code_sha256": record.get("code_sha256")},
                 op_id=op_id)
    sc.data["backend"] = BACKEND
    sc.data["headless"] = {"workspace": ws.root, "origin": entry.origin,
                           "snapshot": snapshot, "sha_before": sha_before,
                           "sha_after": sha_after}
    sc.target_stat()
    for op in ops:
        sc.add(op)
    verify = {"digest_matches_plan": True, "dwg_changed": sha_before != sha_after,
              "run": run_summary(r),
              "sheet_check": "not run: cad_check reads the live session, not a scratch copy"}
    sc.verify(**verify)
    sidecar_path = sc.write(session.paths.sidecars)
    session.plans.mark_claimed(plan_id, op_id)

    info = _ws_info(ws, entry)
    promote = ws.promotions()
    flags = [f"SAVED THE SCRATCH COPY {staged}, not the job drawing. To keep the edit, copy it "
             f"over {entry.origin} yourself -- that is the user's action, never the server's."]
    if any(p.get("conflict") for p in promote):
        flags.insert(0, "CONFLICT: a job drawing changed since it was staged; promoting the "
                        "copy would overwrite that change. See promote.")
    flags += info.get("flags", [])
    return {"ok": True, "op_id": op_id, "sidecar": sidecar_path, "backend": BACKEND,
            "counts": counts(ops), **_shown(ops), "verify": verify, "log": r.log_text,
            "workspace": info, "promote": promote,
            "undo": f"cad_undo(op_id={op_id!r})", "flags": flags}


# ------------------------------------------------------------------ render
def render(session, dwg: str | None, workspace: str | None, hints: dict | None = None,
           **kw) -> dict:
    """`cad_render` on a staged copy. Read-only: the console run never saves.

    A job drawing is staged first (with its xrefs) rather than opened where it is: the
    console writes a `.dwl` lock beside whatever it opens, and the job folder is not ours to
    write in. The renders go in the workspace's `_renders`, beside the copy they show.
    """
    from cadkit import headless_render

    ws, entry, staged, notes = resolve_target(session, dwg, workspace, hints, read_only=True)
    ws.refresh_aliases()
    out = headless_render.render(staged, os.path.join(ws.root, "_renders"),
                                 work_dir=os.path.join(ws.root, "_runs"), cfg=session.cfg,
                                 **kw)
    info = _ws_info(ws, entry)
    out["backend"] = BACKEND
    out["workspace"] = {**info, "role": entry.role}
    out["flags"] = notes + out.get("flags", []) + info.get("flags", [])
    return out


# ------------------------------------------------------------------ standards
def load_standards(session):
    """The office standards named by `cfg.standards`, or a refusal that says how to name them."""
    from cadkit import standards

    if not session.cfg.standards:
        raise Refused("no office standards are configured. Set `standards` in the job's "
                      "cadkit.toml, or CADKIT_STANDARDS, to the office's standards TOML (for PJC: "
                      "pjc_standards.toml in PJC STANDARDS LIBRARY/01 - CAD Standards).")
    return standards.load(session.cfg.standards)


def check_standards(session, dwg: str | None, workspace: str | None = None,
                    hints: dict | None = None) -> dict:
    """One drawing against the office standards, on a staged copy, in one console run.

    A drawing already in a workspace (or `workspace=`) is checked there, so an edited copy can
    be checked before it is promoted. A job drawing otherwise goes into a throwaway workspace
    that is removed afterwards: a check leaves nothing behind.
    """
    from cadkit import standards

    std = load_standards(session)
    throwaway = None
    if workspace or (dwg and _containing_workspace(session, dwg)):
        ws, entry, staged, notes = resolve_target(session, dwg, workspace, hints, read_only=True)
    else:
        if not dwg:
            raise Refused("the standards check needs dwg= (a job drawing or a staged copy) or "
                          "workspace=.")
        dwg = os.path.abspath(dwg)
        if not os.path.isfile(dwg):
            raise Refused(f"no such drawing: {dwg}")
        throwaway = Workspace.create(session.paths,
                                     os.path.splitext(os.path.basename(dwg))[0] + "_check")
        notes = []
    try:
        if throwaway is not None:
            ws = throwaway
            entry = ws.stage(dwg, role="target", hints=hints, lister=_lister(session, ws))
            staged = ws.path(entry)
        ws.refresh_aliases()
        dump, run = standards.collect(staged, work_dir=os.path.join(ws.root, "_runs"),
                                      cfg=session.cfg)
        result = standards.check(dump, std, session.cfg)
    finally:
        if throwaway is not None:
            shutil.rmtree(throwaway.root, ignore_errors=True)
    flags = list(notes) + standards.flags(result, std)
    if run.fonts:
        flags.append("FONTS MISSING ON THIS PC: "
                     + ", ".join(f"{m['missing']} -> {m['substitute'] or 'nothing'}"
                                 for m in run.fonts)
                     + ". A headless PDF of this drawing is refused until they are installed "
                       "or the styles converted.")
    return {"dwg": entry.origin or staged, "checked_copy": None if throwaway else staged,
            "standards": std.path, "standards_status": std.status, **result,
            **({"fonts_missing": run.fonts} if run.fonts else {}),
            "console_seconds": round(run.seconds, 1), "flags": flags}


# ------------------------------------------------------------------ compare
#: Overlays attached to one reply, changed sheets first. The rest keep their paths.
COMPARE_ATTACH = 4


def _sheet_origin(session, ws: Workspace, sheet: str) -> str:
    """A job drawing's path, from either its job path or its staged copy in `ws`."""
    sheet = os.path.abspath(sheet)
    if _containing_workspace(session, sheet):
        e = ws.entry_for_staged(sheet)
        if e is None or not e.origin:
            raise Refused(f"{sheet} is not a canonical copy in workspace {ws.root}; pass the "
                          "job drawing's own path.", sheet=sheet)
        return e.origin
    if not os.path.isfile(sheet):
        raise Refused(f"no such drawing: {sheet}")
    return sheet


def compare_sheets(session, workspace: str, sheets: list | None = None,
                   hints: dict | None = None, *, layout: str | None = None,
                   paper_window=None, dpi: int | None = None, html: bool = True,
                   attach: bool = True) -> dict:
    """Each sheet as the job has it (before) against the workspace's copy (after).

    The before comes from a fresh staging of the job's own files, in a baseline workspace
    that is thrown away afterwards; the after is the sheet staged into `workspace`, so it
    loads the edited copies of its xrefs. A sheet that is a target of the workspace is
    expected to change. Any other sheet is a SIDE-EFFECT check: it xrefs an edited file, and
    must come back at 0 regions.

    Refuses if an edited file's original changed since staging: the job copy would then not
    be the "before" the edit was made from (it may already be the edit, promoted).
    """
    import time

    from cadkit import compare, headless_render

    ws = load_workspace(session, workspace)
    st = ws.status()
    rows = {r["staged"]: r for r in st["files"]}
    edited = [e.staged for e in ws.entries if e.role != "alias" and rows[e.staged]["edited"]]
    moved = [e.staged for e in ws.entries
             if e.role != "alias" and rows[e.staged]["edited"] and rows[e.staged]["origin_changed"]]
    if moved:
        raise Refused("these edited files' originals have changed since they were staged, so "
                      "the job no longer holds the 'before' (was an edit promoted already?): "
                      + ", ".join(moved), changed=moved)
    flags: list[str] = []
    if not edited:
        flags.append("NOTHING IS EDITED in this workspace: every sheet should compare at 0. "
                     "That makes this run a control -- it proves the compare finds nothing "
                     "when there is nothing -- not a check of an edit.")
    if sheets:
        origins = [_sheet_origin(session, ws, s) for s in sheets]
    else:
        origins = [e.origin for e in ws.entries if e.role == "target"]
        if not origins:
            raise Refused(f"workspace {ws.root} has no targets; pass sheets=.")
    stamp = str(int(time.time() * 1000))
    out_dir = os.path.join(ws.root, "_compare", stamp)
    base = Workspace(root=os.path.join(ws.root, "_baseline_" + stamp), job=ws.job,
                     created=time.strftime("%Y-%m-%dT%H:%M:%S"))
    os.makedirs(base.root)
    base.save()
    results: list[dict] = []
    seconds: list[float] = []
    t0 = time.time()
    try:
        for origin in origins:
            reached: list[str] = []
            entry = ws.stage(origin, role="resolution", hints=hints,
                             lister=_lister(session, ws), reached=reached)
            ws.refresh_aliases()
            bentry = base.stage(origin, role="target", hints=hints, lister=_lister(session, base))
            for e in base.entries:
                mine = ws.entry_for_origin(e.origin) if e.origin else None
                if mine and mine.sha_staged != e.sha_staged and mine.staged not in edited:
                    flags.append(f"{e.staged} changed in the job since the workspace staged it; "
                                 "both sides load today's copy, so it is not part of the diff.")
            after_dwg, before_dwg = ws.path(entry), base.path(bentry)
            runs_a = os.path.join(ws.root, "_runs")
            runs_b = os.path.join(base.root, "_runs")
            if layout:
                names, extra = [layout], []
            else:
                la = headless_render.plotted(
                    headless_render.list_layouts(after_dwg, work_dir=runs_a, cfg=session.cfg),
                    session.cfg)
                lb = headless_render.plotted(
                    headless_render.list_layouts(before_dwg, work_dir=runs_b, cfg=session.cfg),
                    session.cfg)
                names = [n for n in la if n in lb]
                extra = ([f"layout(s) only after: {[n for n in la if n not in lb]}"]
                         if set(la) - set(lb) else []) + \
                        ([f"layout(s) only before: {[n for n in lb if n not in la]}"]
                         if set(lb) - set(la) else [])
                if not names:
                    #: An edited xref is a target too, and usually has only Model: it is seen
                    #: through the sheets that load it, so it is skipped, not refused.
                    flags.append(f"{os.path.basename(origin)}: no plotted layout on both sides "
                                 f"(after {la}, before {lb}); not compared. If it is an xref, "
                                 "name the sheets that load it in sheets=.")
                    continue
            role = "target" if entry.role == "target" else "side_effect"
            affected = [r for r in reached if r in edited]
            stem = os.path.splitext(os.path.basename(origin))[0]
            for name in names:
                #: "review": both sides substitute the same fonts on this PC, so the overlay is
                #: still a true diff. The renders are not deliverables, and the flag says so.
                kw = dict(layout=name, attach=False, cfg=session.cfg, fonts="review")
                rb = headless_render.render(before_dwg, out_dir, work_dir=runs_b,
                                            stem=f"{stem}_before", **kw)
                ra = headless_render.render(after_dwg, out_dir, work_dir=runs_a,
                                            stem=f"{stem}_after", **kw)
                seconds += rb["console_seconds"] + ra["console_seconds"]
                c = compare.compare(rb["pdf"], ra["pdf"], out_dir, paper_window=paper_window,
                                    dpi=dpi, title=f"{os.path.basename(origin)} / {name}",
                                    html=html, attach=attach, cfg=session.cfg, stem=stem)
                rf = list(extra) + c.pop("flags")
                lost = {m["missing"] for m in rb.get("fonts_missing", []) + ra.get("fonts_missing", [])}
                if lost:
                    rf.append(f"fonts missing on this PC ({', '.join(sorted(lost))}): the overlay "
                              "is valid (both sides substitute alike), but neither render is a "
                              "deliverable")
                if role == "side_effect" and edited and not affected:
                    rf.append("this sheet loads none of the edited files, so it could only "
                              "come back 0; it checks nothing about the edit.")
                if role == "side_effect" and c["count"]:
                    rf.append(f"SIDE EFFECT: {c['count']} changed region(s) on a sheet that "
                              f"was not a target. Look at each before promoting {affected}.")
                if role == "target" and edited and not c["count"]:
                    rf.append(f"the edit does not show on {name!r}: 0 regions on a target.")
                results.append({"sheet": origin, "layout": name, "role": role,
                                "loads_edited": affected, "media": ra["media"], **c,
                                "flags": rf})
    finally:
        shutil.rmtree(base.root, ignore_errors=True)

    if not results:
        raise Refused("nothing was compared: none of the sheets has a plotted layout. Name "
                      "the sheets that show the edit in sheets=.", flags=flags)
    #: Changed sheets' pictures first; the cap keeps a many-sheet reply sendable.
    sent = 0
    for r in sorted(results, key=lambda r: -r["count"]):
        att = r.get("attach")
        if not att:
            continue
        if att.get("attachable") and sent < COMPARE_ATTACH and (r["count"] or not sent):
            sent += 1
        else:
            att["attachable"] = False
            att.setdefault("why", f"only {COMPARE_ATTACH} overlays go inline per reply; "
                                  "the PNG and the viewer are on disk.")
    side = [r for r in results if r["role"] == "side_effect"]
    out = {"backend": BACKEND, "workspace": ws.root, "edited": edited, "out_dir": out_dir,
           "compares": results, "console_seconds": round(sum(seconds), 1),
           "seconds": round(time.time() - t0, 1)}
    if side:
        out["side_effects_clear"] = all(r["count"] == 0 and r["zero_is_meaningful"]
                                        for r in side)
    for r in results:
        flags += [f"{os.path.basename(r['sheet'])} / {r['layout']}: {f}" for f in r["flags"]]
    out["verdict"] = "; ".join(f"{os.path.basename(r['sheet'])} / {r['layout']} ({r['role']}): "
                               f"{r['verdict']}" for r in results)
    out["flags"] = list(dict.fromkeys(flags))
    return out


# ------------------------------------------------------------------ undo
def _inverse(ops: list) -> list:
    """The ops that describe going back, for the undo's own sidecar."""
    out = []
    for op in reversed(ops):
        meta = {"layer": op.get("layer"), "type": op.get("type"), "from_op": op.get("i")}
        if op["kind"] == "modify":
            out.append(Op.modify(op["handle"], op.get("after") or {}, op.get("before") or {},
                                 **meta))
        elif op["kind"] == "create":
            meta["layer"] = meta["layer"] or ""
            out.append(Op.delete(op["handle"], (op.get("after") or {}).get("spec"), **meta))
        elif op["kind"] == "delete":
            meta["layer"] = meta["layer"] or ""
            out.append(Op.create(op["handle"], (op.get("before") or {}).get("restore"), **meta))
    return out


def undo(session, data: dict, path: str, dry: bool) -> dict:
    """Put the scratch copy back the way it was before `data`'s run."""
    h = data.get("headless") or {}
    staged = data["target"]["dwg"]
    snapshot = h.get("snapshot")
    if not snapshot or not os.path.isfile(snapshot):
        raise Refused(f"the snapshot for {data['op_id']} is gone ({snapshot}); a headless op "
                      "is undone by restoring it, so this one cannot be.")
    now = file_hash(staged)
    if now != h.get("sha_after"):
        raise Refused(
            f"{os.path.basename(staged)} has changed since {data['op_id']} -- another edit "
            "came after it. Restoring the snapshot would throw that edit away. Undo the later "
            "ops first, newest first.", staged=staged)
    ws_root = h.get("workspace") or os.path.dirname(staged)
    headless.guard_save(staged, ws_root)

    out: dict = {"undoes": data["op_id"], "dry": dry, "backend": BACKEND,
                 "restores": {"dwg": staged, "from": snapshot, "sha": h.get("sha_before")},
                 "counts": counts(data.get("ops", [])), "source_sidecar": path}
    if dry:
        out["flags"] = ["DRY RUN - nothing was changed. Re-run with dry=False to restore the "
                        "scratch copy from its snapshot."]
        return out

    op_id = new_op_id()
    keep = os.path.join(os.path.dirname(snapshot), f"{op_id}__{os.path.basename(staged)}")
    shutil.copy2(staged, keep)
    _restore(snapshot, staged)
    restored = file_hash(staged)
    if restored != h.get("sha_before"):  # pragma: no cover - a copy that did not copy
        _restore(keep, staged)
        raise Refused("the restored copy does not match the snapshot's recorded hash; put the "
                      "edited copy back. Nothing changed.")

    sc = Sidecar(staged, tool="cad_undo", kind="undo", undoes=data["op_id"],
                 intent=f"reverse {data['op_id']}", op_id=op_id)
    sc.data["backend"] = BACKEND
    sc.data["headless"] = {"workspace": ws_root, "origin": h.get("origin"), "snapshot": keep,
                           "sha_before": now, "sha_after": restored}
    sc.target_stat()
    for op in _inverse(data.get("ops", [])):
        sc.add(op)
    sc.verify(restored_from=snapshot, sha_matches=True)
    out["sidecar"] = sc.write(session.paths.sidecars)
    mark_undone(path, op_id)
    out["op_id"] = op_id
    out["flags"] = [f"restored the scratch copy {staged}; the job drawing was never touched."]
    return out
