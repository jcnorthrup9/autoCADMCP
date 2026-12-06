"""stdio entry point: `py -3.12 -m cadmcp`.

The tool bodies live in `cadmcp.server` as plain functions taking a `Session`, so they stay
callable and testable without an MCP client. This module is only the adapter: it binds each
one to a typed wrapper whose signature the SDK turns into the tool's input schema, and whose
docstring is what the calling model reads to decide what to do. Those descriptions are part of
the design, not metadata -- half the value of this server is in telling a model what it must
not assume.

Written against **mcp 2.x**, where `FastMCP` became `MCPServer`.

**stdout belongs to JSON-RPC.** Nothing here prints; `cadkit.log` writes to stderr, and
`tests/test_structural.py` enforces that across both packages. One stray print and the client
sees a dead server rather than a bad line.
"""
from __future__ import annotations

import asyncio
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, Literal

#: Imported at module scope, not inside `build_app`, because `cad_render`'s return
#: ANNOTATION names it and an annotation cannot be deferred. The SDK reads that annotation:
#: naming `Image` tells it this tool returns content blocks rather than data, so it publishes
#: no output schema and validates nothing against one. A bare `dict` happens to produce no
#: output schema either, which is why today both work -- but `dict[str, Any]` DOES produce
#: one, and under it a list return is a validation error. The annotation is what keeps that
#: tightening from breaking the picture. `mcp` is a hard dependency, so the import costs
#: nothing.
from mcp.server.mcpserver.utilities.types import Image

from cadkit.log import get_logger

from .server import Session
from . import server as srv

log = get_logger(__name__)

_STATE: dict = {"session": None, "pool": None}


def session() -> Session:
    """Built on first use, so importing the module needs neither AutoCAD nor a job root."""
    if _STATE["session"] is None:
        _STATE["session"] = Session(job=os.environ.get("CADKIT_JOB"))
    return _STATE["session"]


def com_pool() -> ThreadPoolExecutor:
    """ONE thread, for every COM call this server ever makes.

    `asyncio.to_thread` was here, and it is wrong twice over for AutoCAD.

    The visible half: a pool worker has no COM apartment, so the first live `cad_context`
    answered "AutoCAD is not reachable" with `CoInitialize has not been called` underneath,
    while AutoCAD sat there running. `cadkit.com.ensure_com` fixes that wherever the call
    lands, and would have been enough on its own.

    The half that would have come back later: COM interface pointers belong to the apartment
    that made them. A default pool hands successive calls to *different* workers, so a
    `Document` fetched on one and touched on the next is `RPC_E_WRONG_THREAD` -- intermittently,
    depending on which worker was free. One thread means one apartment, which is also how
    AutoCAD's own Automation interface expects to be driven. `max_workers=1` is the invariant,
    not a tuning choice: nothing here is parallel, because the drawing is not.
    """
    if _STATE["pool"] is None:
        _STATE["pool"] = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cadmcp-com")
    return _STATE["pool"]


def _session_failure(ex: BaseException, tool: str) -> dict:
    """A broken session as a PAYLOAD, in the shape `cadmcp.server.envelope` produces.

    `session()` is built on first use, inside the first tool call, and anything it raises --
    `CADKIT_JOB` pointing at a directory that does not exist, most likely of all on a first
    run -- escapes `envelope`, because `envelope` wraps the tool body and this happens before
    it. The SDK then answers every call with `isError: true` and the text

        Error executing tool cad_context

    while the actual reason, `REFUSED: job root does not exist: ...`, goes to this process's
    stderr, which an MCP client does not show anyone. The most likely first-run failure was
    the least legible one in the server. So it is caught here and answered in the same shape
    as every other refusal, with the fix in it.
    """
    log.error("%s could not build a session: %s", tool, ex)
    return {"ok": False,
            "refused": f"{type(ex).__name__}: {ex}",
            "fix": ("Point CADKIT_JOB at an existing job root -- the folder that holds "
                    "_claude -- or unset it and run the server with that folder as the "
                    "working directory."),
            "detail": {"CADKIT_JOB": os.environ.get("CADKIT_JOB"),
                       "cwd": os.getcwd()}}


