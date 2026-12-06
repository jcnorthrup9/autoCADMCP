"""The eight tools. MCP_DESIGN §3.

Small, verb-shaped, script-in. **Not** a 1:1 mirror of the COM object model -- the charter's
§6 rules that out explicitly, and it is right: `AcadBlockReference.InsertionPoint` as a tool is
a worse pywin32.

The order is the pyrevit shape, which is validated and worth copying almost exactly:

    cad_context  ->  cad_get_skill  ->  cad_query / cad_plan -> cad_modify  ->  cad_render

Every tool returns the same envelope, so a refusal is data rather than a crash:

    {"ok": bool, "flags": [...], "refused": null | "...", "fix": null | "...", ...}

Refusals carry a `fix` because friction is only valuable if it points somewhere. MCP_DESIGN
§8.4's bias was "refuse hard and early", and this follows it.
"""
from __future__ import annotations

import os
import traceback
from typing import Any

from cadkit import com, dbx, render as rnd, sheet as sht, state as st
from cadkit.config import Config, load as load_config
from cadkit.log import get_logger
from cadkit.paths import Paths
from cadkit.results import Refused, Result
from cadkit.sidecar import Op, Sidecar, mark_undone, may_delete, ops_digest, read as read_sidecar, reverse

from . import headless as hl, planstore, recorder, sandbox, skill

log = get_logger(__name__)

SKILLS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skills")


class Session:
    """Everything one stdio conversation needs. Built once, lazily."""

    def __init__(self, job: str | None = None):
        self.paths = Paths(job=job).ensure()
        self.cfg: Config = load_config(self.paths.job)
        self.plans = planstore.PlanStore(self.paths.plans, ttl=self.cfg.plan_ttl)
        self.gate = skill.SkillGate(required=self.cfg.require_skill)
        self._book: skill.Playbook | None = None

    @property
    def book(self) -> skill.Playbook:
        if self._book is None:
            self._book = skill.load(SKILLS_DIR, self.paths.job)
        return self._book

    def doc(self, dwg: str | None = None) -> Any:
        """The target drawing: the one named, or the active one."""
        if dwg:
            return com.get_doc(os.path.abspath(dwg), open_if_needed=False)
        app = com.acad()
        return com.retry(lambda: app.ActiveDocument)


def envelope(fn):
    """Turn a refusal into a payload, and anything else into one too."""
    def wrapper(*args, **kwargs) -> dict:
        try:
            out = fn(*args, **kwargs)
            out.setdefault("ok", True)
            out.setdefault("refused", None)
            return out
        except Refused as ex:
            log.warning("%s refused: %s", fn.__name__, ex)
            return {"ok": False, "refused": str(ex),
                    "fix": getattr(ex, "detail", {}).get("fix"),
                    "detail": {k: v for k, v in getattr(ex, "detail", {}).items()
                               if k != "fix"}}
        except Exception as ex:  # pragma: no cover - surfaced, never swallowed
            log.error("%s failed: %s", fn.__name__, ex)
            return {"ok": False, "refused": f"{type(ex).__name__}: {ex}",
                    "traceback": traceback.format_exc(limit=6)}
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


