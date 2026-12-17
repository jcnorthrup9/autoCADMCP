# Handoff: add a headless (accoreconsole) backend and `cad_compare` to cadmcp

Written 2026-12-04 at the end of the Awad Residence session (job 20-3383). The next session starts
cold, in `D:\20_Experiments\autoCADMCP`. **Read `docs/STATUS.md` first, then this.**

## Start here (2026-12-07)
**Uncommitted on `headless`** (one session each; see the "one chat at a time" note):
- **Revisions:** `cadkit/revision.py` and `tests/test_revision.py`, the `compare.rasters()`
  refactor in `cadkit/compare.py`, and these docs.
- **Sheet plotter:** `cadkit/sheetset.py`, `tools/plot_sheets.py` and `tests/test_sheetset.py`
  (section below).
- **`.mcp.json`:** a local change. Check it before committing.

Suite: 628 passing.

**Next for revisions:** Open #4 in [REVISIONS.md](REVISIONS.md). Wire `revision.plan` into
`cad_plan(backend="headless", lisp=["pjc-rev.lsp"])` and a batch over a set of sheets. The batch
must freeze `REV CLOUD*` in the after copy before rendering, and render the before fresh from the
last-issued DWG. After that:
- Open #2: test `PJCREV` in the GUI.
- Open #3: an opt-in step that moves old plan deltas off `REV n`.

## Earlier start (2026-12-05, later)
**Steps 1-6 are done** on branch `headless`. Step 6 added playbook §47 (which backend, workspaces,
promotion, `lisp=`), §48 (headless pitfalls, every one from this file and the progress notes) and
§49 (the review loop: plan, modify, render, compare with side-effect sheets, hand over). The index
is re-frozen and the suite passes. `topic="headless"` finds all three sections.
**The MCP server must be restarted** to load steps 4-6 and the standards checks below. Do that
before any real use, and add `CADKIT_STANDARDS` to the server's env (see "PJC office standards").

