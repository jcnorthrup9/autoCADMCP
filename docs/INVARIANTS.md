# The eight invariants

Each one exists because something expensive went wrong. This file names the failure, the code
that now enforces the rule, and the test that proves it — and where the guarantee is weaker
than [the charter](CHARTER.md) claims, it says so.

The pattern behind every entry is the same: **a silent zero or a silent default, never an
exception.** Nothing on this list was caught by a crash. They were all caught late, by a human
noticing a drawing was wrong.

---

## 1. No write without a sidecar

**The scar.** 107 scripts in the source library modify a drawing. 47 have an undo. Writing one
is a courtesy, and courtesies get skipped under deadline.

**The code.** `cadkit.sidecar` — one schema over what used to be two incompatible conventions
(before/after rows for edits, a `*_handles.txt` list for new geometry). `cadmcp.recorder`
produces the ops; `cad_modify` writes the record before it reports success. A `delete` op with
no restore spec is **refused at record time**, so an irreversible change cannot reach a
sidecar.

**Where this is weaker than the charter says.** The charter calls undo "structural". It is not,
quite. A snippet is handed a real COM entity, and `e.InsertionPoint = pt(x, y)` works whatever
names the sandbox provides. What the server can do is *notice*: after applying, it re-reads
every property it recorded and checks that the drawing holds the recorded value. A
disagreement comes back as `SIDECAR INCOMPLETE` with `ok: false`, naming the handle, the
property, what was recorded and what is actually there. The sidecar is still written, so the
change is still undoable.

**What that check does not catch, stated plainly.** It verifies the properties the sidecar
*claims*. A snippet that sets some unrelated property directly — recording a `TextString` edit
through `ops` while also assigning `e.Layer` behind it — leaves nothing for this to compare,
and it will not be noticed.

The first implementation tried to be broader and was worse. It compared the live value against
what a *fresh dry run proposed next*, which asks "would re-running this writer do more work?".
For any writer that is not idempotent — append, increment, nudge by a delta, renumber — the
answer is always yes, so a live append reported `SIDECAR INCOMPLETE` on a write that had
landed perfectly. It also did not actually detect the out-of-band case it was aimed at, since a
property the writer never touches does not appear in the re-run's ops either. A guard that
cries wolf on correct work is worse than a narrower guard that does not, because it teaches a
caller to ignore the one flag that matters most.

So the honest guarantee is **"no write without a sidecar, or a loud failure."** That is worth
having. It is not the same claim.

**Tests.** `test_sidecar.py` — 30 cases, including the refusal of an un-restorable delete and
all three legacy shapes adopting into schema 1.

---

## 2. No write without a dry run

**The scar.** A callout placement dropped from 18 targets to 12 *because* the dry run surfaced
the failures first. Six placements that would have been wrong, caught for free.

**The code.** `cadmcp.planstore`. `cad_plan` runs the writer with nothing connected and records
what it would do; `cad_modify` puts five gates between that plan and the write:

1. the plan exists and has not expired
2. `plan_hash` is the one we issued
3. the code is byte-identical to what was planned
4. the drawing's `mtime_ns` has not changed
5. **a fresh dry run, right now, produces the same `ops_digest`**

Gate 5 is the one that matters and the only one a caller cannot satisfy by replaying its own
arguments. A drawing can change without its mtime moving — an unsaved COM edit does exactly
that, which is [PLAYBOOK 42](../cadmcp/skills/playbook.md)'s whole subject. So the plan is
re-derived against the live drawing and compared, and anything that moved underneath fails
closed.

`ops_digest` sorts handles and rounds floats to six places, because COM returns
`-982.15736116877` and a re-read has to reproduce the digest for any of this to work.

**Tests.** `test_planstore.py` — one test per gate, plus float-noise tolerance and replay
refusal.

---

## 3. A render must prove its page size

**The scar.** The plot routine answered `-PLOT`'s paper-size prompt with `""`, meaning "accept
the default". After an OS reinstall the default became Letter, so every 36×24 sheet came back
11×8.5 with the plan missing. **The plot succeeded. The PNG appeared.** It was wrong for days.

The source has since fixed the *request* — it names the layout's own `CanonicalMediaName`
explicitly. Nothing checked the *reply*.