# ====================================================================== 1. context
@envelope
def cad_context(session: Session, dwg: str | None = None,
                check_disk: str | bool = "active") -> dict:
    """What is open, dirty, and quiescent. The mandatory first call.

    Invariant 4 is the point: the `Saved` flag describes the SESSION, the ObjectDBX read
    describes the FILE, and both are returned with `authority` saying so. Reading `Saved` and
    calling it "is my edit saved" is PLAYBOOK 42's failure.

    `check_disk` defaults to `"active"`, not `"all"`: a DBX open costs ~3s, so checking ten
    documents would make the mandatory first call feel broken. Pass `"all"` when it matters.
    """
    probe = com.quiescent()
    out: dict = {"acad": probe, "job": {
        "root": session.paths.job, "scratch": session.paths.scratch,
        "sidecars": session.paths.sidecars, "plans": session.paths.plans}}
    flags: list = []
    if not probe["reachable"]:
        flags.append("AutoCAD is not reachable; every other tool will refuse")
        #: Which kind of unreachable, when COM said. "Not reachable" has meant three
        #: different things, and one of them was our own uninitialised thread.
        if probe.get("fix"):
            flags.append(probe["fix"])
        out["fix"] = probe.get("fix")
        out["flags"] = flags
        return out
    if probe["quiescent"] is False:
        flags.append("AutoCAD is mid-command; calls will be retried but may still refuse")

    app = com.acad()
    docs: list = []
    for d in com.robust(lambda: list(app.Documents)):
        try:
            name = d.FullName
        except Exception:  # pragma: no cover
            continue
        row: dict = {"dwg": name, "basename": os.path.basename(name),
                     "layouts": [l.Name for l in com.plotted_layouts(d, session.cfg)]}
        try:
            row["saved_flag"] = bool(d.Saved)
        except Exception:  # pragma: no cover
            row["saved_flag"] = None
        want_disk = (check_disk == "all"
                     or (check_disk in ("active", True)
                         and probe.get("active")
                         and os.path.normcase(probe["active"]) == os.path.normcase(name)))
        if want_disk and os.path.exists(name):
            try:
                row["on_disk"] = dbx.saved_state(name, d, session.cfg)["file"]
            except Refused as ex:
                row["on_disk"] = {"error": str(ex)}
        row["authority"] = ("saved_flag describes the SESSION, not the file: a pan clears it "
                            "and a COM edit can leave it set. on_disk describes the FILE.")
        docs.append(row)

    out["documents"] = docs
    out["active"] = probe.get("active")
    if not docs:
        flags.append("no documents open")
    out["skill"] = {"required": skill.CORE_NAME, "fetched": skill.CORE_NAME in session.gate.fetched,
                    "sha256": session.gate.sha}
    if not out["skill"]["fetched"]:
        flags.append(f"call cad_get_skill('{skill.CORE_NAME}') before any write tool")
    out["flags"] = flags
    return out


# ====================================================================== 2. get_skill
@envelope
def cad_get_skill(session: Session, name: str | None = None,
                  sections: list | None = None, topic: str | None = None,
                  scope: str = "all", full: bool = False) -> dict:
    """Serve the playbook: the index by default, bodies on request.

    See `cadmcp.skill` for why the default is the index rather than the corpus -- a mandatory
    first call that serves 20k tokens spends the budget it exists to protect.
    """
    book = session.book
    out: dict = {"skill": {"name": skill.CORE_NAME, "source": os.path.basename(book.source),
                           "sha256": book.sha256, "sections": len(book.order),
                           "chars": book.total_chars()}}
    session.gate.mark(skill.CORE_NAME, book.sha256)

    if full:
        if str(full).lower() != "true" and full is not True:  # pragma: no cover
            raise Refused("full must be an explicit true")
        out["sections"] = book.index()
        out["markdown"] = book.text
        out["flags"] = [f"served the whole corpus ({book.total_chars()} chars); prefer "
                        "sections or topic"]
        return out

    if sections:
        out["sections"] = book.get(list(sections))
        return out
    if topic:
        hits = book.search(topic)
        out["sections"] = hits
        out["flags"] = [] if hits else [f"ZERO: nothing in the playbook matches {topic!r}"]
        return out

    out["index"] = book.index(scope)
    out["how"] = ("Pass sections=['20','41'] or sections=['count-ink-never-bounding-boxes'] "
                  "for bodies, or topic='viewport scale'. Sections marked scope='job' carry "
                  "measurements true of one specific drawing set -- useful, but not general.")
    return out