Not done yet, and worth doing before the server goes to John's PJC partner (see "Before sharing"
below):
- `docs/STATUS.md` doesn't describe the headless backend yet.
- `cad_compare` doesn't find the "other sheets that xref the edited file" itself.
- The Awad job's `.mcp.json` doesn't set `CADKIT_STATE` into `JohnExport` (John's edit or OK).

## Sheet plotter for stacked layouts (2026-12-07, not committed)
`cadkit/sheetset.py` + `tools/plot_sheets.py` plot a "stacked" set: every sheet in ONE layout,
each marked by a 36x24 rectangle on a no-plot layer, which is how Herve Daridan's sets are built
(Earlham / Sultan, `OneDrive\Employment\01-HerveDaridan\EARLHAM\DECEMBER`). One probe run
finds the frames and names them by sheet number, one run `-PLOT`s each as a 1:1 window on full-bleed
ARCH D with `monochrome.ctb`, and the pages are merged with bookmarks. The source is copied and
never opened, saved or re-set-up. **Measured:** the console does not plot raster images at all, and
reports every IMAGEDEF path as empty, so images are found by name under the job (duplicates settled
by pixel size) and laid into the PDF under the linework. Paper-space ones go in directly; model-space
ones are mapped through and cropped to each viewport. Paths under any Dropbox folder are refused
(John's rule for Herve's work). Earlham: 11 sheets, ~8 s of console time, 26 images placed, matches
Herve's own October PDF. **Not yet an MCP tool.** Wiring it into `cad_render`, and feeding two runs to
`cad_compare` for week-to-week reviews, are the obvious next steps. Tests: `tests/test_sheetset.py`.

## Before sharing (John, 2026-12-05)
The first person John wants to share this with, soonish, is his partner at PJC. He wants it
smooth and proven before then. He built it for himself, not for the company. For a second user,
the friction is setup, not features:
- **Install:** the Python 3.12 deps, the `.mcp.json` per job, and the `accoreconsole` path.
  One documented path, one check command.
- **John-specific defaults:** the `lisp_dir` under his Documents, OneDrive job paths and
  `JohnExport` conventions. These should be config, not assumptions.
- **First run:** a short README for him: what it does, what it never does (save the job, promote),
  and one worked example.
- **Bug proof:** a few real revisions done end to end through the server, not through scripts.

**Packaging (John asked 2026-12-05 for a "real app" install).** A setup.exe with folder pickers is
doable. Recommended order (not started):
1. **`cadmcp setup` + `cadmcp doctor`:**
   - A small wizard (tkinter folder and file pickers) asks for the AutoCAD `accoreconsole.exe`, the
     LISP folder, and where scratch and state go (the `JohnExport` rule).
   - It writes the user config and registers the server with Claude (`claude mcp add` at user scope).
   - `doctor` checks Python, the dependencies, AutoCAD COM, the console, and the skill index.
2. **Wrap it in an Inno Setup `setup.exe`** once that's stable. Inno Setup is free and gives the
   standard Windows wizard: a Browse dialog, custom input pages, a Start-menu entry, and an entry in
   Add/Remove Programs. It bundles an embedded Python, so the partner doesn't need to install one.
3. **Alternative if he uses the Claude desktop app:** an `.mcpb` bundle (Claude Desktop
   extension). One click installs it, and its `user_config` can ask for directories and files with
   pickers. Check the current spec before relying on it.
4. **Prerequisites that no installer removes:** his own Claude subscription with Claude Code, and
   AutoCAD 2025, because the console path is version-specific.

**Cross-learning with Corvid:** see `docs/CROSSOVER.md`. That file is the one copy. Items A1-A3
(benchmark, zero-cost smoke, units) are cadmcp's share.

**After step 6: PJC office standards.** The office now has written drawing standards. John wants the
server to enforce them; see `OneDrive\...\02 - Materials\PJC STANDARDS LIBRARY\00 - Library Admin\HANDOFF -
2026-12-05 office standards.md`, "MCP tie-in". In short:
- **Done 2026-12-05 (not committed), the checks.**
  - **The standards file:** `pjc_standards.toml` now sits beside the Office Standards. The server
    reads it through `standards` / `CADKIT_STANDARDS` (no default path).
  - **`cad_check` rules** (`cadkit/standards.py`): non-Arial text styles and inline MTEXT
    fonts; text printed under 3/32" (through each viewport's scale, xrefs, blocks and dimension
    text included); layouts not on `PJCPlot.ctb` or ARCH paper.
    - They run headless on a copy of the file as saved, about 3-6 s, and leave no workspace.
    - Live `cad_check` adds them as `standards_ok` and keeps `pass` for the sheet invariants.
    - `cad_check(backend="headless")` runs only the standards.
  - **Headless `cad_render`** refuses when the console reports a missing font. `fonts="review"`
    returns the PDF marked `deliverable: false`. `cad_compare` renders as review and flags it.
    Every render lists `pdf_fonts`, and a non-Arial font is flagged when standards are set.
  - **Playbook §50** covers the rules (report, don't fix; read the samples; confirm on a
    render). `docs/CONFIG.md` covers the keys and the TOML shape.
  - **Tests:** `tests/test_standards.py` (16) and 9 more in `test_headless_render.py`. Suite: 570.
  - **Verified for real over stdio** on scratch copies:
    - Awad A3.1 gave 5 findings: Felix Titling room names (31), `romans` (21), the elevations
      xref's Felix (5), and 43 paper-space items under 3/32" (title-block labels at 0.065", and
      imported-PDF text at 5/64").
    - The default render was refused (archt/archs/arch-ss.shx). `fonts="review"` listed
      `FelixTitlingMT` and flagged it.
    - Ajit A4.1: `acad.ctb` on both layouts, MJR's Felix Titling in the plan xref, and 3/64"-5/64"
      room labels in the 1:64 view.
    - The calculated "FREEZER" at 0.0496" printed measured ~0.05" on a 400 dpi crop.
  - **Found on the way:**
    - An xref's entities come back from `entget` with the xref database's own handles, so two
      xrefs collide (`#1F` is every xref's model space). The dump groups by block section,
      not by owner.
    - The console prints the font messages at load time, far above the stdout tail, so the runner
      searches the whole output (`headless.font_problems`, `RunResult.fonts`).
  - **John's decisions (2026-12-05), now in the Office Standards:**
    - The title block is exempt from the minimum height. **Next code task:** skip text that comes
      through the title block (by `cfg.tb_hint` on the block or xref name, or `[text]
      exempt_blocks` in the TOML), and say so in `notes`.
    - Arial is the font. Awad gets converted to Arial later, as a separate task, not in the
      checker.
- **Not done:** default new text to `Arial Baltic` at the viewport's height (`[heights]` in the
  TOML is ready for it).
