# autoCADMCP

An MCP server for AutoCAD whose job is to make the right thing easy and the wrong thing hard.

## Why this exists

Calling AutoCAD is not the hard part. **Knowing whether what you did is correct is the hard
part.**

pywin32 is already an API. Wrapping `e.InsertionPoint = pt(x, y)` in an MCP tool adds nothing
but latency. This server exists because every expensive failure in the drafting work it grew out
of was a *verification* failure, never an API failure — and they all had the same shape: **a
silent zero or a silent default, never an exception.**

- A render guard checked that its PNG *existed*, so when plotting started failing it measured
  the previous run's picture. Three different bands returned byte-identical ink before anyone
  noticed.
- The plot routine answered the paper-size prompt with `""`. After an OS reinstall the default
  became Letter, so every 36×24 sheet came back 11×8.5 with the plan missing. The plot
  *succeeded*. The PNG *appeared*. It was wrong for days.
- A recon kept the last xref insert it saw. One drawing has four, two unresolved, so it reported
  **0 roof lines** — not an error, just an empty answer.
- Two target lists each passed their own clearance guard, and one callout printed on top of
  another. Nothing caught it but a picture.

A server that only exposes COM reproduces all of these. So this one doesn't do that.

See [`docs/CHARTER.md`](docs/CHARTER.md) for the full argument — it is the design note this repo
was built from, carried over as the origin document.

## What it is

`cadkit/` is the kernel: the reusable ~800 lines that were carrying 469 one-shot job scripts in
a drafting folder, extracted, with the job-specific tables removed and the conventions collected
into one config module.

`cadmcp/` is the server: nine verb-shaped tools, not a mirror of the COM object model.

| Tool | Does |
|---|---|
| `cad_context` | What is open, dirty, which layouts, is AutoCAD quiescent. **Mandatory first call.** |
| `cad_get_skill` | Serves the playbook to the calling model. *The highest-value tool here.* |
| `cad_query` | Runs a read-only snippet in-process, returns structured rows |
| `cad_plan` | Runs a writer in **dry** mode: returns the proposed diff, writes nothing |
| `cad_modify` | Applies a change. Always emits a sidecar + undo token |
| `cad_undo` | Replays a sidecar backwards |
| `cad_render` | Plots a layout, **proves the page size**, and returns the image itself. Crops by sheet inches or by **model** coordinates |
| `cad_compare` | Before/after overlay of a sheet: red removed, blue added, every change a numbered region; with a workspace, renders the job's sheets against the scratch copy's and checks the sheets that should not have changed |
| `cad_check` | The standing sheet invariants: device, media, CTB, origin, title block, viewport lock |

`cad_query`, `cad_plan` and `cad_modify` take **code**, not a thousand enum parameters. That is
the central design call: the domain has an unbounded number of operations (place a callout,
retext a table cell, measure a clearance, mirror a leader) and a bounded number of *guarantees*.
Enumerate the guarantees; let the model write the operation.

## The guarantees

Each one is tied to a specific failure. [`docs/INVARIANTS.md`](docs/INVARIANTS.md) names the
scar and the code that enforces it.

1. **No write without a sidecar.** `cad_modify` records before/after for every handle it
   touches, or it refuses.
2. **No write without a dry run.** `cad_plan` first; `cad_modify` only accepts a plan it can
   hash-match.
3. **A render must prove its page size.** The expected size or raise.
4. **Never answer "is it saved" from the `Saved` flag.** A pan clears it; a COM edit can leave
   it set. Go to the file through ObjectDBX. `cad_context` reports both and labels which is
   which.
5. **Busy is the transport's problem.** "Call was rejected by callee" means AutoCAD is
   mid-command. Retry centrally — including the tier that has to restart a whole scan, because
   a rejection poisons a live enumerator.
6. **A query returning zero of something says so loudly.** A count of 0 on a category the
   caller asked about is a flagged result, not an empty list.
7. **One derived path root, never a literal.** And never from `__file__`.
8. **The server never saves a drawing.** The user saves.

## Install

Windows, AutoCAD 2023–2026, Python 3.12.

```
py -3.12 -m pip install -e .
```

Editable on purpose: the job scripts that share this kernel run under a bare `py -3.12`, so
there is one `cadkit` and the git checkout is it.

Register it per project with a `.mcp.json` beside your work — see
[`.mcp.json.example`](.mcp.json.example). The server needs `CADKIT_JOB` pointed at the job root;
it will not guess one.

## Tests

```
py -3.12 -m pytest              # 407 tests, no AutoCAD needed
py -3.12 -m pytest -m live      # 29 more: needs AutoCAD running. Opens its OWN
                                # throwaway copy of a sheet and closes it unsaved,
                                # so whatever you have open is left alone.
```

The default run uses fakes and fixtures. Several tests are the specification rather than a
check on it: `test_paths.py` asserts by AST that no module derives a path root from `__file__`,
`test_no_stdout.py` asserts nothing in the library writes to stdout (stdout is the MCP
transport), and `test_no_save.py` asserts invariant 8 structurally.

## Status

Early, and working. 407 tests pass with no AutoCAD, and 29 more drive the server over stdio
against a real session — including plan/modify/undo round trips on a throwaway copy of a real
sheet, which is what the recorder needed before it could be believed. The kernel extraction is
the solid part. `cad_check`'s expectations are PJC's: the plot-style default is
`PJCPlot.ctb`, and it is the house standard rather than the commonest value in any one job, so
expect it to have opinions about sheets that plot through something else.

**[docs/STATUS.md](docs/STATUS.md) is the file to read first** — what is built, what is still
open, and where the charter turned out to be wrong.