# ====================================================================== 3. query
@envelope
def cad_query(session: Session, code: str, dwg: str | None = None,
              layout: str | None = None, limit: int = 500) -> dict:
    """Run a read-only snippet and return structured rows.

    One tool, not fifty: this replaces the plumbing of ~362 read-only scripts. `ops` is absent
    from the namespace, so there is nothing to mutate through.
    """
    doc = session.doc(dwg)
    lay = rnd.resolve_layout(doc, layout, session.cfg) if layout else None
    ns = sandbox.build(doc, session.cfg, layout=lay, recorder=None)
    before_saved = _saved(doc)

    result = sandbox.run(code, ns, label="<cad_query>")

    out = result.to_dict()
    if len(result.rows) > limit:
        out["rows"] = result.rows[:limit]
        out["truncated"] = len(result.rows) - limit
    #: A query that dirtied the drawing is a bug in the snippet, and a silent one.
    if before_saved is True and _saved(doc) is False:
        out.setdefault("flags", []).insert(
            0, "this query left the drawing DIRTY -- cad_query must not mutate. Use "
               "cad_plan/cad_modify, which record what they change.")
        out["ok"] = False
    out["dwg"] = com.retry(lambda: doc.FullName)
    return out


def _saved(doc: Any) -> bool | None:
    try:
        return bool(doc.Saved)
    except Exception:  # pragma: no cover
        return None


# ====================================================================== 4. plan
BACKENDS = ("live", hl.BACKEND)


def _backend(backend: str | None) -> str:
    b = (backend or "live").strip().lower()
    if b not in BACKENDS:
        raise Refused(f"backend must be one of {BACKENDS}, not {backend!r}")
    return b


@envelope
def cad_plan(session: Session, code: str, dwg: str | None = None,
             layout: str | None = None, intent: str = "", ttl_s: float | None = None,
             backend: str = "live", workspace: str | None = None,
             xref_hints: dict | None = None, lisp: list | None = None) -> dict:
    """Run a writer in dry mode: return the proposed diff, write nothing."""
    session.gate.require("cad_plan")
    if _backend(backend) == hl.BACKEND:
        if layout:
            raise Refused("layout= is a live-backend argument; a headless script picks its "
                          "layout itself, e.g. (setvar \"CTAB\" \"A3.1\").")
        return hl.plan(session, code, dwg, workspace, intent, ttl_s, xref_hints, lisp)
    if workspace or xref_hints or lisp:
        raise Refused("workspace=, xref_hints= and lisp= are for backend='headless'; the live "
                      "backend edits the drawing open in AutoCAD.")
    doc = session.doc(dwg)
    path = com.retry(lambda: doc.FullName)
    lay = rnd.resolve_layout(doc, layout, session.cfg) if layout else None

    rec = recorder.Recorder(doc, apply=False, space=lay.Block if lay else None)
    result = sandbox.run(code, sandbox.build(doc, session.cfg, layout=lay, recorder=rec),
                         label="<cad_plan>")

    record = session.plans.save(code, path, rec.ops, intent=intent,
                               skill_sha=session.gate.sha, ttl=ttl_s)
    out = {
        "plan_id": record["plan_id"], "plan_hash": record["plan_hash"],
        "ttl_s": record["ttl_s"], "ops_digest": record["ops_digest"],
        "counts": rec.summary(), "ops": rec.ops,
        "not_placed": rec.refusals,
        "query": result.to_dict(),
        "next": "cad_modify(plan_id=..., plan_hash=..., code=<the same code>)",
    }
    flags = list(result.flags)
    if not rec.ops:
        flags.insert(0, "ZERO: this plan proposes no changes at all")
    if rec.refusals:
        flags.append(f"{len(rec.refusals)} target(s) were considered and refused -- read "
                     "not_placed before applying")
    out["flags"] = flags
    return out


