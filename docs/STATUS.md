# Status — read this first

Last updated **2026-12-07**. Written to be picked up cold by a session with no memory of
building this.

**Newest (2026-12-05/07, branch `headless`, not all committed): PJC revisions and standards.**
- **Revision clouds.** `lisp/pjc-rev.lsp` (copied to `lisp_dir`) draws the clouds, the deltas
  and the title-block row, in the GUI (`PJCREV`) or headless.
- **`cadkit/revision.py`** turns a before/after PDF pair into the spread, the mode (clouds or one
  whole-sheet cloud), the cloud boxes and the `pjcrev:run` call. It was checked on Awad A3.1:
  6 clouds, run end to end on the console.
- **Calibration and status:** [headless/REVISIONS.md](headless/REVISIONS.md).
- **`cad_check` enforces the office standards** when `CADKIT_STANDARDS` is set: Arial, a minimum
  text height, and `PJCPlot.ctb`.
- **A stacked-layout sheet plotter** (`cadkit/sheetset.py`, `tools/plot_sheets.py`, Herve's
  sets) came from a parallel session.
- Suite: 628 passing.

**Newest (2026-12-04, branch `headless`): a second backend.** `cad_plan(backend="headless")`
runs an AutoLISP script on a scratch copy through `accoreconsole.exe`, in its own process, so
the user's AutoCAD is never touched. `cad_modify` and `cad_undo` follow the plan's backend, and
`cad_render(backend="headless")` exports a layout of a scratch copy to PDF and proves its page
size exactly as the live render does. `cad_compare` (2026-12-05) overlays two renders -- red
removed, blue added, numbered regions -- and with `workspace=` renders each sheet as the job
has it against the scratch copy's, so the other sheets that load an edited xref can be shown
to come back at 0. The record of how it was built, what was measured and what is left (the
playbook) is [headless/HANDOFF.md](headless/HANDOFF.md); the invariant changes are under §8 of
[INVARIANTS.md](INVARIANTS.md). Suite: 545 passing.

## Where things stand

Built in one session on 2026-11-18 from [CHARTER.md](CHARTER.md), the design note that argued
for it. All eight tools exist (a ninth, `cad_compare`, came with the headless backend), all eight invariants are enforced, and the playbook is served
through `cad_get_skill`.

Since then, on 2026-11-25: **`cad_render` returns the picture**, not a filename. It comes back
as a second content block, downscaled to ~1400px on its longest edge, with the full-resolution
PNG still on disk and still the only thing ink is ever measured on. `cadkit.render.attachment`
does the copy; `cadmcp.__main__._image_blocks` turns it into a block; `attach=false` opts out,
and a render too big for the cap reports `attachable: false` with a reason instead of being
sent. That was the first item on this file's own list of next steps -- "a picture decides" was
the server's first stated habit while the tool could only hand back a path a model cannot look
at.

Also 2026-11-25, and more serious: **the server never actually reached AutoCAD.** COM is
initialised per *thread*, `asyncio.to_thread` handed every tool to a pool worker, and a worker
that never imported `pythoncom` has no apartment — so the first live `cad_context` through the
server came back `reachable: false` with `CoInitialize has not been called` underneath, and a
flag reading "AutoCAD is not reachable". It was never reachable from there, and the payload
said the wrong thing about why. `cadkit.com.ensure_com` now initialises whatever thread a COM
call lands on, every entry point goes through it (enforced by AST scan), and `cadmcp.__main__`
runs all COM on **one** dedicated thread, because interface pointers belong to their apartment
and a pool would have produced intermittent `RPC_E_WRONG_THREAD` next. `com.diagnose` names
the three unreachable cases and gives each a `fix`.

The read-only live verification on 2026-11-18 was done through `cadkit` directly, on a main
thread. That is why it passed and the server still could not talk to AutoCAD: **a live check
has to go through `cadmcp`, over stdio, or it does not cover the thread the tools run on.**

And on 2026-11-27: **`cad_render` crops by model coordinates** — `model_window=[x0,y0,x1,y1]`
finds the viewport whose view covers the window, converts, and plots that viewport's layout.
`render_m.py` is ported into `cadkit/viewport.py` as pure arithmetic over a harvested DXF row,
including its load-bearing correction (the model point at a viewport's paper centre is DXF 17
**plus** DXF 12; the scale is 45/41). Four things the source got away with are now refusals:
it matched the window's *centre* against the view, so a window hanging off the edge cropped
silently wrong; it took `cands[0]` where two viewports covered the same area; and it looked at
neither the view twist (DXF 51) nor the view direction (DXF 16), under either of which a
model-space rectangle is not a paper-space rectangle. `VIEWPORT_CODES` gained 5, 410, 16 and
51 to make that possible — the harvest could not previously say which sheet a viewport was on.