async def _run(fn, **kwargs) -> dict:
    """COM blocks, so run it off the event loop -- on the COM thread, never a pool worker."""
    try:
        sess = session()
    except Exception as ex:
        return _session_failure(ex, getattr(fn, "__name__", "a tool"))
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(com_pool(), partial(fn, sess, **kwargs))


# ====================================================================== tools
async def cad_context(dwg: str | None = None,
                      check_disk: Literal["active", "all", "none"] = "active") -> dict:
    """MANDATORY FIRST CALL. What AutoCAD has open, whether it is quiescent, and for each
    drawing BOTH dirty signals: the session's `Saved` flag and the file on disk, each
    labelled with its authority.

    Never answer "is my edit saved" from the `Saved` flag alone -- a pan clears it and a COM
    edit can leave it set. `check_disk="all"` costs about 3 seconds per document.
    """
    return await _run(srv.cad_context, dwg=dwg,
                      check_disk=False if check_disk == "none" else check_disk)


async def cad_get_skill(sections: list[str] | None = None, topic: str | None = None,
                        scope: Literal["all", "universal", "job"] = "all",
                        full: bool = False) -> dict:
    """Serve the drafting playbook. CALL THIS BEFORE ANY WRITE -- `cad_plan` and `cad_modify`
    refuse until you have.

    It holds measurements that cannot be derived from the API: that a dimension's bounding box
    spans its extension lines so dimensions must be measured by their text box; that a beam
    tag's bbox is its leader; that a table bbox wider than the sum of its columns means
    breaking is on. A writer without these produces plausible, wrong drawings.

    With no arguments it returns the index -- about a page. Pass `sections=["20","41"]` or a
    slug, or `topic="viewport scale"`, for bodies. Sections marked `scope="job"` carry
    measurements true of one specific drawing set: useful, but not general. `full=True` serves
    ~17k tokens and is rarely what you want.
    """
    return await _run(srv.cad_get_skill, sections=sections, topic=topic, scope=scope,
                      full=full)


async def cad_query(code: str, dwg: str | None = None, layout: str | None = None,
                    limit: int = 500) -> dict:
    """Run a READ-ONLY Python snippet against the drawing and return structured rows.

    Available names include `doc`, `ms`, `ps`, `layouts`, `layout`, `pt`, `retry`, `robust`,
    `walk_block`, `real_viewports`, `plotted_layouts`, `ink_fraction`, `is_clear`, `cfg`, and
    `out` -- a Result you append to.

    **Declare what you are hunting**: `out.expect("beams")` makes finding none a FLAGGED
    result rather than a quiet empty list, which is the single most common way a recon has
    silently reported nothing. Then `out.add("beams", handle=..., layer=...)`.

    `walk_block` reports how many entities it had to skip; if that count is non-zero your
    totals are a floor, not a total.
    """
    return await _run(srv.cad_query, code=code, dwg=dwg, layout=layout, limit=limit)


