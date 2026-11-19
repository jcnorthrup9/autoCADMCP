# Turning `_claude/scripts` into a real AutoCAD MCP server

Written 2026-11-18 by Claude, from the inside — i.e. by the thing that has actually been
driving this library for a month. Intended to be handed to another model (Gemini) alongside
the user's own notes, so it states its evidence rather than asserting conclusions.

**Status: a proposal and a set of opinions. Nothing here is built.**

> **This is the origin document, kept verbatim. It was written before anything existed, and
> three of its claims turned out to be wrong — most importantly its evidence for invariant 5,
> and its assertion that invariant 1 is structural. It also misses that stdout is the MCP
> transport.**
>
> **Read [STATUS.md](STATUS.md) and [INVARIANTS.md](INVARIANTS.md) before acting on anything
> below.** The argument held up; several of the numbers did not.

---

## 1. What actually exists today

Counted on 2026-11-18, not estimated:

| | |
|---|---|
| Python files in `_claude/scripts` | **469** |
| ...that import `e11lib` | 349 |
| ...that are read-only | 362 |
| ...that modify a drawing | **107** |
| ...of those writers, with an `undo` | **47** |
| `.json` state / sidecar files | 421 |
| Lines in the reusable kernel | **788** |

That last row is the whole argument. The kernel is `e11lib.py` (100), `ndlib.py` (376),
`state.py` (56), `sheetsafe.py` (91), `render.py` (56), `ondisk_check.py` (50),
`verify_same.py` (26), `wait_q.py` (20), `probe_q.py` (13). **788 lines are carrying 469
scripts.** The other ~30,000 lines are one-shot job scripts — `ck_*` (47 of them), `fp_*`,
`roof_*`, `sd04_*` — that answered one correction on one sheet and will never run again.

So the honest framing is **not** "this library is almost an MCP." It is: *a very small kernel
and a very large pile of disposable scripts have grown up together, and the kernel has earned
promotion.* Most of the 469 should stay exactly what they are.

---

## 2. The thing I would most want another model to understand

**Calling AutoCAD is not the hard part. Knowing whether what you did is correct is the hard
part.**

pywin32 is already an API. Wrapping `e.InsertionPoint = pt(x, y)` in an MCP tool adds nothing
but latency. Every expensive failure on this job has been a **verification** failure, never an
API failure. From PLAYBOOK, all real:

- A render guard checked that `bandchk.png` *existed*, so when the plot started failing it
  measured the **previous run's picture**. Three different bands returned byte-identical ink
  before anyone noticed (PLAYBOOK 41).
- `render.py` answered the plot's paper-size prompt with `""`. After an OS reinstall the
  default became Letter, so every full-sheet render came back 11x8.5 with the plan missing.
  The plot *succeeded*. The PNG *appeared*. It was wrong for days (PLAYBOOK 43).
- `sd04_plan.py` kept the last xref insert it saw. Lot 2 has four, two of them unresolved, so
  it reported **0 roof lines** — not an error, just a recon with nothing in it (PLAYBOOK 43).
- A checklist row was ticked on both lots for a note that one lot's drawing never carried
  (the B&S-10 / CRC R309.1 record).
- Today: two target lists each passed their own clearance guard, and a 04 bubble printed on
  top of an 08 bubble. **Nothing caught it but a picture** (PLAYBOOK 44).

The pattern is identical every time: **a silent zero or a silent default, never an exception.**
A server that only exposes COM will reproduce all of these. A server whose job is to make the
right thing easy and the wrong thing hard will not.

---

## 3. Proposed tool surface

Small, verb-shaped, script-in. **Not** a 1:1 mirror of the COM object model.

This session has a working template in front of it: the **pyrevit MCP** already loaded here
does `get_context` → `get_skill` → `run_query` / `run_modify` → `capture_view`. That shape is
validated and worth copying almost exactly. Eight tools, not eighty:

| Tool | Does | Notes |
|---|---|---|
| `cad_context` | What is open, dirty, which layouts, active doc/space, is AutoCAD quiescent | **Mandatory first call.** Folds in `probe_q` + `fp_recon0` |
| `cad_get_skill` | Serves PLAYBOOK sections to the calling model | *Highest-value tool in the list — see §5* |
| `cad_query` | Runs a read-only Python snippet in-process, returns structured rows | One tool, not fifty. Replaces ~362 scripts' plumbing |
| `cad_plan` | Runs a writer in **dry** mode: returns the proposed diff, writes nothing | Required before `cad_modify` will run |
| `cad_modify` | Applies a change. **Always** emits a sidecar + undo token | Refuses without a matching `cad_plan` hash |
| `cad_undo` | Replays a sidecar backwards | |
| `cad_render` | Plots a layout or model window to PNG, returns the image | Asserts page size; unique filename per call |
| `cad_check` | The standing sheet invariants (device/media/CTB/origin/title block/viewport lock) | `sheetsafe.py`, promoted |

`cad_query` and `cad_modify` take **code**, not a thousand enum parameters. That is the single
most important design call, and it is why the pyrevit model works: the domain has an unbounded
number of operations (place a callout, retext a table cell, measure a clearance, mirror a
leader) and a bounded number of *guarantees*. Enumerate the guarantees; let the model write the
operation.