def sheet_setup_ops(applied_ops: list) -> list[str]:
    """One loud line per applied write that changes how a layout PLOTS.

    A module-level function beside `mismatches` and for the same reason: the regression has to
    be catchable on a machine with no AutoCAD. Only `applied` ops, so a `cad_plan` dry run
    does not warn about a change it did not make.
    """
    out: list[str] = []
    for op in applied_ops:
        if op.get("kind") != "modify" or op.get("object") not in recorder.NON_GRAPHICAL:
            continue
        if op.get("applied") is False:
            continue
        before, after = op.get("before") or {}, op.get("after") or {}
        moved = [f"{k}: {before.get(k)!r} -> {after[k]!r}"
                 for k in after if before.get(k) != after[k]]
        if not moved:
            continue
        where = op.get("name") or f"handle {op.get('handle')}"
        out.append(f"SHEET SETUP CHANGED on {where!r}: " + "; ".join(moved)
                   + ". This changes how the sheet PLOTS, not what is drawn on it -- "
                     "re-render before you trust it, and the change is undoable.")
    return out


def mismatches(applied_ops: list, reread_ops: list) -> list[dict]:
    """Properties the drawing does not hold the recorded value for. Invariant 1's teeth.

    `applied_ops` are what was written and recorded; `reread_ops` come from re-running the
    writer in dry mode afterwards, whose `before` values are **the live drawing now**. So the
    comparison is `recorded after` against `live now`, per handle and property.

    **Not against the dry run's own proposal.** That was the first implementation and it was
    wrong twice over.

    It cried wolf. Asking "would re-running this writer propose more work?" answers yes for
    any writer that is not idempotent -- append to a string, increment a number, nudge by a
    delta, renumber a sequence -- so a live `TextString + marker` reported SIDECAR INCOMPLETE
    on a write that had landed perfectly. A guard that fires on correct work is worse than a
    narrower one, because it teaches a caller to ignore the one flag that matters most.

    And it did not catch what it was aimed at. The case it was meant to find is a snippet
    assigning a property directly, behind `ops` -- but a property the writer never touches
    does not appear in the re-run's ops either, so there was nothing to compare. What is
    genuinely detectable is the claim the sidecar makes: that these handles hold these values.
    This checks exactly that, and `docs/INVARIANTS.md` says plainly what it does not cover.

    Only `modify` ops participate: a `create` has no `before`, and a `delete`'s `before` is a
    restore spec rather than a set of property values.
    """
    recorded: dict = {}
    for op in applied_ops:
        if op.get("kind") != "modify":
            continue
        for prop, value in (op.get("after") or {}).items():
            recorded[(op.get("handle"), prop)] = value

    found: list[dict] = []
    for op in reread_ops:
        if op.get("kind") != "modify":
            continue
        handle = op.get("handle")
        for prop, live_value in (op.get("before") or {}).items():
            key = (handle, prop)
            if key in recorded and live_value != recorded[key]:
                found.append({"handle": handle, "property": prop,
                              "recorded": recorded[key], "found": live_value})
    return found


