# Sidecar schema 1

A sidecar is the record of one change: what was touched, what it was before, what it became,
and what guidance the writer had. It is how `cad_undo` works, and it is meant to answer "what
did you change on this drawing, and when" to someone who was not there.

They are **permanent**. They live in the job tree, in the job's git:

```
<job>/_claude/sidecars/
  index.jsonl                  one line per operation, append-only
  2026/11/
    20261118T214403Z-7f3c9a21_cad_modify.json
    20261118T221015Z-a13bc902_cad_undo.json
  scratch/plans/               (actually under _claude/scratch) unclaimed dry runs
```

`index.jsonl` exists so an auditor reads one file to see the sequence. `op_id` is
`<utc-basic>-<8 hex>`, which sorts in time order without needing a lock.

## The record

```json
{
  "schema": "cadkit.sidecar/1",
  "op_id": "20261118T214403Z-7f3c9a21",
  "kind": "apply",
  "undoes": null,
  "tool": "cad_modify",
  "created_utc": "2026-11-18T21:44:03Z",
  "actor": {"host": "...", "user": "...", "cadkit": "0.1.0", "python": "3.12.10"},
  "plan": {
    "plan_id": "7f3c9a21bd04e817",
    "plan_hash": "sha256:...",
    "code": "<the snippet, verbatim>",
    "code_sha256": "..."
  },
  "intent": "place the 04/05 callouts using this sheet's own geometry",
  "target": {
    "dwg": "C:\\...\\2071\\18-Ajit S3.1 - Roof Framing Plan - Lot 2.dwg",
    "mtime_ns": 1795067080000000000,
    "size": 1064867
  },
  "ops": [ ... ],
  "counts": {"modify": 19, "create": 16, "delete": 0, "total": 35},
  "ops_digest": "sha256:...",
  "verify": {
    "sheet_check": "PASS",
    "unrecorded": [],
    "render": {"png": "...", "page_size_in": [36.0, 24.0], "ink_pct": 3.12}
  },
  "undo": {"status": "available", "undone_by": null}
}
```

`plan.code` is stored verbatim, not just its hash. A record that cannot show what was run is
not a record.

## Ops

Three kinds, one shape. Floats are rounded to six decimal places — COM returns
`-982.15736116877`, and a dry run re-executed a second later has to reproduce the digest.

### `modify`

```json
{"i": 0, "kind": "modify", "handle": "2C0B3",
 "object": "AcDbBlockReference", "layer": "A-ANNO-NOTE",
 "before": {"InsertionPoint": [-982.157361, 3175.886236, 0.0], "dyn.Angle2": 4.712389},
 "after":  {"InsertionPoint": [148.46, 1358.21, 0.0], "dyn.Angle2": 1.570796},
 "applied": true}
```

Property names are namespaced because AutoCAD has three different setters:

| prefix | reached through |
|---|---|
| *(none)* | a plain COM property |
| `dyn.` | `GetDynamicBlockProperties()`, matched on `PropertyName` |
| `attr.` | `GetAttributes()`, matched on `TagString` |

### `create`

```json
{"i": 1, "kind": "create", "handle": "228CF",
 "object": "AcDbLine", "layer": "D-DETAIL-LINE",
 "before": null,
 "after": {"spec": {"kind": "Line", "layer": "D-DETAIL-LINE",
                    "p1": [520.0, -844.0, 0.0], "p2": [650.0, -844.0, 0.0]}},
 "applied": true}
```

`layer` is **mandatory**. It is what makes the delete on undo safe.

### `delete`

```json
{"i": 2, "kind": "delete", "handle": "1C170", "layer": "A-ANNO-NOTE",
 "before": {"restore": {"kind": "InsertBlock", "name": "DETAIL CALLOUT-SECT",
                        "point": [...], "scale": 1.0, "rotation": 0.0}},
 "after": null, "applied": true}
```

