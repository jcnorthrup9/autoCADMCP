# Revision clouds and deltas: calibration and design

Started 2026-12-05. The office convention is in the PJC Office Standards, section 7
(`OneDrive\...\PJC STANDARDS LIBRARY\01 - CAD Standards\00 - PJC Office Standards.md`). This file
is the code side: how `cad_compare` output becomes clouds, deltas and a revision row.

## Design (agreed with John 2026-12-05)
- **One LISP, used two ways:** `pjc-rev.lsp`, kept in `cfg.lisp_dir`. It draws the clouds, the deltas
  and the title-block row.
  - In the GUI: load it with APPLOAD, then run the command `PJCREV`.
  - Headless: `cad_plan(backend="headless", lisp=["pjc-rev.lsp"], code=...)` inlines the same file.
- **The Python front end** (`cadkit/revision.py`, planned) takes compare regions and returns, per sheet,
  either clouds or a whole-sheet cloud. It then emits the LISP call.
- **A batch script** runs a revision over a set of sheets on scratch copies, with an overlay of each
  sheet for review. Promoting the result into the job is John's action.

## Calibration (2026-12-05)
**Measure.** `spread` is the share of 1" cells in the drawing area (x < 32.6 on a 36x24 PJC sheet,
title block excluded) that hold at least 8 changed pixels at 100 dpi. Only pixels inside `cad_compare`'s
kept (non-speck) regions count. `churn` is changed px / before-ink px.

| Pair | Regions | Spread 1" | Churn | Clouds, grouped at 1" |
|---|---|---|---|---|
| Awad A3.1 v1 (doors) | 3 | 1.4% | 1% | 2 |
| Awad A3.1 v2–v6 | 5–8 | 3.1–4.7% | 3–7% | 4–6 |
| Awad A3.1 v7 / v8 | 13 / 11 | 6.1% | 7–9% | 9 / 8 |
| **Awad A3.1 REV1 final** | 10 | **6.2%** | 9% | **6** (checked on a render: one per real edit or cluster) |
| Awad A2.1, CS (xref side) | 0 | 0 | 0 | 0 |
| **Ajit submittal → Delta 1**, 15 sheets | 7–78 | **22–76%** | 14–224% | 1–13 (most merge into 1) |

**Rule:**
- `spread < 10%`: clouds. Single-link merge the region boxes within **1.0"**, then pad them by 1/8".
- `spread > 20%`: one whole-sheet cloud, 1/4" arcs, 0.3" inside the border, as Ajit drew it.
- 10–20%: flagged. Use clouds if there are 8 or fewer and they cover under 40% of the drawing area;
  otherwise a whole-sheet cloud.

**Excluded:**
- Ajit SN1.1 and SN1.2: their PDF underlay `SIL 2319 2047 E. Ajit Lane Fresno.pdf` is missing from
  the job.
- Awad Progress → CD draft: the Progress set was plotted on Peter's PC with Felix Titling, so every label
  differs.

**Lessons that become requirements:**
1. **The before has to be a fresh render of the last-issued DWG on the same PC.** An old PDF plotted
   elsewhere (other fonts, other ctb) lights up every label.
2. **Freeze `REV CLOUD*` in the after copy before rendering.** Otherwise the old whole-sheet cloud
   makes one region box the size of the sheet. Ajit showed 100% coverage on every sheet until this
   was done.