- Revision deltas: turn `cad_compare` regions into clouds plus a `Delta` block, and add the delta row across the set.
  - **Started 2026-12-05:** the calibration and design are in `docs/headless/REVISIONS.md`. `pjc-rev.lsp` is written and tested headless (`lisp/pjc-rev.lsp`, copied to `lisp_dir`). `cadkit/revision.py` is done too: compare regions become clouds and the
    `pjcrev:run` call, checked on Awad (6 clouds, end to end on the console). Next: hook it into
    `cad_plan` and a batch over a set of sheets. See "Status" and "Open" there.

## Why
On 2026-12-03/04, all the Awad TP-comment revisions on A3.1 were done **headlessly** with AutoCAD 2025's
`accoreconsole.exe`, on scratch copies, while John kept working in the GUI. The `cad_*` server
wasn't loaded; it only loads from a folder with its `.mcp.json`. The sheets came out clean. That came
from the verify loop, not from headless itself:
- edit
- DXFOUT, then measure with ezdxf
- export a PDF, then read crops
- before/after overlay

That loop is the same idea as this repo's charter ("a picture decides"). cadmcp today is live-GUI COM
only, and nothing in the repo mentions accoreconsole. The two backends complement each other:

| | live COM (today) | headless (to add) |
|---|---|---|
| touches the user's open AutoCAD | yes | no, separate process |
| user can keep working | contends with them | yes |
| iteration | interactive, immediate | full open→run→save→quit per step |
| API | ActiveX/COM | AutoLISP entget/entmod/entmake only (no vla) |
| multi-file / xrefs / batch export | awkward | natural |
| saving | never (invariant 8) | only scratch copies (see below) |

Rule to put in the playbook: **live COM for quick queries and small edits to the drawing that's open;
headless for multi-file, xref or batch work, and exports while the user works.**

## Progress
- **2026-12-04, step 1 done (not committed):**
  - `cadkit/headless.py`: `build_script`, `run`, `guard_save`.
  - Config: `acc_exe` and `acc_timeout` (env `CADKIT_ACC`).
  - Tests: `tests/test_headless.py` (19 tests, fake console) and a new structural test: the save
    command may be spelled only in `cadkit/headless.py`.
  - Suite: 439 passing.
  - Smoke-tested against the real accoreconsole on a scratch copy of the Awad plan xref:
    - read + DXFOUT: ok, about 12 s
    - entmake + save: 3762 → 3763 lines, and the new handle persisted
  - Decisions beyond the seed:
    - A save is allowed only inside a named `scratch_root`, and never when a `.dwl` lock exists.
    - The body may not QUIT or save on its own.
    - Lines over 134 characters are refused, not sent.
    - Non-ANSI characters are refused.
    - The log helper is `cklog`: the seed's `log` shadowed AutoLISP's logarithm.
  - Observed:
    - The console starts with **FILEDIA=0**.
    - QSAVE writes a `.bak` beside the copy. Step 2 must treat it as noise, not an edit.