And on 2026-11-27, the live suite: **`tests/live/` exists and passes** — 29 tests driving the
server over stdio against a real AutoCAD and a throwaway copy of a real sheet. `pytest` still
means the no-AutoCAD suite (`addopts` excludes the marker); `pytest -m live` is this one, and
it skips cleanly where AutoCAD is absent. `tests/stdio.py` holds the one client both suites
use, because the two failures that matter — stdout as the transport, COM as per-thread — only
exist across a process boundary.

It found two things on its first run, which is the argument for having it:

1. **`cad_modify` reported `SIDECAR INCOMPLETE` on correct writes.** The check compared the
   live value against what a fresh dry run *proposed next*, which asks "would re-running this
   writer do more work?" — always yes for a writer that is not idempotent. Appending,
   incrementing, nudging by a delta and renumbering are ordinary drafting edits, so this was
   not an edge case, and a guard that fires on correct work teaches a caller to ignore the one
   flag that matters most. `cadmcp.server.mismatches` now compares *recorded* against *live*,
   per handle and property, and names both values. It is a function rather than six inline
   lines so the regression is catchable without AutoCAD: `tests/test_verify.py`.
   `docs/INVARIANTS.md` also now states plainly what the check does **not** cover.
2. **A misconfigured `CADKIT_JOB` was the least legible failure in the server.** `session()`
   is built inside the first tool call, so what it raised escaped `envelope`, and the SDK
   answered every call with `isError: true` and the text `Error executing tool cad_context` —
   the real reason going only to a stderr no MCP client shows. The likeliest first-run failure
   there is. It is a payload now, with a fix in it.

A third, smaller: a naive downscale of the attached render came back **larger than the
full-resolution original** (351 KB against 328 KB, at 42% of the pixels) because LANCZOS turns
crisp black-on-white into bands of unique anti-aliased greys. `render.attachment` now drops the
two redundant channels when `is_greyscale` says there is no colour — 46% of the original on a
real sheet, and a plot style that does keep colour keeps it.

| | |

|---|---|
| Location | `D:\20_Experiments\autoCADMCP` |
| Remote | `jcnorthrup9/autoCADMCP` — **`main` pushed 2026-11-28**, tracking `origin/main` |
| Branch | `main`, 18 commits |
| Tests | **420 passing** with no AutoCAD, plus **29 live** (`pytest -m live`) |
| Install | `py -3.12 -m pip install -e .` — already done on this machine |
| Verified live | `cadkit` (read-only, 6 drawings, 2026-11-18) and **the server over stdio, 2026-11-27** — the 29 `-m live` tests drive it against a running AutoCAD 2025 and a throwaway copy of a real sheet, reads and writes both |

```
py -3.12 -m pytest          # 420 tests, no AutoCAD needed
py -3.12 -m pytest -m live  # 29 more, against a running AutoCAD
py -3.12 -m cadmcp          # the server, stdio
```

And on 2026-11-27, **`Config.ctb` defaults to `PJCPlot.ctb`** — the house plot style — at
the user's direction, settling the open question this file used to carry. The thing to know
about it, because it is counter-intuitive and someone will want to undo it: **this default
flags MORE sheets than `acad.ctb` did.** An ObjectDBX survey of the 44 Ajit deliverables that
day, read off disk without opening anything:

| plot style | plotted layouts |
|---|---|
| `acad.ctb` | 28 |
| `PJCPlot.ctb` | 23 |

So the old default agreed with a bare majority. The split is structured, not random: the
sheets PJC drew — A4.x, A5.1, A6.1, CS, D1.x, E1.1, S1.x, S2.1 — are on `PJCPlot.ctb`, and
the boilerplate notes sheets (A0.x, SN1.x, EN1.x), the whole plumbing set, the SD details and
S4.1 are on `acad.ctb`. **S3.1 is `PJCPlot.ctb` on Lot 1 and `acad.ctb` on Lot 2** — one
sheet, two lots, two plot styles, which no default that matched the majority would ever have
shown you. A default is the standard, not the census.