# ====================================================================== 5. modify
@envelope
def cad_modify(session: Session, plan_id: str, code: str, plan_hash: str | None = None,
               dwg: str | None = None, layout: str | None = None,
               verify_render: bool = False, backend: str | None = None) -> dict:
    """Apply a change. Always emits a sidecar. Refuses without a matching plan.

    The backend is the plan's: a plan made headless is applied headless. Passing a
    different `backend` is refused rather than reinterpreted.
    """
    session.gate.require("cad_modify")
    planned = session.plans.load(plan_id).get("backend", "live")
    if backend is not None and _backend(backend) != planned:
        raise Refused(f"plan {plan_id} was made with backend={planned!r}, not {backend!r}. "
                      "Apply it with the backend that planned it, or re-plan.")
    if planned == hl.BACKEND:
        if layout or verify_render:
            raise Refused("layout= and verify_render= are live-backend arguments.")
        return hl.modify(session, session.plans.load(plan_id), code, plan_hash, dwg)
    doc = session.doc(dwg)
    path = com.retry(lambda: doc.FullName)
    lay = rnd.resolve_layout(doc, layout, session.cfg) if layout else None
    space = lay.Block if lay else None

    #: Gate 5: re-derive the plan against the live drawing before trusting the stored one.
    dry = recorder.Recorder(doc, apply=False, space=space)
    sandbox.run(code, sandbox.build(doc, session.cfg, layout=lay, recorder=dry),
                label="<cad_modify dry>")
    if session.cfg.require_plan:
        record = session.plans.claim(plan_id, code, path, dry.ops, given_hash=plan_hash)
    else:  # pragma: no cover - tests only
        record = {"plan_id": plan_id, "plan_hash": plan_hash, "intent": ""}

    live = recorder.Recorder(doc, apply=True, space=space)
    result = sandbox.run(code, sandbox.build(doc, session.cfg, layout=lay, recorder=live),
                         label="<cad_modify>")
    com.regen(doc)

    sc = Sidecar(path, tool="cad_modify", intent=record.get("intent", ""),
                 plan={"plan_id": record.get("plan_id"),
                       "plan_hash": record.get("plan_hash"),
                       "code": code, "code_sha256": record.get("code_sha256")})
    sc.target_stat()
    for op in live.ops:
        sc.add(op)

    verify: dict = {"sheet_check": None, "unrecorded": [], "mismatched": []}
    #: Invariant 1's honest half: read the drawing back and check it holds what the sidecar
    #: says. A fresh dry run is how the values are re-read, because it goes through the same
    #: namespaced property reader the write did -- `mismatches` is what interprets them.
    after = recorder.Recorder(doc, apply=False, space=space)
    try:
        sandbox.run(code, sandbox.build(doc, session.cfg, layout=lay, recorder=after),
                    label="<cad_modify verify>")
        verify["mismatched"] = mismatches(live.ops, after.ops)
        verify["unrecorded"] = sorted({m["handle"] for m in verify["mismatched"]})
    except Refused as ex:  # pragma: no cover
        verify["verify_error"] = str(ex)

    check = sht.check(doc, cfg=session.cfg)
    verify["sheet_check"] = "PASS" if check.ok else check.flags

    if verify_render:
        try:
            verify["render"] = rnd.render(doc, session.paths.scratch,
                                          layout=lay.Name if lay else None,
                                          cfg=session.cfg, measure_ink=True, stem="verify")
        except Refused as ex:
            verify["render"] = {"refused": str(ex)}

    sc.verify(**verify)
    sidecar_path = sc.write(session.paths.sidecars)
    if session.cfg.require_plan:
        session.plans.mark_claimed(plan_id, sc.op_id)

    flags = list(result.flags)
    ok = True
    if verify["mismatched"]:
        detail = "; ".join(
            f"{m['handle']}.{m['property']}: recorded {m['recorded']!r}, drawing holds "
            f"{m['found']!r}" for m in verify["mismatched"][:5])
        flags.insert(0, f"SIDECAR INCOMPLETE: {detail}. The drawing does not hold what was "
                        "recorded, so something changed it outside ops. The sidecar was "
                        "still written, so this is undoable.")
        ok = False
    #: A sheet-setup write is announced, loudly and first. This is the README's second scar:
    #: the plot routine answered the paper-size prompt with "", the default became Letter
    #: after an OS reinstall, and every 36x24 sheet came back 11x8.5 with the plan missing --
    #: while the plot SUCCEEDED. A change to the device, the media or the plot style table is
    #: that same class of change, so it does not get to scroll past as one op among many.
    for op in sheet_setup_ops(live.ops):
        flags.insert(0, op)
    if check.flags:
        flags.append(f"cad_check now reports {len(check.flags)} problem(s)")

    return {"ok": ok, "op_id": sc.op_id, "sidecar": sidecar_path,
            "counts": live.summary(), "applied": live.ops, "verify": verify,
            "undo": f"cad_undo(op_id={sc.op_id!r})", "flags": flags,
            "not_placed": live.refusals}