**The code.** `cadkit.render.assert_page_size`, six lines, and `plot_to_pdf` cannot return
without calling it. Either orientation passes; ANSI D at 34×22 does not, which is the tolerance
that matters since it is close to ARCH D and is not the same paper.

**The related scar.** A guard checked that `bandchk.png` *existed*, so once plotting started
failing it measured the previous run's picture. Three different bands returned byte-identical
ink before anyone noticed. Every output filename here is unique per call, so there is no
previous run to measure.

**Tests.** `test_render.py` builds both papers for real and demands one passes and the other
raises. Also that the crop window is measured from the bottom-left — getting that inverted
crops the wrong half of a sheet and looks entirely plausible.

---

## 4. Never answer "is it saved" from the `Saved` flag

**The scar.** `Saved` means "the in-memory drawing differs from the file". A pan clears it, so
a drawing you never edited looks dirty. A COM edit can leave it set, so a drawing you *did*
edit looks clean. And it never says *which* edits are unsaved.

**The code.** `cadkit.dbx` opens a **copy** through ObjectDBX, which does not touch the live
session. `cad_context` returns both signals with an `authority` string that is always present
and always says the same thing, because the failure mode is a caller forgetting which of the
two numbers it is reading.

`check_disk` defaults to the active document only: a DBX open costs about three seconds, and
checking ten documents would make the mandatory first call feel broken.

**Also enforced here.** `dbx.blocks()` refuses outright, with the measurement as the reason —
`Blocks.Count` at 4.80 s and an outright hang enumerating 19 definitions, because touching an
xref block definition makes DBX resolve the xref from disk. The source carries that finding as
a comment. A comment is advice; a refusal is enforcement.

---

## 5. Busy is the transport's problem

**The charter is wrong on its evidence here, and the invariant is better than its argument.**

It reads: *"196 of 469 files reinvent a retry loop. The server retries once, centrally, and
everything above it gets simpler."* Re-counted against the source:

| | |
|---|---|
| files that **define** `def retry` | **2** |
| files that **call** `retry(` | 196 |
| files that import `e11lib` | 350 |
| files that import `rt.robust` | **30** |

Tier 1 — retry one call through a transient `rejected`/`busy`/`-2147418111` — was already
centralised and already adopted by 196 files. Centralising it again buys nothing. The real gaps
are:

* **Tier 2 is barely adopted.** `rt.robust` re-runs a *whole scan*, because a rejection
  mid-enumeration poisons the live enumerator and retrying one property cannot fix it. It lives
  in an 18-line module the charter's 788-line kernel count omits, and 30 of 469 files use it.
* **The entity swallow is invisible.** Every COM walk is wrapped in `try: blk.Item(i) / except
  Exception: continue`. That is *correct* — mid-command AutoCAD raises on arbitrary `Item(i)` —
  but it drops entities silently, and a short list reads as a clean answer.

**The code.** `cadkit.com` has both tiers and `walk_block`, which keeps the swallow and
**counts** it. A caller seeing `skipped > 0` knows its count is a floor, not a total.
`cad_check` treats a non-zero skip as a finding, because ordinal position is what decides which
viewport is a layout's own pseudo-viewport.

**One implementation, not two.** The source has two different "real viewport" walks —
`e11lib.layout_viewports` indexes `blk.Item(i)`, `sheetsafe.py` iterates `lay.Block` — and an
exception swallowed mid-walk can make "first viewport" land on a different entity in each.
Since the whole first-viewport-is-fake rule is positional, there is now exactly one way to
count.

---

## 6. A query returning zero says so loudly

**The scar.** A recon kept the last xref insert it saw. One drawing has four, two unresolved,
so it reported **0 roof lines** — not an error, just a recon with nothing in it.

**The code.** `cadkit.results.Result`. A result is not a list: it is rows plus the counts of
what the caller *declared* it was hunting, and a zero on a declared category is a flag placed
above the rows in the payload. `Result.__bool__` is deliberately **not** emptiness — it is
trustworthiness — because `if result:` on a plain list is precisely how a silent zero reads as
"nothing to do".

