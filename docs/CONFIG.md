# Configuration

Every drafting convention lives in `cadkit/config.py` and nowhere else. The point is not
flexibility — it is that `cad_check` can assert these hard, and an assertion anything can
satisfy catches nothing.

Precedence, lowest to highest:

1. the defaults in `cadkit.config.Config` (these are PJC conventions)
2. `cadkit.toml` at the job root
3. the environment

## The job root

The one setting with **no default**. `cadkit.paths` takes it from an explicit argument, then
`CADKIT_JOB`, then by searching upward for a `cadkit.toml` — and **refuses** rather than
guessing. It will never derive it from the package location; see
[invariant 7](INVARIANTS.md#7-one-derived-path-root-never-a-literal) for the bug that rule
exists to prevent.

```
CADKIT_JOB      the job root. Required for the server.
CADKIT_STATE    replaces <job>/_claude for everything below. Relative = relative to the job.
                Must be inside the job. Default <job>/_claude
CADKIT_SCRATCH  where renders, state dumps and headless workspaces go. Default <state>/scratch
CADKIT_ACC      accoreconsole.exe, for headless runs (key acc_exe; acc_timeout, default 90 s)
CADKIT_LISP_DIR the only folder cad_plan(lisp=[...]) inlines libraries from, by name
                (key lisp_dir; default ~/Documents/AutoCAD/Lisp)
CADKIT_STANDARDS the office's standards TOML that cad_check checks against (key standards;
                default none). For PJC: PJC STANDARDS LIBRARY/01 - CAD Standards/pjc_standards.toml
CADKIT_HOME     the autoCADMCP checkout, for the shim's import fallback
CADKIT_LOG      DEBUG | INFO | WARNING | ERROR. Default INFO, to stderr.
```

`CADKIT_STATE` exists for a job whose owner forbids writing at its root. The Awad job (20-3383)
is one: its rule is "write only inside `JohnExport`", so there it is `JohnExport/_claude`.

Derived from the state root:

| | |
|---|---|
| sidecars | `<state>/sidecars/<YYYY>/<MM>/` plus `index.jsonl` |
| plans | `<state>/scratch/plans/` |
| headless workspaces | `<scratch>/workspaces/<stamp>_<name>/` with `workspace.json` |

Sidecars are in the job tree on purpose, so they are in the job's git. They are the record of
what was changed and are meant to be defensible to a plan checker; see [SIDECAR.md](SIDECAR.md).

## Keys

Each one replaced a literal scattered through the source library.

### Sheet geometry

| key | default | replaces |
|---|---|---|
| `sheet_w`, `sheet_h` | `36.0`, `24.0` | `ndlib.SHEET_W/SHEET_H` |
| `sheet_tol` | `0.01` | the inline tolerance in `outside_sheet` |

`assert_page_size` accepts **either orientation**, so a 24×36 portrait sheet passes against a
36×24 setting. That is not laxness: ARCH D is one paper, and the plot's orientation is a page
setup choice. What it rejects is a *different* paper — ANSI D at 34×22 is close to ARCH D and
fails, which is the discrimination that matters.

### The standing invariants `cad_check` asserts

| key | default | notes |
|---|---|---|
| `plot_origin` | `(0.0, 0.0)` | a nonzero origin silently shifts everything that plots |
| `title_block_at` | `(0.0, 0.0)` | |
| `ctb` | `"PJCPlot.ctb"` | the house plot style. `ctb = ""` disables the check -- **not** `null`, which TOML has no spelling for. It is the standard rather than the majority: see [the note below](#why-the-ctb-default-flags-more-than-it-clears) |
| `media_hint` | `"ARCH"` | matched case-insensitively **as a substring** of `CanonicalMediaName`, so it accepts `ARCH_full_bleed_D_(24.00_x_36.00_Inches)` and rejects `Letter`. Empty disables the check. |
| `require_locked_viewports` | `true` | an unlocked viewport silently reframes the sheet on the next pan |

#### Which of these `cad_modify` can repair

A finding is only half an answer if nothing can act on it. Measured against AutoCAD 2025 on
2026-11-27, on a throwaway copy of a real sheet:

| finding | repairable | how |
|---|---|---|
| `ctb` | yes | `StyleSheet` is writable, sticks, and dirties the document |
| `device` | yes | `ConfigName` |
| `media` | yes | `CanonicalMediaName` |
| `title_block` | yes | it is an ordinary entity; it always was |
| `plot_origin` | **no** | `PlotOrigin` is read-only over COM -- refused as a tuple and as a point variant alike |

So the plot-origin finding is detect-only, and that is a property of AutoCAD rather than an
oversight here. Fix it in the page setup dialog, or by setting the media whose margins produce
it. `cadmcp.recorder.NON_GRAPHICAL` is the table of what a layout write may touch, and
`GUARDED_PROPERTY` ties it to these finding keys so a newly guarded writable property cannot
quietly go unlisted.

Writes of this class are **announced**: `cad_modify` puts one line per applied sheet-setup
change at the front of its flags, naming the layout, the property and both values. A change to
the device, the media or the plot style table is the same class of change as the empty
paper-size answer that sent every 36x24 sheet to Letter, and it does not get to scroll past as
one op among many.

#### Why the `ctb` default flags more than it clears

`PJCPlot.ctb` is the house plot style, and this default was set to it on 2026-11-27 at the
user's direction. It is worth being explicit that this makes `cad_check` **noisier**, not
quieter. An ObjectDBX survey of the 44 Ajit deliverables that day:

| plot style | plotted layouts |
|---|---|
| `acad.ctb` | 28 |
| `PJCPlot.ctb` | 23 |

(Plus one `monochrome.ctb`, on a `LIBRARY REVIEW 2` layout that `skip_layout` already
excludes -- which is the fence working.)

So the previous `acad.ctb` default agreed with a bare majority of the set. The split is not
noise, though: the sheets PJC drew -- A4.x, A5.1, A6.1, CS, D1.x, E1.1, S1.x, S2.1 -- are on
`PJCPlot.ctb`, while the boilerplate notes sheets (A0.x, SN1.x, EN1.x), the whole plumbing
set, the SD foundation/framing details and S4.1 are on `acad.ctb`. And **S3.1 is `PJCPlot.ctb`
on Lot 1 and `acad.ctb` on Lot 2** -- the same sheet, two lots, two plot styles. That is
exactly the drift a standing invariant exists to surface, and it is invisible while the
default matches whichever sheet you happen to be looking at.

A flag here means "this sheet is not on the house plot style", which is a statement about the
sheet. If a particular job genuinely plots through something else, that job says so in its own
`cadkit.toml`; the fix is never to lower the shipped default to match one drawing.

### Fences

| key | default | notes |
|---|---|---|
| `skip_layout` | `LIBRARY\|REVIEW\|DRAFTS\|^Layout\d*$` | was duplicated **verbatim** in two source files |
| `tb_base` | `{"title block"}` | exact layer names, casefolded |
| `tb_hint` | `title\|sheet\s*(no\|number)\|border` | layer-name only — never a block-table call, see [invariant 4](INVARIANTS.md#4-never-answer-is-it-saved-from-the-saved-flag) |
| `undo_ok_layers` | `[]` (empty) | layers `cad_undo` may delete from when a sidecar records no layer. **Empty means refuse every such delete** — it fails closed. |

`undo_ok_layers` only matters for *adopted legacy* records. For anything written by this
server, the layer recorded at creation is the authority, which a stale handle file cannot match
by construction.

### Render

| key | default | notes |
|---|---|---|
| `plot_offset` | `"0,0"` | `PLOT_OFFSET` |
| `py_raster` | `""` | `PY_RASTER`. Empty means rasterize in-process. **Do not set this to a versioned interpreter path** — a hardcoded `py -3.11` is exactly what an OS reinstall broke. |
| `dpi_full`, `dpi_crop` | `60`, `150` | |
| `plot_timeout` | `90.0` | seconds to wait for `-PLOT` |

### Office standards

| key | default | notes |
|---|---|---|
| `standards` | `""` (none) | `CADKIT_STANDARDS`. The office's standards TOML. Set, `cad_check` also checks fonts, printed text height and plot style (`cadkit.standards`, playbook §50). A path, not a default: the file is the office's, and where it lives is each user's setup. |
| `refuse_font_substitution` | `true` | a headless PDF whose console run reported a missing font is refused (Office Standards §2). `cad_render(fonts="review")` returns it marked `deliverable: false`. |

The standards file's shape (all heights are plotted inches; fractions may be strings):

```toml
[standards]  name, status
[text]       style = "Arial Baltic", fonts = ["arial.ttf", ...], families = ["Arial"],
             min_plotted = "3/32"           # required: style, fonts, min_plotted
[heights]    note, dimension, label, subtitle, title
[plot]       ctb = "PJCPlot.ctb", media_hint = "ARCH"   # these override ctb/media_hint here
[pdf]        fonts = ["ArialMT", "Arial-"]   # prefixes a PDF's fonts may start with
[revisions]  delta_block, delta_layer, cloud_layer
```

### COM

| key | default | notes |
|---|---|---|
| `dbx_versions` | `("25","24","23","")` | the ObjectDBX ladder. 62 source files hardcode `.25`, so one AutoCAD upgrade breaks all of them at once. |
| `retry_n`, `retry_wait` | `20`, `1.5` | tier 1: one call |
| `robust_n`, `robust_wait` | `8`, `3.0` | tier 2: a whole scan |

### The guarantees, as switches

| key | default | notes |
|---|---|---|
| `require_plan` | `true` | **Do not turn this off.** It defeats invariant 2; it exists for tests. |
| `require_skill` | `true` | writers refuse until `cad_get_skill` has been called |
| `plan_ttl` | `900.0` | how long a dry run stays claimable |

## Legacy environment variables

The names the source scripts already use are honoured, so a script and the server read the same
setting: `MEDIA` → `media_hint`, `PLOT_OFFSET` → `plot_offset`, `PY_RASTER` → `py_raster`.

`TBL`, `ONLY` and `LAY` are deliberately **not** config. They are one-off switches on individual
scripts and belong as arguments.

## Example

```toml
# <job>/cadkit.toml -- its presence also marks the job root for the upward search.
[cadkit]
sheet_w = 36.0
sheet_h = 24.0
ctb = "PJCPlot.ctb"
media_hint = "ARCH"
undo_ok_layers = ["D-DETAIL-LINE", "A-ANNO-NOTE"]
skip_layout = "LIBRARY|REVIEW|DRAFTS|^Layout\\d*$"
```

An unknown key is ignored rather than fatal: a job's config outliving a key rename must not
stop the server starting.