`cad_check` of `18-Ajit A4.1 - Prop. Floor Plans - Lot 1.dwg` now returns **PASS** where it
used to carry two meaningless flags, which is confirmed in the live suite rather than claimed:
`check_baseline` reads it through `Server.ok`, which raises on a refusal.

Three things came out of making the change:

* **`cadkit.sheet` had no offline tests at all.** The plot-style comparison, the `skip_layout`
  fence and invariant 6's "no plotted layout" flag were only ever exercised live. New
  `tests/test_sheet.py`, 10 cases, and it pins the inversion deliberately: a sheet on
  `acad.ctb` IS a finding now.
* **`docs/CONFIG.md` claimed `null` disables the `ctb` check. It never could.** TOML has no
  null, and `Config.with_overrides` drops `None` on purpose so an unsupplied argument cannot
  clear a configured value. The reachable spelling is `ctb = ""`, which works because
  `cadkit.sheet` tests truthiness — the same way `media_hint` already did. Documented, and
  the test that went looking for it is the reason it was found.
* **A live test failed with `KeyError: 'rows'`.** A transient refusal mid-suite, and the
  traceback named neither the tool nor the reason — the same illegibility fixed in the server
  a day earlier, reappearing in the tests. `tests/stdio.Server.ok` is `call` plus "a refusal
  is an error that says what refused it", now used by the plumbing reads. Kept separate from
  `call` because `ok: False` is a legitimate answer some tests assert for.