---

## 4. The invariants the server should enforce, each tied to a scar

These are the reason to build a server at all. Every one is currently "remember to do it",
and that is exactly why it keeps not getting done (47 of 107 writers have an undo).

1. **No write without a sidecar.** `cad_modify` records before/after for every handle it
   touches, or it refuses. Undo stops being a courtesy and becomes structural.
2. **No write without a dry run.** `cad_plan` first, and `cad_modify` only accepts a plan it
   can hash-match. Today's placement dropped from 18 to 12 targets *because* the dry run
   surfaced the failures first.
3. **A render must prove its page size.** 36x24 or raise. One line; would have saved days.
4. **Never answer "is it saved" from the `Saved` flag.** A pan clears it; a COM edit can leave
   it set. Go to the file via ObjectDBX (PLAYBOOK 42). `cad_context` should report both and
   label which is which.
5. **Busy is the transport's problem, not the script's.** "Call was rejected by callee" means
   AutoCAD is mid-command. **196 of 469 files reinvent a retry loop.** The server retries once,
   centrally, and everything above it gets simpler.
6. **A query returning zero of something says so loudly.** Structured results should carry
   counts, and a count of 0 on a category the caller asked about is a flagged result, not an
   empty list. This is the PLAYBOOK 43 failure mode in one rule.
7. **One derived path root, never a literal.** `JOB` was a hardcoded `D:` junction; drawings
   opened through it never matched the live document's `FullName`, and ObjectDBX refuses it
   outright. Scripts asserted "not open" with the file open on screen.
8. **The server never saves a DWG.** The user saves. That rule has held all month; keep it.

---

## 5. The part that matters most, and is easiest to get wrong

**`cad_get_skill` is the highest-value tool in the list, and it is not a CAD feature.**

PLAYBOOK.md is 45 sections of hard-won, non-obvious, non-recoverable knowledge: that a
dimension's bounding box spans its extension lines so dimensions must be measured by their
text box; that beam tag bboxes include their leaders and are 110" wide; that a table bbox wider
than the sum of its columns means breaking is on; that a bearing wall sits exactly 15" inside
the roof edge on this plan. **None of that is derivable from the API.** A model without it
will confidently produce plausible, wrong drawings — and the drawings get stamped and built.

The pyrevit server gets this right: `get_skill("revit-scripting")` is a *required* step, not a
nicety. Copy that. Serve PLAYBOOK by section, make the first call mandatory, and keep writing
to it — it is the actual product. The COM wrappers are commodity; the playbook is not.

---

## 6. What I would NOT build

- **A 1:1 COM wrapper.** `AcadBlockReference.InsertionPoint` as a tool is a worse pywin32.
- **A tool per sheet or per correction.** That is what the 469 scripts are, and it does not
  scale into a tool list a model can read.
- **Anything that saves, plots-to-plotter, or emails.** Irreversible and outward-facing.
- **A "place this callout sensibly" tool.** Placement rules are per-sheet and measured
  (PLAYBOOK 21). Bake in the *guards*, not the judgment.
- **A rewrite of the 469 scripts.** They are a correction-by-correction audit trail of a permit
  resubmittal. Leave them. Extract the kernel and let them keep importing it.

---

## 7. A staged path

- **Phase 1 — make the kernel a package.** `cadkit/` with `com.py`, `paths.py`, `state.py`,
  `render.py`, `sheet.py`, `sidecar.py`. Pure refactor, no MCP yet, ~788 lines to start. The
  469 scripts keep working via a shim. **This phase alone pays for itself** — it is where
  invariants 5, 6 and 7 land.
- **Phase 2 — wrap it.** The eight tools above. The `anthropic-skills:mcp-builder` skill in
  this session is written for exactly this and should be loaded before writing the server.
- **Phase 3 — move PLAYBOOK behind `cad_get_skill`** and make it the mandatory first call.
- **Phase 4 — only then** consider a second host (Revit is already served by pyrevit; the
  interesting target is probably the xlsx checklist side, which has its own four-guard write
  discipline in PLAYBOOK 3 and 66 files using openpyxl).

---

## 8. Open questions — these are the user's calls, not mine

1. **Who is the consumer?** Only this workflow, or other drafters? That decides whether the
   tools can assume PJC conventions (title block at 0,0, `acad.ctb`, ARCH D) or must discover
   them. Assuming them is far simpler and probably right for now.
2. **One server per host application, or one "drafting" server?** I would start with AutoCAD
   only.
3. **Does the sidecar/undo log become the permanent record of a submittal?** If yes it needs a
   stable on-disk format and should not live in a scratch folder. This is worth deciding early
   — it is the thing that makes the work defensible to a plan checker.
4. **How much does the server refuse?** My bias: refuse hard and early (no write without a
   plan, no render without a size check). Friction at the right moment is the entire value.

---

## 9. A note for whoever reads this next

The temptation with a library this size is to expose all of it. Resist that. The 469 scripts
are not the asset — they are the *exhaust*. The asset is 788 lines of kernel and 45 playbook
sections describing how this particular set of drawings actually behaves, both of which fit in
one head and one context window.

Build the small thing that makes the big pile unnecessary.