async def cad_plan(code: str, dwg: str | None = None, layout: str | None = None,
                   intent: str = "", ttl_s: float | None = None,
                   backend: Literal["live", "headless"] = "live",
                   workspace: str | None = None,
                   xref_hints: dict[str, str] | None = None,
                   lisp: list[str] | None = None) -> dict:
    """DRY RUN a writer: returns the proposed per-handle diff and a `plan_id`, and writes
    nothing.

    **backend="live"** (default): `code` is Python against the drawing open in AutoCAD. Same
    namespace as `cad_query`, plus `ops`:
      - `ops.modify(entity, {"InsertionPoint": (x, y), "dyn.Angle2": a, "attr.DETNUM": "04"})`
      - `ops.create({"kind": "Line", "layer": "D-DETAIL-LINE", "p1": ..., "p2": ...})`
      - `ops.delete(entity, restore={...})` -- a delete without a restore spec is refused
      - `ops.refuse("no clear band for callout 04")`

    Call `ops.refuse` for every target you reject. Those come back as `not_placed`, which is
    how a placement that ought to drop from 18 targets to 12 tells you so *before* writing.

    Property names are namespaced because AutoCAD has three different setters: a bare name is
    a COM property, `dyn.` is a dynamic block property, `attr.` is a block attribute.

    **backend="headless"**: `code` is an accoreconsole SCRIPT BODY (AutoLISP forms and prompt
    answers, one per line) run on a SCRATCH COPY in a separate process, so the user's AutoCAD
    is never touched and they can keep working. Use it for multi-file, xref and batch work.
    Pass `dwg=<the job drawing>` and a workspace is made and staged for you -- the drawing
    plus every xref it needs, so the copy resolves like the original; the reply's
    `workspace.root` can be passed back as `workspace=` to keep working in the same one, and
    `dwg=` may then be a job path or a staged copy. Staging refuses an xref it cannot find in
    the job, or finds twice; `xref_hints={"<xref filename or saved path>": "<job path>"}`
    settles it. Rules the console enforces:
      - NO ActiveX: `vla-*`/`vlax-*` objects return nil, `layoutlist` is undefined. Use
        `entget`, `entmod`, `entmake`, `ssget "X"`, `tblobjname`, `(command ...)`.
      - each line at most 134 characters (a longer one is truncated and HANGS the console);
        plain ANSI text only; no QUIT, SAVE or QSAVE -- the server adds those.
      - a wrong answer to a command prompt hangs until the timeout. `(setvar "CTAB" ...)`
        picks a layout.
      - `(cklog "text")` writes to the reply's `log` -- the way to report what you found.
      - `(load ...)` is blocked. `lisp=["SC1"]` pastes library files, by name, from the
        configured lisp folder (`lisp_dir`, default Documents/AutoCAD/Lisp) ahead of your code;
        ActiveX-based commands in them still will not work. SC1 provides
        `(sc1:axis-scale ss base dir factor copy)`: non-uniform scale along "X"/"Y"/"Z" or an
        XY-plane vector, e.g. `(sc1:axis-scale (ssget "X" '((8 . "A-WALL") (410 . "Model")))
        '(0.0 0.0 0.0) "X" 1.25 nil)`.
    The diff is measured, not declared: the drawing is dumped before and after your code and
    the per-handle difference is the plan. That covers entities in every space, block
    definitions, layers, linetypes, text and dim styles, and layouts; header variables,
    views and dictionaries are not compared.
    """
    return await _run(srv.cad_plan, code=code, dwg=dwg, layout=layout, intent=intent,
                      ttl_s=ttl_s, backend=backend, workspace=workspace,
                      xref_hints=xref_hints, lisp=lisp)


async def cad_modify(plan_id: str, code: str, plan_hash: str | None = None,
                     dwg: str | None = None, layout: str | None = None,
                     verify_render: bool = False,
                     backend: Literal["live", "headless"] | None = None) -> dict:
    """APPLY a change. Requires a `plan_id` from `cad_plan` and the SAME code. The backend is
    the plan's; `backend` need not be passed, and a different one is refused.

    It refuses if the plan expired, was already applied, the code differs by a byte, the file
    was written since, or **a fresh dry run now proposes different work** -- that last gate is
    what catches an unsaved COM edit, which moves nothing an mtime would show.

    Always writes a sidecar recording before/after for every handle it touched, and returns an
    undo token. Afterwards it re-reads every property it recorded and checks the drawing holds
    what the sidecar says: a value that disagrees comes back as `SIDECAR INCOMPLETE` with
    `ok: false`, naming the handle, the property, what was recorded and what is there. The
    sidecar is still written, so it is still undoable.

    Your writer does NOT have to be idempotent. The check compares recorded-against-live, not
    against what re-running your code would propose next, so appending, incrementing and
    renumbering are all fine.

    Live: it never saves the drawing. You save.

    Headless: it runs the script on the scratch copy and SAVES THAT COPY -- never the job
    drawing. If what the run actually did differs from the plan, the copy is restored and the
    call refuses. The reply's `promote` lists each edited copy and the job file it came from;
    copying it back is the user's decision, so tell them, and say if `conflict` is true (the
    original changed since staging). Headless needs no AutoCAD window and nothing open.
    """
    return await _run(srv.cad_modify, plan_id=plan_id, code=code, plan_hash=plan_hash,
                      dwg=dwg, layout=layout, verify_render=verify_render, backend=backend)