And on 2026-11-27, last: **`cad_check`'s sheet findings are fixable.** `Recorder.modify` read
`entity.Layer` unconditionally. An `AcDbLayout` has `Handle` and `ObjectName` but raises
`AttributeError` on `Layer`, so every `ops.modify(layout, ...)` raised -- the server could tell
you a sheet plotted through the wrong plot style and could not repair it. Measured against
AutoCAD 2025 on a throwaway copy of 18-Ajit S3.1 Lot 2: `StyleSheet`, `ConfigName` and
`CanonicalMediaName` are writable and stick; **`PlotOrigin` is read-only** -- refused as a
tuple and as a point variant alike -- so that one finding is detect-only, which is AutoCAD's
property and not an oversight. `HandleToObject` round-trips a layout handle, so `cad_undo`
replays these unchanged. Of the five sheet invariants, three are repairable through this route, the title
block already was (it is an ordinary entity), and plot origin structurally is not; the table is in
[CONFIG.md](CONFIG.md#which-of-these-cad_modify-can-repair).

`recorder.NON_GRAPHICAL` is a table rather than an `if` because the choice of properties IS the
guarantee: a layout property is writable here only where `cad_check` would notice it going
wrong, and `GUARDED_PROPERTY` ties it to `cadkit.sheet.GUARDED` so the tests fail if the two
drift. Anything else on a layout is refused by name, before any write, with the allowed set in
the message. And the write is **announced** -- `server.sheet_setup_ops` puts one line per
applied sheet-setup change at the front of `cad_modify`'s flags, naming the layout, the
property and both values, because a change to the device, the media or the plot style table is
the same class of change as the empty paper-size answer that sent every 36x24 sheet to Letter.

## What is open

### 1. ~~The push is blocked on auth~~ — DONE 2026-11-28

`main` is on `github.com/jcnorthrup9/autoCADMCP`, 18 commits, pushed over SSH and tracking
`origin/main`. `git ls-remote origin` returns `9167251` for both `HEAD` and `refs/heads/main`,
matching local HEAD.

The fix was the user adding `~/.ssh/id_ed25519.pub` to the account; no `gh` CLI was installed
and `origin-https` was never used. **Both remotes remain configured.**

One thing worth keeping, because it cost two rounds of diagnosis: the key was saved, SSH still
answered `Permission denied (publickey)`, and the key *was* being offered — `ssh -v` showed
`SHA256:FZgeR+4QfS1WCHRb25RKqVEmnsSMdVZw2D0Xhl5BUvw`, the right fingerprint, rejected. The
check that settled it is **`curl -s https://github.com/<user>.keys`**, which serves an
account's authentication keys publicly and nothing else: it returned 200 with **zero bytes**
while a known account returned 381, so the account genuinely had no authentication key and the
page the user was reading did not yet reflect what GitHub would honour. Sanity-check that
endpoint against another account before trusting an empty answer, since 200-with-no-body is
also what a wrong username gives you.

**Still verify with `git ls-remote origin` before claiming a push succeeded** — anonymous HTTPS
reads return exit 0 with no refs against an empty repo, which reads like success.

### 2. ~~The shim is not installed~~ — DONE 2026-11-27

`shim/e11lib.py` and `shim/rt.py` are installed in the job folder at

```
C:\Users\bletch\OneDrive\Employment\01-PJCDrafting\01 - Jobs\Current\18-Ajit - Senior Residences\johnExport\_claude\scripts\
```

Backups are `e11lib.py.bak_20261127` and `rt.py.bak_20261127`, beside them. **Rollback is one
copy each**, and nothing else in the job was touched — not `ndlib.py`, and none of the 469
scripts.

**Two things the earlier notes got wrong.** Both are why this took a session rather than two
`cp`s.

1. **`e11lib.py` was NOT pristine.** It was edited on 2026-11-18 (`e11lib.py.bak_20261118`
   holds the original): a hardcoded `D:\OneDrive\...` `JOB` became
   `os.path.dirname(os.path.dirname(SCRATCH))`, because that `D:` path is a junction —
   `os.path.exists()` follows it, but an open document's `FullName` is the `C:` spelling, so
   every `normcase` match failed and lot-parameterised scripts asserted "not open" with the
   drawing open on screen. The shim derives `JOB` the same way, so the fix carried over. Check
   this before trusting any "untouched" claim about a job folder again.

2. **The shim would have broken ~30 scripts, and the audit could not see it.**
   `tools/audit_starimport.py` compares **names**. The blocker was a **contract**:
   `e11lib.get_doc(p, open_if_needed=False)` returned `None` when a drawing was not open, and
   `cadkit.com.get_doc` refuses instead. 85 scripts branch on that `None`; in about 30 the
   branch is `db = a.GetInterfaceObject("ObjectDBX.AxDbDocument.25"); db.Open(p)`, which is
   the entire mechanism by which they read a closed drawing. A refusal makes it unreachable.
   Fixed in `cadkit.compat.get_doc`, which restores the `None` for the not-open case only —
   see `tests/test_compat.py`. **A name audit is not a compatibility audit.**

**How it was verified**, with AutoCAD running and one drawing open:

| check | result |
|---|---|
| `sd_inv.py` on a closed drawing (ObjectDBX path) | stdout **byte-identical**, 147 lines |
| `sd_inv.py` on the open drawing (live-document path) | stdout **byte-identical**, 33 lines |
| `sheetsafe.py` on the open drawing (explicit-import surface) | stdout **byte-identical**, 7 lines |
| `vent_inv.py`, which fails on a relative path into `db.Open()` | fails **identically** — a pre-existing bug the shim neither fixes nor worsens |
| every free name in all 267 star-importing scripts, against the installed module | all resolve |
| names in the old kernel missing from the shim | none; it adds `find_doc, plotted_layouts, real_viewports, regen, robust, walk_block` |
| `JOB` / `SCRATCH` / `E11` | identical |

**The one behavioural change is a single line on stderr**, once per run:
`INFO cadkit.compat: cadkit 0.1.0 is serving this script via the compat shim; JOB=...`.
stdout is byte-identical, which was the design goal. `CADKIT_LOG=WARNING` brings stderr back
to zero bytes.

## What NOT to do

- **Do not rewrite the 469 scripts** in that job's `_claude/scripts`. They are the
  correction-by-correction audit trail of a resubmittal, not a library. CHARTER §6 rules this
  out and it still holds.
- **Do not shim `ndlib.py`.** The audit settled this: nobody star-imports it, only `JOB` is
  taken from it, and its sheet tables, lot-directory map and county APN patterns describe one
  drawing set. Its MText normaliser *was* worth porting and is now `cadkit/text.py`.
- **Do not quote CHARTER.md's numbers.** Three of its claims are wrong; see below.
- **Do not `print()` in `cadkit` or `cadmcp`.** stdout is the MCP transport.
  `tests/test_structural.py` will fail you.
- **Do not turn off `require_plan`.** It exists for tests and defeats invariant 2.
- **Do not lower the `ctb` default to match a drawing.** `PJCPlot.ctb` is the house plot
  style, chosen on 2026-11-27 *knowing* it flags 28 of the Ajit job's plotted layouts and
  clears 23. A flag there means "this sheet is not on the house plot style", which is a
  statement about the sheet. A job that genuinely plots through something else says so in its
  own `cadkit.toml`, and `ctb = ""` turns the check off entirely. Moving the shipped default
  makes whichever sheet you are looking at the standard, which is how the Lot 1 / Lot 2 S3.1
  disagreement stayed invisible.

## Where the charter was wrong

[INVARIANTS.md](INVARIANTS.md) has the full account. In brief:

1. **Invariant 5's evidence.** "196 of 469 files reinvent a retry loop" is false — only **2**
   files *define* `retry`; the 196 *call* the kernel's. Tier 1 was already centralised and
   adopted. The real gaps were tier 2 (`rt.robust`, 30 files, and omitted from the charter's
   own 788-line kernel count) and the invisible `try/except: continue` entity swallow.
2. **Invariant 1 is not structural.** A snippet holds a live COM entity and can bypass the
   recorder. `cad_modify` re-runs the dry pass and reports `SIDECAR INCOMPLETE` with
   `ok: false`. The honest claim is "no write without a sidecar, **or a loud failure**".
3. **A ninth invariant the charter misses: stdout is the MCP transport**, while 461 of the 469
   source scripts print.

Smaller: **35** files hardcode `JOB`, not 60 (26 with the `D:` junction form). The ObjectDBX
version ladder was **already correct** in the source kernel; the real problem is **62** files
hardcoding `AxDbDocument.25`. The playbook has **46** sections, not 45.

Counts go stale. Generate them with `tools/audit_starimport.py`, do not re-quote prose —
that is the playbook's own §37 rule applied to this repo.

And `audit_starimport.py` answers one question only: does every **name** resolve. It cannot
see a changed **contract**, which is what nearly broke 30 scripts on 2026-11-27 — see item 2
under *What is open*. A clean audit is not clearance to install anything.

## Things to know before writing code here

- **mcp 2.x**, where `FastMCP` became `MCPServer`. The decorator-based low-level `Server` API
  in older examples does not exist — the first attempt failed with `'Server' object has no
  attribute 'list_tools'`. `MCPServer.add_tool(fn, name, description)` derives the input
  schema from the function's type hints, so **the tool docstrings in `cadmcp/__main__.py` are
  the tool descriptions** a calling model reads. They are design, not metadata.
- **COM is per-thread, and the server has exactly one COM thread.** `cadmcp.__main__.com_pool`
  is `max_workers=1` on purpose — an invariant, not tuning. Anything that touches COM calls
  `cadkit.com.ensure_com` first, and `tests/test_com_thread.py` enforces that by AST scan.
  Never hand COM work to `asyncio.to_thread`; that is the bug that hid a running AutoCAD.
- **`py -3.12` only.** Pinned `<3.13` in `pyproject.toml` on purpose: the COM habits are
  3.12-verified, and a new minor Python arriving via an OS reinstall is exactly the class of
  event that has broken this toolchain twice.
- **`cadkit.paths` refuses to derive the job root from `__file__`**, and
  `tests/test_paths.py` asserts that by AST. The shim derives it, because the shim really does
  sit two levels inside a job. See invariant 7.
- **Several tests are the specification**, not checks on it: `test_sandbox.py` pins the
  injected namespace, `test_structural.py` pins the no-print / no-save / no-import-time-COM
  rules, `test_text.py` cross-checks two independent normaliser implementations against each
  other.
- **This shell eats backslashes inside quoted heredocs.** Writing a Windows path through
  `py -3.12 - <<'EOF'` turned `D:\20_Experiments\autoCADMCP` into control characters twice.
  Use a file written by the editor tool, or forward slashes.

## Plausible next steps

Nothing here is committed to. The push that used to come first is done.

- **The xlsx side**, which CHARTER §7 calls phase 4: 66 files use openpyxl and the four-guard
  write discipline is already documented in playbook §3. `openpyxl` is already an optional
  extra in `pyproject.toml`.
- **CI**, now that the repo is on GitHub: `windows-latest`, 3.12, a plain `pytest` (which
  already excludes `live`). `pywin32` imports without AutoCAD, which is why no module
  dispatches COM at import time. The live suite cannot run there and is not meant to --
  it skips cleanly where AutoCAD is absent, so a hosted runner is honest about what it covers.