`out.expect("beams")` is the whole mechanism. A category nobody declared may legitimately be
empty; one the caller asked about may not be empty quietly.

---

## 7. One derived path root, never a literal

**The scar.** `JOB` was a hardcoded `D:` path. That is a junction onto the same tree, so
`os.path.exists` follows it happily — but an open document's `FullName` is the `C:` path, so
every `normcase` match failed and lot-parameterised scripts asserted *"… is not open"* with the
drawing open on screen. ObjectDBX refuses a junction outright.

35 of the 469 scripts still carry a hardcoded `JOB` literal; 26 of those are the `D:` form.

**The code.** The source fixed it by deriving the root from `__file__` — correct, but *only*
because the scripts folder sits two levels inside the job. An installed package resolves the
same expression to `site-packages`. So `cadkit.paths` takes the root from an argument, then
`CADKIT_JOB`, then an upward `cadkit.toml` search, and **refuses rather than guessing**.

`test_paths.py` asserts by AST that no module in `cadkit` feeds `__file__` to a path builder.
The invariant is a test, not a comment.

`SCRATCH` is also no longer the code directory — in the job folder it *is* the scripts folder,
which is why ~1,900 generated files sit among 469 sources. The one deliberate exception is
`cadkit.compat`, which keeps pointing there so the existing scripts keep finding each other's
output.

---

## 8. The server never saves a drawing

**The code.** `tests/test_structural.py` scans both packages for `.Save` and `.SaveAs` and
fails if either appears. The charter says this rule "has held all month" by discipline —
discipline is also what 60 of 107 writers lacked an undo for.

Nothing plots to a plotter and nothing emails. **The user saves.**

**The headless form (2026-12-04).** `cadkit.headless` runs `accoreconsole.exe`, and a script
that edits must end in `_.QSAVE` or the edit is lost. So the invariant reads, exactly: **the
server saves only scratch copies, never the user's drawing.**
- `headless.guard_save` refuses a save unless the drawing is inside a named scratch root and
  has no `.dwl` lock beside it.
- `cadkit.workspace` builds that scratch root from copies.
- A second structural test scans string constants: the save command may be spelled only in
  `cadkit/headless.py`.
- Moving an edit back into the job is the user's action. `Workspace.promotions()` lists what
  changed and where it came from, and flags a conflict if the original also changed. It copies
  nothing.
- `cad_modify(backend="headless")` (`cadmcp/headless.py`) is the only tool route to a headless
  save. Its reply leads with `SAVED THE SCRATCH COPY ..., not the job drawing` and carries the
  `promote` list, so the copy to make is in front of the user, not in a log.

**Invariants 1 and 2 headless.** There is no recorder in AutoLISP, so the sidecar's ops are
*measured*: `cadkit.entdump` dumps the drawing before and after the body in the same run, and
the per-handle difference is the change. A plan is that difference from a run that does not
save. Gate 5 cannot re-derive the ops without running the writer, and that run is the write, so
gates 1-4 run first, the copy is snapshotted, the script runs and saves, and the digest of what
actually happened must equal the plan's. If not, the snapshot is put back and the call refuses.
Undo restores the snapshot byte-for-byte, and refuses if the copy changed since. What the dump
does not cover (header variables, views, dictionaries) is outside both the plan and the sidecar.

---

## A ninth, which the charter does not mention

**stdout is the MCP transport, and this codebase prints everywhere.**

461 of the 469 source scripts call `print()`; 116 call `sys.stdout.reconfigure`; zero use
`logging`. Several functions promoted into `cadkit` printed from inside themselves — `robust`
announced each restart, `sheetsafe` printed its table.

One stray print inside a tool corrupts the JSON-RPC stream, and the failure does not look like
a bad line. It looks like a dead server.

So `cadkit.log` writes to stderr and sets `propagate = False` (the root logger may have a
stdout handler installed by something else in the process), and `test_structural.py` forbids
`print`, `stdout.write` and `stdout.reconfigure` across both packages, exempting only the
console entry points. `test_server_stdio.py` drives the real server as a subprocess, because
this is the one failure that only appears when stdout really is the transport.

The shims and CLIs keep their stdout. Keeping a script's output byte-identical is the whole
point of a shim.