async def cad_undo(op_id: str | None = None, sidecar: str | None = None,
                   dry: bool = True, dwg: str | None = None) -> dict:
    """Replay a sidecar backwards. **Dry by default** -- pass `dry=false` to apply.

    Restores recorded before-values, deletes what was created (only from the layer it was
    created on, so a stale handle cannot delete someone else's work), re-creates what was
    deleted from its restore spec, and skips handles that have since vanished rather than
    failing on them. `sidecar` may be a path, including a pre-cadkit sidecar or a
    `*_handles.txt` list. The undo is itself recorded, and itself undoable.

    A headless op is undone by restoring the scratch copy from the snapshot taken before it
    ran -- exact, byte for byte. It refuses if the copy changed since (a later op): undo the
    newest first.
    """
    return await _run(srv.cad_undo, op_id=op_id, sidecar=sidecar, dry=dry, dwg=dwg)


async def cad_render(dwg: str | None = None, layout: str | None = None,
                     paper_window: list[float] | None = None, dpi: int | None = None,
                     media: str | None = None, measure_ink: bool = False,
                     attach: bool = True,
                     model_window: list[float] | None = None,
                     backend: str = "live", workspace: str | None = None,
                     xref_hints: dict[str, str] | None = None,
                     fonts: str = "refuse") -> list[dict | Image]:
    """Plot a layout and HAND YOU THE PICTURE, having asserted the page size first. LOOK AT
    IT -- geometry narrows a shortlist, a picture decides.

    A plot can succeed, produce a file, and be the wrong size: answering the paper prompt with
    a default once turned every 36x24 sheet into Letter with the plan missing, for days. Every
    output filename is unique, so a guard can never measure a previous run's picture.

    `model_window` is `[x0, y0, x1, y1]` in MODEL coordinates -- use it to look at a place in
    the drawing ("the stair at grid C/4") rather than a place on the paper. It finds the
    viewport whose view covers the whole window, converts, and plots THAT viewport's layout,
    so do not also pass `layout` unless you need it to break a tie between two viewports that
    both cover the window; passing `paper_window` as well is refused, as the two are different
    coordinate systems. The reply names the viewport it went through.

    `paper_window` is `[x0, y0, x1, y1]` in sheet inches from the BOTTOM-LEFT. Pass
    `measure_ink=true` to count ink rather than trusting a bounding box -- bounding boxes lie
    here in both directions, and a paper-space box is blind to whatever shows through a
    viewport. Ink is always counted on the full-resolution PNG, never on the copy you are
    sent, because resampling moves ink and a hairline can average away to nothing.

    The image comes back as a second content block, downscaled to about 1400px on its longest
    edge; `attach.png` is that copy and `png` is the full-size original on disk. A render too
    large to send still returns its paths, with `attachable: false` and a reason -- crop a
    `paper_window` instead of re-rendering the whole sheet. `attach=false` skips the image.

    `backend="headless"` renders a SCRATCH COPY in a separate accoreconsole, so the user's
    AutoCAD is not touched and they can keep working. Use it to look at the copy a headless
    `cad_modify` edited (`dwg=<the staged copy>` or `workspace=<its root>`), or at a job
    drawing nobody has open (`dwg=<the job drawing>` stages a fresh copy, with its xrefs, and
    says so). It exports with the layout's own page setup, so `media=` is refused; the page
    size is still asserted. Model space is refused -- pass `model_window=` and the layout
    whose viewport covers it is rendered. Each render is a few seconds of console time per
    run; finding the layout first (no `layout=`, or a `model_window=`) is one extra run.

    A headless render is REFUSED when the console reports a missing font (an SHX or TTF the
    drawing or an xref names that this PC lacks): AutoCAD drew other letters, so the PDF is not
    what the drawing says. `fonts="review"` returns it anyway, marked `deliverable: false`, for
    looking only. The reply lists `pdf_fonts`; with office standards configured, a non-Arial
    font in the PDF is flagged.
    """
    payload = await _run(srv.cad_render, dwg=dwg, layout=layout, paper_window=paper_window,
                         dpi=dpi, media=media, measure_ink=measure_ink, attach=attach,
                         model_window=model_window, backend=backend, workspace=workspace,
                         xref_hints=xref_hints, fonts=fonts)
    return [payload, *_image_blocks(payload)]


