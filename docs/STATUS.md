# Status — read this first

Last updated **2026-11-25**. Written to be picked up cold by a session with no memory of
building this.

## Where things stand

Built in one session on 2026-11-18 from [CHARTER.md](CHARTER.md), the design note that argued
for it. All eight tools exist, all eight invariants are enforced, and the playbook is served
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

| | |
|---|---|
| Location | `D:\20_Experiments\autoCADMCP` |
| Remote | `jcnorthrup9/autoCADMCP` — exists, empty, **nothing pushed** |
| Branch | `main`, 14 commits |
| Tests | **379 passing**, none needing AutoCAD |
| Install | `py -3.12 -m pip install -e .` — already done on this machine |
| Verified live | `cadkit` yes (read-only, 6 drawings, 2026-11-18). **The server over stdio: only as far as a correct "AutoCAD is not running"** — acad.exe was down on 2026-11-25 |

```
py -3.12 -m pytest          # 379 tests, no AutoCAD needed
py -3.12 -m cadmcp          # the server, stdio
```

## What is open

### 1. The push is blocked on auth

`git@github.com:...` answers `Permission denied (publickey)`. The keys exist
(`~/.ssh/id_ed25519`, `id_rsa`) but are not registered with the account. There is no `gh` CLI
and no credential helper, so HTTPS has nowhere to get a token. Anonymous HTTPS *reads* work,
which is how the target repo was confirmed to exist and be empty.

The user fixes this, not us. **Both remotes are already configured**, so whichever route they
take, the push is one command:

| route | remote to use |
|---|---|
| add `~/.ssh/id_ed25519.pub` to the GitHub account | `git push -u origin main` |
| `winget install GitHub.cli` then `gh auth login` (sets up an HTTPS credential helper) | `git push -u origin-https main` |

Suggest they run the auth step themselves with a leading `!` in the prompt, so its output lands
in the conversation.

**Verify with `git ls-remote origin` before claiming a push succeeded** — and note that
anonymous HTTPS reads return exit 0 with no refs while the repo is empty, which is easy to
misread as success.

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

Nothing here is committed to; the two open items above come first.

- **A live integration suite** under `tests/live/` behind the existing `live` marker: a
  plan → modify → undo → `cad_check` round trip on a **throwaway copy** of a sheet, plus a
  deliberate `MEDIA=Letter` render that must raise. The marker and the config switches exist;
  the tests do not. **Drive it through `cadmcp` over stdio, not by importing `cadkit`** — the
  CoInitialize bug survived a live check precisely because the check went in the side door.
  A `cad_render` with a real plot is also the only way to see the image block on the wire.
- **The xlsx side**, which CHARTER §7 calls phase 4: 66 files use openpyxl and the four-guard
  write discipline is already documented in playbook §3. `openpyxl` is already an optional
  extra in `pyproject.toml`.
- **CI**, if the repo ever reaches GitHub: `windows-latest`, 3.12, `pytest -m "not live"`.
  `pywin32` imports without AutoCAD, which is why no module dispatches COM at import time.