- **2026-12-04, step 2 done:**
  - `cadkit/workspace.py`:
    - `Workspace.create/load/stage/refresh_aliases/status/promotions`
    - the manifest is `workspace.json`
    - the xref listing runs through the console (`XREF_LISP`, `tblnext`)
  - Each job file has **one canonical copy** at its job-relative path. If a host's saved xref
    path doesn't reach that copy, an **alias** copy goes where the path points. Aliases are
    refreshed from the canonical copy and are never promoted.
  - Roles: target / resolution / alias. `status()` flags these:
    - an edited resolution file
    - an alias edited directly
    - a conflict (the original also changed since staging)
  - Lookup order for an xref:
    - hints
    - the saved path
    - the host's folder
    - a search of the job by filename. The search skips the workspace and `_claude`/`_working`,
      and prefers a match inside the host's folder tree. More than one match is a refusal that
      lists the candidates.
  - `CADKIT_STATE` moves `_claude` (sidecars, plans, scratch); it must stay inside the job. This
    settles the JohnExport conflict: for Awad, set it to `JohnExport/_claude`.
  - INVARIANTS §8 and CONFIG.md are updated.
  - Suite: 454 passing.
  - Smoke-tested on the real Awad A3.1 (copied from the untouched `03 - CAD Files`):
    - aliases were made for the plan and elevations (`.\` paths)
    - the title block resolved as saved
    - all three xrefs load from the scratch copies
  - Not done: the Awad job's `.mcp.json` doesn't set `CADKIT_STATE` yet. The job root is
    John's, so that's his edit or his OK.

- **2026-12-04, step 3 done: `cad_plan` / `cad_modify` / `cad_undo` take `backend="headless"`.**
  - `cadmcp/headless.py` is the backend; `server.py` dispatches to it. `cad_modify` takes the
    backend from the plan record, so `cad_modify(plan_id, code)` works for either.
  - **The diff is not DXFOUT.** Measured on a copy of 18-Ajit A4.1: two DXFOUTs of an untouched
    drawing differ in ~30 objects. Every ACAD_TABLE rebuilds its cache on export, and the
    XRECORDs/DICTIONARYs behind it come back under new handles. So `cadkit/entdump.py` dumps
    with `entget` instead, in the same run, before and after the body. That allocates no handles:
    an empty body diffs to 0 ops, and re-planning the same `entmake` gives the same handle, so
    the digest is repeatable.
    - Covered: entities in every space, block definitions (not xrefs), LAYER/LTYPE/STYLE/DIMSTYLE
      records, LAYOUT objects. Not covered: header variables, views, dictionaries.
    - Noise found and filtered: each layout's own pseudo-viewport (VIEWPORT id 1) changes centre
      and height between dumps with no edit; the console is settling its view.
    - A DIMSTYLE record's handle is code 105, not 5. Until that was handled the dump errored on
      every DIMSTYLE, and the `!ERR` guard refused the diff, which is what it is for.
  - **`write-line` slows down as its file grows**: 10k calls took 0.3 s on a new file and 9 s at
    1 MB. One call per tag made a dump 30 s. One call per object plus a new part file every 400
    objects brings the whole plan run to ~1.8 s on that sheet.
  - **Long paths.** A OneDrive job path puts `(open "<path>" "w")` past 134 characters, which
    `build_script` refused (correctly) for the run's own log file as well as the dumps.
    `headless.set_string` builds a path into a LISP variable over several short lines.
  - Gates: `cad_modify` runs gates 1-4, snapshots the scratch copy, runs with the save, then
    gate 5 on the digest of what actually happened. On a mismatch it restores the snapshot and
    refuses (`PlanStore.claim(fresh_ops=None)` + `planstore.match`).
  - Undo is a snapshot restore (exact), refused if the copy changed since; the undo is itself
    a headless sidecar with its own snapshot, so it can be undone.
  - `cad_plan(dwg=<job drawing>)` with no `workspace=` makes a NEW workspace each time and flags
    that, naming any older workspace that already holds that drawing. `xref_hints=` passes
    `hints` through to staging. A staging that fails removes its workspace.
  - Bug fixed on the way: two `Workspace.create` in the same second collided on the folder name.
  - Tests: `tests/test_entdump.py` (20) and `tests/test_headless_backend.py` (18, a fake
    console whose "drawing" is a dump). Suite: 492 passing.
  - Verified for real, **over stdio** (`tests/stdio.Server`), on a throwaway job holding a copy
    of 18-Ajit A4.1 and its xrefs: plan 1 modify (2.2 s), modify saved the scratch copy and the
    job file's hash did not move, undo restored the copy byte-for-byte.
  - `cad_check` and `verify_render` are not run headless; `cad_render(backend="headless")` is
    step 4.

- **2026-12-04, LISP libraries headless: `cad_plan(..., lisp=["SC1"])`.**
  - `headless.library` inlines files **by name** from `lisp_dir` (default
    `~/Documents/AutoCAD/Lisp`): no paths, so that folder is the trust boundary. Blank lines and
    whole-line comments are dropped; an over-long line is refused naming file and line. The
    plan records each file's sha256 and `cad_modify` refuses if one changed. Library lines go
    after the first dump, so a library whose top-level code edits the drawing is measured.
  - John's `SC1.lsp` (single-axis scale, Rhino's Scale1D) moved there from Downloads. Its `SC1`
    command is ActiveX + interactive and cannot run headless, so the file gained
    `(sc1:axis-scale ss base dir factor copy)`: -BLOCK, an entmade INSERT with unequal scales,
    EXPLODE; an XY-plane direction at angle a is two passes (rotate -a; scale and rotate +a in
    one insert). One UNDO group, rolled back with U if EXPLODE refuses. Verified on the real
    console (X, Y-copy, Z, 30 degrees, an existing line; a tilted direction refused). The
    rollback path is not yet exercised: no drawing at hand made EXPLODE refuse.
  - **New pitfall: `CMDACTIVE` has bit 4 set whenever a script runs**, so in the console
    `(while (> (getvar "CMDACTIVE") 0) (command ""))` never ends. Test `(logand 3 ...)` and
    cap the loop. This hung every first SC1 run until the 90 s timeout.

- **2026-12-04, step 4 done: `cad_render(backend="headless")`.**
  - `cadkit/headless_render.py`: `(command "_.-EXPORT" "_P" "_C" "_N" ckr:pdf)` from LISP,
    then `assert_page_size` and `cadkit.render.finish` (rasterize, crop, ink, the send-sized
    copy) -- the same proof as the live side. `cadmcp.headless.render` stages a job drawing
    first (the console writes a `.dwl` beside whatever it opens) and writes into the
    workspace's `_renders`. `media=` is refused: `-EXPORT` uses the layout's page setup.
  - Layouts come from the ACAD_LAYOUT dictionary (`layoutlist` is undefined in the console);
    `model_window` works, through a viewport harvest written to the log as `VP code=value`
    and the live side's `cadkit.viewport` (`render.map_model_window`). One console run when
    the layout is named, two when it must be found first. ~1.5-3.5 s per run.
  - Verified for real over stdio on the throwaway job (18-Ajit A4.1 + xrefs): ARCH D asserted
    36x24, the xref'd plan in the picture, a paper-space circle added by a headless
    `cad_modify` appears exactly where it was put (centre 18,12, r 4 = 600 px at 150 dpi),
    `model_window` picked viewport 52CD, the job folder unchanged (no `plot.log`, no `.dwl`).
  - **Found on the way, and fixed:**
    - **`-EXPORT` appends to `plot.log` in the console's working directory.** It landed in
      the repo; through the server it would land in the job folder. `headless.run` now starts
      the console with `cwd=` the run's work dir.
    - **`layout="Model"` hung the console to the timeout**: Model passes a CTAB check (it is
      a tab), and model space's `-EXPORT` takes `_C` as an invalid keyword. Refused in
      Python before any run, and the LISP guard also checks `TILEMODE`.
    - **Step 3's dump missed every layout but the current one.** `entnext` walks model space
      and the CURRENT paper space only, and `tblnext` does not list `*Paper_Space<n>` at all,
      so a bare `(setvar "CTAB" ...)` planned as 108 ops (one sheet's paper space "deleted",
      the other's "created"). The dump now adds `(ssget "_X" '((67 . 1)))` with each entity's
      attributes/vertices to its SEQEND. Two derived values then showed through and are
      skipped by `entdump._derived`: MTEXT 42/43 (laid-out extents, stale on an inactive
      layout until touched -- changed even with an empty body) and VIEWPORT 68/69 when
      either side is 0 (assigned on activation). A CTAB switch, either way, now plans as 0.
    - Not a bug, but a trap for whoever tests next: layer 0 is OFF in that drawing (colour
      -7), so a test circle on layer 0 is in the copy and correctly absent from the PDF.
      Draw test geometry on `(getvar "CLAYER")` or check the layer first.
  - Tests: `tests/test_headless_render.py` (14, a fake console whose drawing is JSON and whose
    `-EXPORT` writes a real PDF of the layout's paper). Suite: 521 passing.

- **2026-12-05, step 5 done: `cad_compare`.**
  - `cadkit/compare.py` ports `seed/overlay.py`; `cadkit/compare_template.html` is the seed's
    viewer, unchanged, read through `importlib.resources` (a path from `__file__` is
    invariant 7's bug). Regions come back in sheet inches from the BOTTOM-LEFT as
    `paper_window`s, so one can be passed straight back (here, or to `cad_render`) to zoom.
  - Two modes. `before=`/`after=`: two PDFs on the same paper (different paper is refused).
    `workspace=`: `cadmcp.headless.compare_sheets` renders each sheet twice -- before from a
    fresh staging of the job's files in a throwaway `_baseline_<ms>` workspace, after from
    the sheet staged into the workspace, so it loads the edited xref copies -- every plotted
    layout on both sides. `sheets=` defaults to the targets; any other sheet is a
    **side-effect check** and `side_effects_clear` says whether all came back at 0. A target
    with no plotted layout (an edited xref has only Model) is skipped with a flag.
  - **A 0 carries its proof**: `ink_pct` of both pages, `changed_px`, the specks discarded
    (`noise_discarded`), and `zero_is_meaningful`, false and flagged for a blank page, the
    same file twice, or byte-identical PDFs. A workspace with nothing edited is flagged as a
    control run. Refused: an edited file whose original changed since staging (the job no
    longer holds the "before"; perhaps the edit was promoted).
  - The sent overlay is ~1400 px of a 7200 px sheet, where a hairline would average away:
    the red/blue masks are dilated by the downscale factor first, and the numbers and legend
    are drawn after the resize, sized from the image (not the dpi).
  - `Workspace.stage(reached=)` collects every canonical copy a drawing loads, which is how a
    result says which edited files a sheet actually sees (`loads_edited`); a side-effect
    sheet that loads none is flagged, since it could only come back 0.
  - numpy is now a declared dependency (it was only installed by chance).
  - Verified for real over stdio on the throwaway job (18-Ajit A4.1, plus A4.2 = a copy of
    it, as a second sheet that loads the same plan):
    - control, nothing edited: both layouts **0 changed pixels** -- two separate
      `-EXPORT`s of an unedited sheet are pixel-identical, so a 0 here is real;
    - a circle added to the Floor Plans xref by a headless `cad_modify`: 1 added region on
      A4.1's plan layout, exactly where it is (half of it, clipped by the viewport edge, as
      the sheet really shows it), 0 on the elevation layout; A4.2 flagged SIDE EFFECT with
      the same region, `side_effects_clear: false`; two image blocks; the job unchanged.
    - ~58 s for 2 sheets x 2 layouts: 25 s of console, the rest staging and ~4.5 s of
      rasterizing per compare. PNG `optimize=True` for the viewer had been 4.4 s of an 8 s
      compare, for a few percent of size; dropped.
  - Tests: `tests/test_compare.py` (24): PDFs drawn with pymupdf for the core, and a fake
    console whose xrefs draw only inside the host's `clip` (a stand-in for the viewport), so
    one plan edit shows on one sheet and not the next. Suite: 545 passing.
  - Not done: finding "every other sheet that xrefs an edited file" for the caller. It
    would mean an xref listing of every DWG in the job (one console run each); the tool
    says so and takes `sheets=`.

## What to build (suggested order)
1. **`cadkit/headless.py`**: a runner. Port it from `seed/Run-Acc.ps1` to Python `subprocess`:
   - Run `accoreconsole.exe /i <dwg> /s <scr> /l en-US`.
   - Output is UTF-16 with NULs. Strip them.
   - Enforce a timeout. On timeout, kill **only that PID, never by image name**.
   - Return the stdout tail plus a log file written by the script (`*LOG*` pattern in `seed/gen_planwin.py`).
   - Build the script from parts:
     - inline LISP
     - the operation
     - `(setvar "FILEDIA" 1)`
     - optional `_.QSAVE`
     - `QUIT`
     - `Y`
2. **Scratch-copy workspace.** Copy the target DWG and every xref it needs into a scratch tree. Place them
   so that the sheets' xref paths resolve. In Awad, A3.1's xref paths were `.\20-X- …` but the files live
   in `xref\`, so the xrefs also had to be copied next to the sheets. Track which files are "real edits"
   and which are only there for resolution. Promoting edits back to the job folder is a **user action**.
   That keeps invariant 8 in spirit: the server saves only scratch copies. Update INVARIANTS.md to say so
   explicitly.
3. **`cad_modify(backend="headless")`**:
   - The dry run is `cad_plan`, as today.
   - Generate the sidecar by comparing a DXFOUT taken before and after the run (handle-level diff), so
     `cad_undo` still works: replay on the scratch copy, or restore the pristine copy.
4. **`cad_render(backend="headless")`**: export a PDF via `-EXPORT`, then reuse the existing page-size
   proof and image attachment.
5. **`cad_compare`**: new tool, port of `seed/overlay.py` + `seed/compare_template.html`.
   - Before/after PDF rasterized → red = removed, blue = added, gray = unchanged.
   - Changed pixels are grouped into numbered regions.
   - It writes an overlay PDF and a self-contained HTML viewer (overlay / swipe / blink / side-by-side).
   - Return the region list and the overlay image as content blocks.
   - **Side-effect check:** every other sheet that xrefs an edited file must compare at **0 regions**.
     In Awad, CS and A2.1 also xref the plan and came back at 0.
   - Tests:
     - The baseline compared with itself must give 0 regions. That's the invariant-6 analogue: a 0 here
       is a *claim*, so test that it's real.
     - The A3.1 pair gave 11 regions, every one a real edit.
6. **Playbook** (`cadmcp/skills/playbook.md`): add the pitfalls below.

## Headless pitfalls (all hit for real in this session)
- **SECURELOAD** blocks `(load "x.lsp")` from untrusted folders. Inline all LISP in the `.scr`. Don't change SECURELOAD.
- **No ActiveX.** `vlax-get-acad-object` returns, but `vlax-ename->vla-object` returns nil, and `layoutlist` is undefined.
  Use `entget`, `entmod`, `entmake`, `ssget "X"` and `tblobjname` only.
- **FILEDIA** can be left at 0 by a script and stays that way, which also breaks the user's GUI dialogs. Every script
  must end with `(setvar "FILEDIA" 1)`.
- **QUIT** asks whether to discard changes: answer `Y`, after `_.QSAVE` if saving.
- **A wrong prompt answer hangs the process forever.** The timeout is mandatory.
- **`CMDACTIVE` includes bit 4 (script running)**, always set in the console. A "wait until no
  command is active" loop must test `(logand 3 (getvar "CMDACTIVE"))`, and should be capped.
- **Command-line length limit.** A long LISP line is silently truncated, and the process then hangs waiting for
  closing parens. That happened twice with a hatch-path rewrite. Split data across lines (max line ≈134 chars
  worked). The DWG was unchanged both times; check the file hash after any timeout.
- **`-EXPORT` writes `plot.log` into the console's working directory**, and plots through
  "AutoCAD PDF (General Documentation).pc3", not the layout's device, on the layout's media.
- **`tblnext "BLOCK"` never returns `*Model_Space` / `*Paper_Space<n>`**, and `entnext` stops
  at the current layout. To reach every layout's paper space use `(ssget "_X" '((67 . 1)))`.
- **`-EXPORT` to PDF:**
  - First `(setvar "CTAB" "<layout name>")`, then send `-EXPORT`, `P`, `C`, `N`, `<path>` (see `seed/plot.scr`).
  - From model space the prompts differ.
  - "All layouts" skips the "Detailed?" prompt, so a scripted `N` became a stray file named `N.pdf`.
- **DXFOUT:** `(command "_.DXFOUT" path "_V" "2018" "16")`. A wrong sequence hung the process; this one works.
- **Associative hatches:**
  - Moving boundary lines one at a time made hatch 13BED move automatically once, and revert and lose
    associativity the next time.
  - Fix: edit the hatch's own boundary vertices directly. Expect it to become non-associative.
- **Hatch islands:**
  - Islands added to a pattern hatch with `entmod` didn't render.
  - `(command "_.-HATCHEDIT" ent "_S" "_N")` (style Normal) fixed it.
  - `-HATCHEDIT ent "_P" pattern scale angle` re-evaluates it after a later vertex edit.
  - Cutting holes into a solid hatch path: do the polygon difference in Python (shapely), then rewrite the paths
    (`replace-path` in `seed/gen_planwin.py`).
- **Rotated xrefs:**
  - The A3.1 plan is the xref inserted at (6616.34, −749.90), rotated 45°.
  - Work in a "sheet frame" (DXF rotated +45°) so walls are axis-aligned.
  - Sheet model coordinates = sheet frame + insertion point.
  - `rot()` and `inv()` in `seed/gen_planwin.py`.
- **The same geometry exists twice.** The plan xref holds two copies of the addition, and the elevations file holds
  a third. Prove which copy the sheet shows (match the insertion point and rotation) before editing.
- **PowerShell 5.1 `Get-Content -Raw`** garbles UTF-8 (½, →). Edit markdown with file tools.

## Seed files (`docs/headless/seed/`, copied from the session scratchpad)
| file | what it is |
|---|---|
| `Run-Acc.ps1` | timeout runner that kills only its own PID |
| `overlay.py`, `compare_template.html` | the compare tool (CLI: `python overlay.py before.pdf after.pdf --out <name>`) |
| `render.py` | DXF region → PNG with matplotlib, rotated, with handle labels |
| `local.py` | dumps every entity touching a box in the 45° sheet frame |
| `gen_wall.py`, `gen_windows.py`, `gen_planwin.py` | Python generators that emit `.scr` with inline LISP: `mvpt`, `setend`, `mkline`, `mkwin`, `add-islands`, `replace-path`, `mklabel`, `shiftx`. The useful helper library to port is the `COMMON` string in `gen_planwin.py` |
| `plot.scr`, `dxfout.scr`, `hatchedit.scr` | prompt sequences known to work |
| `probe2.scr` | the ActiveX probe plus a block/attribute dump with dynamic-block effective names |

These are job-specific: the handles and coordinates are Awad's. Port the patterns, not the tables.
That's the same thing this repo did with the 469 job scripts.

## State of the Awad job (don't lose this)
- The whole working set (scratch job copy and tools) is archived in
  `<job>\JohnExport\_working\2026-12-04 headless session\` (`awad_test\` and `awad_tools\`, plus a README).
  **John's rule: the job root is read-only; write only inside `<job>\JohnExport\`.** This conflicts with cadkit's
  default of sidecars and scratch in `<job>\_claude\`. Resolve it before using the MCP on a job, e.g. with `CADKIT_SCRATCH`, or by pointing the sidecar root into JohnExport.
  The job root is `C:\Users\bletch\OneDrive\Employment\01-PJCDrafting\01 - Jobs\Current\20-3383 - Awad Residence`.
  Deliverables are in `<job>\JohnExport\`:
  - the PDFs and viewer in `DRAWINGS\2026-12-04\`
  - the edited DWGs and the title block in `CAD-FILES\`
  - the checklist
  The originals in `03 - CAD Files` are still unedited.
- The archived scratch copy's layout:
  - Edited files:
    - `03 - CAD Files\xref\20-X- Floor Plans.dwg`
    - `03 - CAD Files\xref\20-X- Elevations.dwg`
    - `03 - CAD Files\20-3383 A3.1 - Proposed Floor Plan.dwg`
  - Review files:
    - checklist `AWAD_REVISION_CHECKLIST.md`
    - preview `A3.1 revised PREVIEW.pdf`
    - `A3.1 overlay.pdf`
    - `A3.1 compare.html`
- John reviewed the overlay viewer (2026-12-04) and had the deliverables copied to `JohnExport`. He hasn't yet decided whether to replace the files in `03 - CAD Files`.
- Open questions for John:
  - The rec room is 14½" narrower. Was moving the closet wall right?
  - Small-window size: the note says 1'-6", the sketch shows ~3'-0"×2'-6".
  - Small-window type (FX/SL)?
  - Does he want a revision cloud/delta?
- `.mcp.json` was added to the Awad job root on 2026-12-04 (`CADKIT_JOB` = the C: path).