def _image_blocks(payload: Any) -> list[Image]:
    """The render's picture, when there is one that may be sent.

    A refusal is a payload here (see `cadmcp.server.envelope`), so every branch has to be
    survivable: no `attach` key on a refused render, and no file if the plot never got that
    far. Failing to attach must not turn a reported refusal into a crashed tool.
    """
    att = payload.get("attach") if isinstance(payload, dict) else None
    if not isinstance(att, dict) or not att.get("attachable"):
        return []
    path = att.get("png")
    if not path or not os.path.exists(path):
        log.warning("render reported an attachable image at %r that is not there", path)
        return []
    return [Image(path=path)]


async def cad_compare(before: str | None = None, after: str | None = None,
                      workspace: str | None = None, sheets: list[str] | None = None,
                      layout: str | None = None, paper_window: list[float] | None = None,
                      dpi: int | None = None, title: str | None = None, html: bool = True,
                      attach: bool = True,
                      xref_hints: dict[str, str] | None = None) -> list[dict | Image]:
    """Before/after overlay of a sheet: RED = removed, BLUE = added, grey = unchanged, every
    change grouped into a NUMBERED REGION. LOOK AT THE OVERLAY -- it is how an edit is
    reviewed, and how you find the change you did not mean to make.

    Two ways to call it:

    * `before=`, `after=`: two PDFs (e.g. the `pdf` of two `cad_render` calls) on the same
      paper. Different paper is refused.
    * `workspace=`: render and compare in the console (headless). Each sheet is rendered as
      the job has it (before; staged fresh and thrown away) and as the workspace has it
      (after; loading the edited copies of its xrefs), every plotted layout unless `layout=`.
      `sheets=` defaults to the workspace's targets. ADD EVERY OTHER SHEET THAT XREFS AN
      EDITED FILE: those are side-effect checks, and must come back at 0 regions --
      `side_effects_clear` says whether they did. This tool cannot find those sheets for you.

    Each region has a `paper_window` in sheet inches from the bottom-left: pass it back as
    `paper_window=` (here, or to `cad_render`) to look closer, and raise `dpi` (default 200)
    for fine detail. `kind` is added / removed / changed.

    A 0 is a claim, so it comes with what it rests on: `ink_pct` of each page, `changed_px`,
    the specks discarded (`noise_discarded`), and `zero_is_meaningful` -- false, and flagged,
    for a blank page, the same file twice, or byte-identical PDFs. A workspace with nothing
    edited is a control run: everything should be 0.

    Writes an overlay PDF and a self-contained HTML viewer (overlay / swipe / blink / side by
    side; `html=false` skips it) into scratch, never the job. The overlay comes back as an
    image block; with several sheets, changed ones first, up to 4.
    """
    payload = await _run(srv.cad_compare, before=before, after=after, workspace=workspace,
                         sheets=sheets, layout=layout, paper_window=paper_window, dpi=dpi,
                         title=title, html=html, attach=attach, xref_hints=xref_hints)
    blocks: list = []
    if isinstance(payload, dict):
        for item in [payload, *(payload.get("compares") or [])]:
            blocks += _image_blocks(item)
    return [payload, *blocks]