A delete with no `restore` spec is **refused at record time**, by `cadkit.sidecar.Sidecar.add`.
A change that cannot be undone is not a change this server makes.

## Undo

`cad_undo` walks the ops in **reverse index order** — two edits to one handle only undo
correctly backwards — and:

* **`modify`** → re-resolve the handle, verify object and layer still match, write `before`
  back. A mismatch is `skipped` with a reason, never a guess.
* **`create`** → delete, subject to the layer check below.
* **`delete`** → re-create from `before.restore`.
* **a handle that no longer exists** → `skipped`, not an error. A handle someone already
  removed is nothing to do, and this is the behaviour the source's own `undo()` had.

It is **dry by default**. Applying writes a *new* sidecar with `kind: "undo"` and
`undoes: <op_id>`, and stamps `undo.status: "undone"` on the original — so the undo is itself
auditable and itself undoable. It never saves the drawing.

### Headless records

A record written by `cad_modify(backend="headless")` carries two extra keys:

```json
"backend": "headless",
"headless": {"workspace": "<scratch workspace root>", "origin": "<the job drawing>",
             "snapshot": "<byte copy of the scratch drawing taken before the run>",
             "sha_before": "...", "sha_after": "..."}
```

`target.dwg` is the **scratch copy**, never the job drawing. The ops are the measured
difference between an `entget` dump before and after the script (`cadkit.entdump`), so a
`modify` op's keys are DXF group codes, `dxf.<code>`, with a repeated code numbered by
position (`dxf.10#3` is a polyline's fourth vertex), and `create`/`delete` carry the whole
object as `{"type", "tags"}`.

Undo does not replay the ops. It copies `snapshot` back over `target.dwg`, and only if the copy
still hashes to `sha_after`: anything else means a later edit, which a restore would erase. The
undo's own record is headless too, with a snapshot of the state it replaced, so it can be
undone in turn.

### The layer check

Inherited from the source's `fp_undo.py`, whose own comment is the rationale: *a stale or wrong
handle file cannot delete someone else's work.*

| situation | rule |
|---|---|
| the op records a layer | the entity's **current** layer must still equal it |
| no recorded layer (adopted legacy) | the current layer must be in `undo_ok_layers` |
| no recorded layer, no allowlist | **refused** |

The first case is strictly stronger than an allowlist: a stale handle cannot match a layer it
never recorded. A refusal aborts the whole undo *before* anything is deleted.

## Reading older records

421 pre-cadkit sidecars exist, and none carries a version, so they are recognised by shape and
adopted on read. An unrecognised shape is **refused**, not guessed at.

| source shape | becomes |
|---|---|
| `{dwg, rows: [{h, det, before: {x,y,a2,d1}, after: {...}}]}` | `modify` ops; `x`/`y` → `InsertionPoint`, `a2` → `dyn.Angle2`, `d1` → `dyn.Distance1` |
| `{created: ["228CF", ...]}` | `create` ops, handle only — so undo is delete-only and needs the allowlist |
| `*_handles.txt`, one handle per line | `create` ops via `sidecar.from_handle_file(path, dwg, layer=...)` |

## Why renders are referenced, not stored

`verify.render` records a path, the asserted page size and the ink percentage — not the image.
A job's `.gitignore` excludes `*.png` and `*.pdf`, and a hash plus a measurement is the
defensible artifact anyway: it says the plot came back on the right paper and how much ink was
in the window. Keeping the picture would make the record large without making it stronger.

## What this does not guarantee

Invariant 1 is "no write without a sidecar, **or a loud failure**" — not the stronger claim.
A snippet holds a live COM entity and can set a property directly, bypassing the recorder.
`cad_modify` re-runs the dry pass afterwards and reports `verify.unrecorded` with `ok: false`
for anything that differs but was not recorded. See
[INVARIANTS.md](INVARIANTS.md#1-no-write-without-a-sidecar).