# ====================================================================== 6. undo
@envelope
def cad_undo(session: Session, op_id: str | None = None, sidecar: str | None = None,
             dry: bool = True, dwg: str | None = None) -> dict:
    """Replay a sidecar backwards. Dry by default, like every writer in the source."""
    path = sidecar or _find_sidecar(session.paths.sidecars, op_id)
    data = read_sidecar(path)
    if data.get("undo", {}).get("status") == "undone":
        raise Refused(f"{data['op_id']} was already undone by "
                      f"{data['undo'].get('undone_by')}")
    if data.get("backend") == hl.BACKEND:
        if dwg:
            raise Refused("a headless op is undone on the scratch copy it was made on; "
                          "do not pass dwg=.")
        return hl.undo(session, data, path, dry)

    target = dwg or data["target"]["dwg"]
    doc = com.get_doc(os.path.abspath(target), open_if_needed=False)
    ops = reverse(data)

    rows: list = []
    counts = {"restored": 0, "deleted": 0, "recreated": 0, "skipped": 0}
    rec = recorder.Recorder(doc, apply=not dry)

    for op in ops:
        handle = op.get("handle")
        try:
            entity = com.retry(lambda: doc.HandleToObject(handle)) if handle else None
        except Exception:
            #: The source's undo() skips vanished handles rather than failing. That is right:
            #: a handle the user already deleted is not an error, it is nothing to do.
            rows.append({"handle": handle, "result": "skipped",
                         "why": "handle no longer exists"})
            counts["skipped"] += 1
            continue

        try:
            if op["kind"] == "modify":
                rec.modify(entity, op["after"], from_op=op.get("from_op"))
                rows.append({"handle": handle, "result": "restored"})
                counts["restored"] += 1
            elif op["kind"] == "delete":
                current = str(com.retry(lambda: entity.Layer))
                may_delete({"handle": handle, "layer": op.get("layer")},
                           session.cfg.undo_ok_layers, current_layer=current)
                if not dry:
                    com.retry(lambda: entity.Delete())
                rows.append({"handle": handle, "result": "deleted", "layer": current})
                counts["deleted"] += 1
            elif op["kind"] == "create":
                spec = op.get("after")
                if not spec:
                    rows.append({"handle": handle, "result": "skipped",
                                 "why": "no restore spec was recorded"})
                    counts["skipped"] += 1
                    continue
                rec.create(spec, from_op=op.get("from_op"))
                rows.append({"result": "recreated", "spec": spec.get("kind")})
                counts["recreated"] += 1
        except Refused as ex:
            rows.append({"handle": handle, "result": "refused", "why": str(ex)})
            counts["skipped"] += 1

    out: dict = {"undoes": data["op_id"], "dry": dry, "counts": counts, "rows": rows,
                 "source_sidecar": path}
    if dry:
        out["flags"] = ["DRY RUN - nothing was changed. Re-run with dry=False to apply."]
        return out

    com.regen(doc)
    sc = Sidecar(target, tool="cad_undo", kind="undo", undoes=data["op_id"],
                 intent=f"reverse {data['op_id']}")
    sc.target_stat()
    for op in rec.ops:
        sc.add(op)
    check = sht.check(doc, cfg=session.cfg)
    sc.verify(sheet_check="PASS" if check.ok else check.flags)
    out["sidecar"] = sc.write(session.paths.sidecars)
    mark_undone(path, sc.op_id)
    out["op_id"] = sc.op_id
    out["flags"] = list(check.flags)
    return out


def _find_sidecar(sidecar_dir: str, op_id: str | None) -> str:
    if not op_id:
        raise Refused("pass op_id or sidecar")
    for root, _dirs, files in os.walk(sidecar_dir):
        for name in files:
            if name.startswith(op_id) and name.endswith(".json"):
                return os.path.join(root, name)
    raise Refused(f"no sidecar for op_id {op_id!r} under {sidecar_dir}")