async def cad_check(dwg: str | None = None, paths: list[str] | None = None,
                    baseline_tag: str | None = None,
                    capture_baseline: str | None = None, backend: str = "live",
                    workspace: str | None = None,
                    xref_hints: dict[str, str] | None = None,
                    standards: bool | None = None) -> dict:
    """The standing sheet invariants: plot origin at 0,0, title block at 0,0, the expected
    media and plot style table, no renderer as the plot device, and every real viewport
    display-locked.

    Optionally diff against a baseline captured earlier with `capture_baseline`, which is how
    you prove an edit disturbed nothing it was not meant to. Note that the first
    `AcDbViewport` in a layout is that layout's own pseudo-viewport and is correctly ignored.

    **Office standards.** When the server is configured with the office's standards file
    (`standards` in cadkit.toml or CADKIT_STANDARDS), each drawing is also checked against it,
    headless, on a copy of the file AS SAVED (a few seconds per drawing; unsaved session
    changes are not seen, and the reply says so): every text style printed text uses must be
    Arial, nothing may print under the minimum height (model text through each viewport's
    scale, xrefs and dimension text included), and every plotted layout must use the office
    plot style. Results are in `sheets[i].standards` and `standards_ok`, kept apart from
    `pass`: an inherited set fails the standards until someone decides to convert it, and that
    is not a reason to hide a sheet-invariant failure. `standards=false` skips them.
    `backend="headless"` checks the standards only, on a job drawing nobody has open or on a
    workspace's edited copy (`workspace=`, or `dwg=` a staged copy) before it is promoted.
    Report findings; never convert fonts or resize text unless the user asks.
    """
    return await _run(srv.cad_check, dwg=dwg, paths=paths, baseline_tag=baseline_tag,
                      capture_baseline=capture_baseline, backend=backend,
                      workspace=workspace, xref_hints=xref_hints, standards=standards)


TOOL_FUNCS = (cad_context, cad_get_skill, cad_query, cad_plan, cad_modify, cad_undo,
              cad_render, cad_compare, cad_check)

INSTRUCTIONS = """\
An AutoCAD server whose job is to make the right thing easy and the wrong thing hard.

Start with cad_context, then cad_get_skill -- writers refuse until you have read the skill.
Reads go through cad_query; writes are always cad_plan then cad_modify, and cad_modify refuses
any plan it cannot hash-match against the live drawing.

Two backends. Live (default) drives the drawing open in AutoCAD: quick queries and small
edits. cad_plan(backend="headless") runs an AutoLISP script on a scratch copy in a separate
accoreconsole process: multi-file, xref and batch work while the user keeps working. It saves
the scratch copy only; copying an edit back into the job is the user's action.
cad_compare overlays before and after; with workspace= it renders the job's sheets against
the scratch copy's, and every other sheet that loads an edited xref should come back at 0.

Four habits this server is built to enforce:
  * Confirm on a render. Geometry narrows a shortlist; a picture decides.
  * Declare what you are looking for (out.expect) so that finding none is flagged.
  * Never read "is it saved" from the Saved flag -- cad_context gives you both signals.
  * The server never saves the user's drawing. Ask the user to save.
"""


def build_app() -> Any:
    from mcp.server.mcpserver import MCPServer

    app = MCPServer(name="autocad", version="0.1.0", instructions=INSTRUCTIONS)
    for fn in TOOL_FUNCS:
        app.add_tool(fn, name=fn.__name__,
                     description=(fn.__doc__ or "").strip())
    return app


def main() -> int:
    try:
        build_app().run(transport="stdio")
    except KeyboardInterrupt:  # pragma: no cover
        return 0
    except Exception as ex:  # pragma: no cover
        log.error("server exited: %s", ex)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