3. **The Ajit sheets xref `.\18-X- ….dwg`, but the files are in `xref\`.** This is the same pitfall
   as Awad. The scratch copy needs the xrefs beside the sheets, or the elevations render empty.
4. **Region boxes overstate area.** Leaders and moved text chain into long components. That's why the
   measure is cell spread, not box coverage.

Scripts, which are scratch and not kept: `calib.py` (the pairs and compare), `calib2.py` (spread and
grouping), `ajit_render.py` (stage, freeze and render). Rebuild them from this description if needed.

## Title-block tables seen in the jobs (scan of 264 DWGs, 2026-12-05)
- **Current** (Ajit, Murchison, Awad): the `Delta` is at scale 0.5, rotated 90°.
  - Row n's insert is at x ≈ 33.29 + 0.375·(n−1), y 6.75.
  - The table runs x 33.00–35.62, y 6.62–11.50. The cells are No. 6.62–7.12, Revision/Issue
    7.12–10.50, Date 10.50–11.50.
- **Older** (Crist, Cortez, MJR files): the `Delta` is at scale 0.5, not rotated, at x 31.87.
  - Revision 1 is at y 7.46, revision 2 at y 7.11.
- **Locate the table; don't hard-code it.** Search for the "Revision/Issue" / "No." text in the
  `Title Block` block, or for the existing title-block deltas.

## Status: `pjc-rev.lsp` written and tested headless (2026-12-05)
**Next session starts at "Open" below.** The spec further down is the original; where it and
this section differ, this section wins.

**Where it lives.** Two identical copies:
- `lisp/pjc-rev.lsp` in this repo, which is the version-controlled source;
- `cfg.lisp_dir` (`~/Documents/AutoCAD/Lisp`), where APPLOAD and `cad_plan(lisp=[...])` read it.

After editing the repo copy, copy it to `lisp_dir`. `cad_modify` refuses a plan whose library hash
has changed since planning.

**Calling it.**
- Headless: `(pjcrev:run n desc date layout mode boxes)`.
  - `mode` is `"clouds"` or `"whole"`.
  - `boxes` is a list of `(x0 y0 x1 y1)` in sheet inches from the sheet's lower-left corner.
  - It returns T if it drew, nil if it refused.
  - Every record goes through `cklog` as `PJCREV|<kind>|...`, and a refusal is
    `PJCREV|REFUSED|<reason>`.
- GUI: `PJCREV`. It asks for:
  - the number (defaults to the next one);
  - the description;
  - the date (defaults to today);
  - Clouds or Whole; in Clouds mode you then pick the box corners.

**How it finds the table.**
- It finds the `Revision/Issue`, `No.` and `Date` header texts in the layout's title block (a block
  or an xref).
- The title block's own grid lines then give the row pitch, the number of rows and the three cells.
- The drawing area is the title block's inner border, left of the title-block column.
- It checks everything before drawing anything, so a refusal leaves the drawing untouched.

**Decisions (John, 2026-12-05).**
- **Layers.**
  - Each cloud and the delta beside it go on `REV CLOUD n`, so they turn off together.
  - `REV n` holds only the title-block row: its delta, description and date.
  - Before drawing, it turns on every existing `REV 1`…`REV n` (on, thawed, set to plot), because
    the rows are permanent.
  - It turns off `REV CLOUD 1`…`REV CLOUD n-1`.
  - The current layer is never touched.
- **The `Delta` block is never edited.** Awad's block draws its lines on `REV 1`, which was off, so
  every delta there showed only its number. Turning the `REV` layers on fixes that. A warning
  remains for the case where a `REV` layer is the current layer.
- **When the `Delta` block is missing, it is built in the drawing.** The sheet template has no
  `Delta` block, so the spec's "copy it from the template" fallback can't work. The block is built
  with Ajit's geometry, but with its entities on layer `0`.
- **The whole-sheet cloud sits 0.3" inside the measured border**, which is 0.55,0.52 to 32.2,23.48
  on the current title block. It can be adjusted later: `pjcrev:*whole-inset*`.
- **Row text is 1/8" Arial Baltic** (older sheets used 3/32"). When text is too long for its cell,
  `textbox` measures it and the width factor squeezes it to fit. That happens to the date in the
  older layout's narrow Date cell (width 0.67).
- **A whole-sheet cloud gets no delta of its own.** The title-block row identifies it, as on Ajit.

**Findings.**
- **The older title block (Crist) has 2 rows, not 7.** Its rows run down from y 7.75 at a pitch of
  0.375. Crist and Cortez already use both rows, so a revision 3 there is refused as "table full".
- **Console:** `entdel` (and so `entmake`) only works in the current layout. `pjcrev:draw` sets
  CTAB to the layout and restores it afterwards.
- **REVCLOUD's bulge is 0.520567.** It draws counter-clockwise with positive bulges, or clockwise
  with negative ones; either way the arcs bulge outward.

**Tests** (scratch copies only, using the scripts in "Rebuild" below):

| Sheet | Run | Result |
|---|---|---|
| Awad A3.1 (xref title block) | n=3 clouds, 6 boxes | 6 clouds with deltas, row 3. The compare shows additions only. A second run refuses and the file is unchanged. |
| Ajit A5.1 | n=3 whole | The whole-sheet cloud and row 3. `REV CLOUD 1` and `2` turned off. n=1 and n=2 refused. |
| Crist A4.1 (older layout) | n=2 clouds, with the row-2 delta erased first | Row 2, a cloud clipped at the border with its delta moved to a free corner. n=3 refused as full. |
| Sheet template | n=1 clouds | The `Delta` block was built; cloud and row 1 correct. |
| Bad input | wrong date, unknown layout, Model, bad mode, malformed boxes | Each one refused. |

Those renders used `fonts="review"`, because the Awad xrefs use `archt.shx`, `archs.shx` and
`arch-ss.shx`, which aren't installed. The headless render refuses a PDF with substituted fonts by
default.

## Status: `cadkit/revision.py` written (2026-12-05)
- **`revision.plan(before_pdf, after_pdf, n=, desc=, layout=, date=)`** returns:
  - the spread, the mode, and the cloud boxes;
  - flags;
  - `lisp`, the lines that call `pjcrev:run`. Each is under 134 characters. The description and
    layout go through `set_string`.
- **Its parts:** `spread`, `group`, `pad`, `choose`, `lisp_call`, and `parse_log`, which reads
  the `PJCREV|...` records back. `compare.rasters` is now shared with `cad_compare`.
- **Grouping.** It merges the growing boxes, not only the original regions, so no two clouds
  overlap. It drops regions outside the drawing area (the title block's own changes) and lists
  them.
- **Drawing area.** The default is x < 32.6 on a 36x24 sheet. Any other paper needs
  `drawing_area=`.
- **Flags:**
  - the 10–20% band (a judgment call);
  - a `mode=` override;
  - a single region over 80% of the drawing area (an old cloud not frozen, lesson 2).
- **Refusals:** nothing to cloud in the drawing area, a bad date, `Model`, and non-ANSI text.
- **Checked against the real PDFs.**
  - Awad A3.1 REV1 gives a spread of 6.2% and 6 clouds.
  - v1–v8 match their rows in the table (spread and cloud count).
  - Churn comes out at 5%, not the table's 9%, because the scratch script's ink measure is
    unknown. Churn is reported only; the rule doesn't use it.
- **End to end on the console.**
  - The emitted lines plus the `pjc-rev.lsp` library ran on a scratch copy of the archived Awad
    set as n=3.
  - The log shows 6 clouds, 6 deltas, row 3 and DONE.
  - The render shows each cloud around a real edit.
- **Tests:** `tests/test_revision.py` (35). Suite: 605 then; 628 on 2026-12-07, with the sheet
  plotter's tests.
- **Not yet a tool.** Nothing in `cadmcp/` calls it; Open #4 is that wiring.

**Open.**
1. ~~`cadkit/revision.py`~~ Done (above).
2. **Test `PJCREV` in the GUI.** Only the console has run it so far.
3. **Moving old plan deltas (opt-in).** On sheets drawn before this, the plan deltas sit on `REV n`
   and reappear when that layer is turned on (Awad's revision 1 delta, at about 20.2,4.4). An
   opt-in step would move scale-1 deltas outside the table to `REV CLOUD k`. It edits entities the
   script didn't draw, so it should run only when asked.
4. Hook it into `cad_plan(lisp=["pjc-rev.lsp"])` and the batch script over a set of sheets.

**Rebuild of the test scripts (scratch, not kept).**
- `t.py` stages a case folder, inlines the library, runs the call and saves.
- `boxes.py` compares two PDFs, groups the regions and prints a LISP `bx` list.
- `probe.py` and `probe2.py` dump paper space, title-block texts, grid lines and `Delta`
  definitions.

## Original spec for `pjc-rev.lsp` (2026-12-05)

**Inputs.** The Python side computes these:
- revision number `n`
- description
- date `M/D/YYYY`
- layout name
- mode: `clouds` or `whole`
- for `clouds`, a list of boxes in sheet inches, already grouped and padded

**What it draws, all in paper space on that layout:**
- **Layers.** Create `REV n` and `REV CLOUD n` if missing: color 7, Continuous, plotting.
  Turn off `REV CLOUD 1` … `REV CLOUD n-1`. Never touch the current layer's state.
- **Clouds.**
  - A closed LWPOLYLINE per box on `REV CLOUD n`.
  - Arc chord about 1/2" (min 3/8", max 5/8").
  - Bulge **0.521** on every segment, positive or negative so the arcs bulge outward. That is what
    REVCLOUD's Normal style writes; both Ajit and Cortez have it.
  - Build the vertices directly; don't drive the interactive REVCLOUD command headless.
- **Whole-sheet cloud.** It follows the inside of the drawing border, 0.3" in, with 1/4" chords:
  Ajit's box is 0.3,0.2 to 32.4,23.8 on a 36x24 sheet. Measure the border per title block rather
  than hard-coding it.
- **Delta beside each cloud.**
  - INSERT `Delta` at scale 1, rotation 0, on `REV n`, attribute `1` = n.
  - Place it just outside the cloud's top-left corner and inside the drawing area.
  - A whole-sheet cloud gets no delta of its own.
- **Title-block row.**
  - Find the table by looking for the text `Revision/Issue` and `No.` inside the `Title Block`
    block, or for the existing title-block deltas. Two layouts exist (see above).
  - Pick the first empty row.
  - Delta at scale 0.5: rotated 90° in the current layout, 0° in the older one.
  - Description in caps and the date: `Arial Baltic`, 1/8", on `REV n`, in paper space, never inside
    the block.
  - Refuse if the table is full (7 rows) or a row for n already exists. That's idempotency: running
    twice must not stack duplicates, which was Ajit's bug.
- **If the `Delta` block is missing,** insert its definition from the sheet template
  `PJC - Sheet Template (36x24).dwt` (in `01 - CAD Standards\01 - Drawing Templates (DWT)`).
  - Ajit's definition: three LINEs on `REV 1`: (0,0)-(0.5,0), (0,0)-(0.25,0.433), (0.25,0.433)-(0.5,0).
  - ATTDEF tag `1`, height 0.25, `Arial Baltic`, at (0.143, 0.041).

**Console pitfalls (already hit):**
- Script lines must be ≤ 134 chars; `headless.build_script` refuses longer ones. Split strings with
  `strcat` over several `setq`s.
- Log through `cklog`; read the records back from `r.log_text`.

**Test targets.** Use scratch copies only; the job folders are read-only. Write only into
`<job>\JohnExport\`, and only when John asks.
- Awad A3.1 REV1 should give 6 clouds. Before: `JohnExport\_working\2026-12-04 headless session\awad_tools\out\A31_baseline.pdf`.
  After: `JohnExport\DRAWINGS\2026-12-04\A3.1-REVISION-1-12052026\...(revised).pdf`.
  - The sheet uses the current title block. Check whether Awad's title block is an xref,
    `20-X- Title Block.dwg`; if so, the table lives in the xref and the row goes in paper space over it.
- An Ajit sheet such as A5.1 for the whole-sheet mode. Its table already has rows 1 and 2, so this is
  also the idempotency test.
- Crist or Cortez for the older title-block layout.

The old scratch renders may be gone. Rebuild them with the staging steps under "Lessons" above.
