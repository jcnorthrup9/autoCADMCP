# Handoff: add a headless (accoreconsole) backend and `cad_compare` to cadmcp

Written 2026-12-04 at the end of the Awad Residence session (job 20-3383). The next session starts
cold, in `D:\20_Experiments\autoCADMCP`. **Read `docs/STATUS.md` first, then this.**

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
- **Command-line length limit.** A long LISP line is silently truncated, and the process then hangs waiting for
  closing parens. That happened twice with a hatch-path rewrite. Split data across lines (max line ≈134 chars
  worked). The DWG was unchanged both times; check the file hash after any timeout.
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