# ====================================================================== 7. render
@envelope
def cad_render(session: Session, dwg: str | None = None, layout: str | None = None,
               paper_window: list | None = None, dpi: int | None = None,
               media: str | None = None, measure_ink: bool = False,
               attach: bool = True, model_window: list | None = None,
               backend: str = "live", workspace: str | None = None,
               xref_hints: dict | None = None, fonts: str = "refuse") -> dict:
    """Plot a layout to PNG and prove the page size. Invariant 3.

    `attach` only prepares the send-sized copy and says whether it may be sent; the adapter in
    `cadmcp.__main__` is what turns it into an image block, because only the adapter knows
    about the wire.
    """
    if _backend(backend) == hl.BACKEND:
        if media:
            raise Refused("media= is a live-backend argument: the headless export plots with "
                          "the layout's own page setup, and the page size is asserted after.")
        out = hl.render(session, dwg, workspace, xref_hints, layout=layout,
                        paper_window=paper_window, model_window=model_window, dpi=dpi,
                        measure_ink=measure_ink, attach=attach, fonts=fonts)
    else:
        if workspace or xref_hints:
            raise Refused("workspace= and xref_hints= are for backend='headless'; the live "
                          "backend plots the drawing open in AutoCAD.")
        doc = session.doc(dwg)
        out = rnd.render(doc, session.paths.scratch, layout=layout,
                         paper_window=paper_window, dpi=dpi, media=media,
                         measure_ink=measure_ink, cfg=session.cfg, attach=attach,
                         model_window=model_window)
    out["flags"] = list(out.get("flags") or [])
    if model_window is not None:
        #: Say which viewport and which sheet, unasked. A model crop that came out wrong is
        #: almost always the right inches of the wrong view, and this is the only record of
        #: which view it was.
        out["flags"].append("cropped through viewport " + out["through"]["describes"])
    if session.cfg.standards and out.get("pdf_fonts"):
        std = hl.load_standards(session)
        odd = [f for f in out["pdf_fonts"] if not std.pdf_font_ok(f)]
        if odd:
            out["flags"].append(f"STANDARDS: the PDF uses non-Arial fonts {odd} (Office "
                                "Standards 2, step 2)")
    if measure_ink and out.get("clear") is True:
        out["flags"].append("this window is CLEAR (ink below threshold)")
    att = out.get("attach") or {}
    if att and not att.get("attachable"):
        out["flags"].append("the image is NOT inline: " + att.get("why", "too large"))
    return out


# ====================================================================== 7b. compare
def _compare_dir(session: Session, after: str) -> str:
    """Beside the after render if that is in our scratch; else the scratch's `_compare`.
    Never the job folder."""
    d = os.path.dirname(os.path.abspath(after))
    scratch = os.path.abspath(session.paths.scratch)
    if os.path.normcase(d + os.sep).startswith(os.path.normcase(scratch.rstrip(os.sep) + os.sep)):
        return d
    return os.path.join(scratch, "_compare")


@envelope
def cad_compare(session: Session, before: str | None = None, after: str | None = None,
                workspace: str | None = None, sheets: list | None = None,
                layout: str | None = None, paper_window: list | None = None,
                dpi: int | None = None, title: str | None = None, html: bool = True,
                attach: bool = True, xref_hints: dict | None = None) -> dict:
    """Before/after overlay: two PDFs, or a workspace's sheets against the job's."""
    from cadkit import compare as cmp

    if workspace:
        if before or after:
            raise Refused("pass before=/after= (two PDFs) or workspace= (render and compare "
                          "its sheets), not both.")
        out = hl.compare_sheets(session, workspace, sheets, xref_hints, layout=layout,
                                paper_window=paper_window, dpi=dpi, html=html, attach=attach)
    else:
        if not (before and after):
            raise Refused("cad_compare needs before= and after= (PDFs, e.g. two cad_render "
                          "'pdf' paths), or workspace= to render and compare its sheets.")
        if sheets or layout or xref_hints:
            raise Refused("sheets=, layout= and xref_hints= are for workspace=; with two "
                          "PDFs there is nothing to render.")
        out = cmp.compare(before, after, _compare_dir(session, after), paper_window=paper_window,
                          dpi=dpi, title=title or "", html=html, attach=attach,
                          cfg=session.cfg)
    out["flags"] = list(out.get("flags") or [])
    return out


# ====================================================================== 8. check
@envelope
def cad_check(session: Session, dwg: str | None = None, paths: list | None = None,
              baseline_tag: str | None = None, capture_baseline: str | None = None,
              backend: str = "live", workspace: str | None = None,
              xref_hints: dict | None = None, standards: bool | None = None) -> dict:
    """The standing sheet invariants, and the office standards when they are configured.

    `pass` is the sheet invariants (device, media, CTB, origin, title block, viewport lock).
    `standards_ok` is the office standards (fonts, printed text height, plot style), checked
    headless on the drawing AS SAVED, and reported separately: an inherited set fails them
    until someone decides to convert it (Office Standards 1, "Existing jobs"), and that must
    not hide a sheet-invariant failure behind a standing one.
    """
    targets = list(paths) if paths else [None if not dwg else dwg]
    configured = bool(session.cfg.standards)
    if standards and not configured:
        hl.load_standards(session)                       # the refusal that says how
    want_std = configured if standards is None else bool(standards)

    if _backend(backend) == hl.BACKEND:
        if baseline_tag or capture_baseline:
            raise Refused("baselines are live-backend: they capture the session's layouts.")
        if standards is False:
            raise Refused("backend='headless' checks the office standards only; with "
                          "standards=False there is nothing for it to do.")
        hl.load_standards(session)                       # refuses, saying how, if unset
        sheets = [hl.check_standards(session, t, workspace, xref_hints) for t in targets]
        flags = [f for sh in sheets for f in sh["flags"]]
        ok = all(sh["ok"] for sh in sheets)
        n = sum(len(sh["findings"]) for sh in sheets)
        return {"ok": ok, "pass": ok, "standards_ok": ok, "sheets": sheets, "flags": flags,
                "verdict": "STANDARDS PASS" if ok else f"STANDARDS: {n} FINDING(S)"}
    if workspace or xref_hints:
        raise Refused("workspace= and xref_hints= are for backend='headless'.")

    baseline = None
    if baseline_tag:
        baseline = st.load(session.paths.scratch, baseline_tag).get("layouts")

    sheets: list = []
    flags: list = []
    passing = True
    std_ok = True
    for target in targets:
        doc = session.doc(target)
        result = sht.check(doc, baseline=baseline, cfg=session.cfg)
        sheet = result.to_dict()
        flags.extend(result.flags)
        passing = passing and result.ok
        if capture_baseline:
            st.write(st.capture(doc, cfg=session.cfg), session.paths.scratch,
                     capture_baseline)
        if want_std:
            full = com.retry(lambda: doc.FullName)
            sr = hl.check_standards(session, full)
            if not com.retry(lambda: doc.Saved):
                sr["flags"].insert(0, "the standards were checked on the file AS SAVED; this "
                                      "session has unsaved changes they did not see")
            sheet["standards"] = sr
            flags.extend(sr["flags"])
            std_ok = std_ok and sr["ok"]
        sheets.append(sheet)

    verdict = "ALL SHEET CHECKS PASS" if passing else f"{len(flags)} PROBLEM(S)"
    out = {"ok": passing, "pass": passing, "sheets": sheets, "flags": flags}
    if want_std:
        out["standards_ok"] = std_ok
        n = sum(len(sh["standards"]["findings"]) for sh in sheets)
        verdict += "; STANDARDS PASS" if std_ok else f"; STANDARDS: {n} FINDING(S)"
    else:
        out["notes"] = ["office standards not checked: " + (
            "standards=False" if configured else "none configured (cfg.standards)")]
    out["verdict"] = verdict
    return out


TOOLS = {
    "cad_context": cad_context,
    "cad_get_skill": cad_get_skill,
    "cad_query": cad_query,
    "cad_plan": cad_plan,
    "cad_modify": cad_modify,
    "cad_undo": cad_undo,
    "cad_render": cad_render,
    "cad_compare": cad_compare,
    "cad_check": cad_check,
}
