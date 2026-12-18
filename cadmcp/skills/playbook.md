# Playbook — durable lessons

Not a log. Only what stays true across packages; job state lives in `PROGRESS.md`.

## 1. Interpreters
**`py -3.12`** for everything. **`py -3.11` NO LONGER EXISTS** — the 2026-11-12 clean install
left 3.12 only, so the old "3.12 for COM, 3.11 for xlsx/PDF/DXF" split is dead. Re-measured
2026-11-18 under 3.12 — and this entry was WRONG until then, claiming ezdxf, shapely and PIL
were missing when all three are installed: **pywin32 OK, openpyxl OK, pymupdf OK** (`fitz`
still imports but warns — use `pymupdf`), **ezdxf 1.4.5 OK, shapely OK, Pillow 13.0.0 OK**.
`matplotlib` is unverified. **`mcp` and `pytest` were MISSING** and were installed on 11/18 to
build the MCP server. Do not assume a script that ran in October still has its imports — and
do not assume this list is current either. Checking costs nothing:
`py -3.12 -c "import importlib.util as u; print(u.find_spec('ezdxf'))"`. **Never `python -I`** on a
project script: `-I` implies `-P`, dropping the script's own directory from `sys.path`, so
`import e11lib` fails.

**Never retype an MText literal — copy `TextString` off the live entity.** MText formatting codes are full of backslashes, and several are valid Python escapes: in a plain literal "\f" becomes a FORM FEED, silently corrupting the font run while the string still looks right in the source. A raw string fixes it, but writing the file through a shell heredoc can eat the backslashes again before Python ever sees them (hit 11/07, twice). The reliable pattern is to read the source entity and reuse its `TextString`, `Height`, `Width`, `StyleName` and `Layer` directly — byte-identical by construction, and it documents where the content came from. If a literal is unavoidable, assert it against the live source before writing anything.

## 2. COM gotchas
- `AttributeError: <unknown>.Count` on `a.Documents`, or `TypeError: This object does not support
  enumeration`, means **AutoCAD is mid-command**, not broken — `a.Name`/`a.Version` still answer,
  so it looks like a pywin32 fault. Check `probe_q.py`; if not quiescent only a human can clear it
  (click into AutoCAD, press Esc). Retrying burns every attempt. Run `wait_q.py` first.
- **The `Saved` flag does not reliably catch a COM edit** — a file can report clean while holding
  one, so verify the changed text itself. A pan or zoom also clears the flag, so "dirty" does not
  prove anyone edited geometry.

## 3. The four-guard xlsx write
The user ticks rows **by hand in Excel while a session runs**, so the book moves under you. Every
writing `ck_*.py` must: (1) **refuse if the book is locked** — abort on a `~$<name>.xlsx` owner file **and** on a
failed `open(path, "r+b")`. The `~$` file alone is not enough: a workbook on OneDrive that
Excel has open is locked through co-authoring and leaves **no `~$` file at all** (hit 11/05 —
the lock check passed and `load_workbook` then died with `PermissionError`);
(2) **read the live file at write time**, never an earlier scratchpad copy (copy only to *read*);
(3) **touch only named cells** — no blanket passes, never re-tick a ticked box, and assert the
target row is the row you think it is; (4) **timestamped backup, then a cell-level old/new diff**.
Dry run by default; `--go` writes.

## 4. Recon loop — geometry is a shortlist, renders decide
Narrow the field geometrically, then **confirm every candidate on a render**. Slabs and similar
areas are drawn as **several overlapping OPEN polylines**, which point-in-polygon cannot handle:
the probe over-reports and can miss a real hit by re-entering through a notch. Measured: it gave
**9 candidates for 5 real ones on Lot 1, 8 for 4 on Lot 2**. `land_over.py --slab` shades the
concrete over a `render_m` crop and settles it in one look. Related: a "building outline" layer is
the **roof/eave footprint, not the wall face**, so distance to it never classifies a door.

## 4b. Same-basename sheet files — what is actually unsafe
8 of the 18 sheets share a basename between lots (SN1.1, SN1.2, SD1.1, SD1.2, SD3.1, A0.0, A0.1,
D1.1 — all the generic notes/details sheets; every lot-specific plan already carries a `- Lot N`
suffix). **AutoCAD will happily hold both open at once** — measured 2026-11-17, both lots' SN1.1
open together. What breaks is **lookup by name**: `Documents` is keyed by basename, so a
name-based fetch can hand you the wrong lot silently. Always re-assert a document by its
**`FullName`**, and never rename the files to dodge this — the shared basename is truthful, those
sheets are *supposed* to hold identical content, and 21 scripts plus `print_set.py` hardcode them.

## 4c. Whole-sheet copy: gate it on the "Lot 2 only" count
Copying a whole sheet from one lot to the other is the cheapest sync there is -- and it silently
DESTROYS anything the target had that the source lacks. `notes_diff.py` already reports that
number per sheet as **L2_ONLY**. Measured 11/17: S3.1 would have lost **21** payloads, D1.1 **6**
(details parked off-sheet at x -8.93 and x +67). So: whole-sheet copy only where L2_ONLY is
**zero** AND the sheet is lot-independent by design. Otherwise copy the delta, not the sheet.
(The deeper fix for the 8 lot-independent sheets is ONE file both sets reference, not two kept in
step by hand -- see 4b.)

**The exception is a sheet the target does not have at all.** 4c protects content; a layout that
does not exist holds none, so creating it and copying the source's paper space is purely additive
and the undo is a layout delete. Measured 11/17 on P1.2/P1.3: 563 + 608 entities, 1:1, nothing on
the target changed. Two things still have to be checked first: that the layout is **paper space
only** (recon, not assumption -- D1.2 looked like 18 texts and was 1,022 model entities behind
viewports), and that the **page setup is cloned from a layout in the TARGET drawing**, not the
source. Copy the sheet-number and file-name stamps' TEXT too, and retext them: a block-referenced
title block resolves against the target drawing's own block definition, so the address comes out
right by itself, but a text stamp does not.

## 4d. CopyObjects: never assert a 1:1 handle count
A document-to-document `CopyObjects` of 1,022 model entities produced **1,029** new handles
(11/17, D1.2 details) -- a dimension, hatch or leader brings associated objects with it. An
`assert len(new) == len(sent)` therefore fires AFTER the geometry is already in the target, and
if the sidecar is written at the end, the run dies holding no record of what it created and
`undo` has nothing to delete. Two rules:
- identify what was created by **set-difference of handles before/after**, and accept `>=`;
- **write the sidecar incrementally**, after each batch, not once at the end.
Recovery when it does happen: diff model space against the cached pre-copy index
(`d11_ms_L2.json`), which is why that index is cached rather than recomputed.

## 5. Xref frames
A sheet DWG may insert the same floor-plan xref **more than once — one insert per layout**.
Coordinates read from the xref block are frame-local and identical for every insert, so before
converting to world, identify **which insert that layout's viewport looks at**, or every overlay
lands offset by the gap between them. Check a known shape lines up first (e.g. slab bbox vs
building-outline bbox).

## 5b. Paper-space viewports: COM gives you HALF the view
`AcadPViewport.Target` is **DXF code 17 only**. On D1.2's six detail viewports code 17 was
**identical** -- `(574,-819)` on all six -- so three different details resolved to one model
window and the entity counts were meaningless. The real model centre is **DXF 12 + DXF 17**
(code 12 is the view centre in DCS; alone it is just an offset). COM will not give up code 12:
`.ViewCenter` and `.ViewHeight` both raise on these objects. The only route is the LISP/entget
dump in **`state.py`** (codes 10/12/17/40/41/45/69/90 -> `dxf_<tag>.txt`), which is where
`render_m.py` already gets it. Window height = code 45, width = 45 x (40/41).
**A viewport copied between drawings can also land switched OFF** -- set `ViewportOn` after, or
the sheet shows correct labels over six empty frames.

## 6. Editing text in a paper-space table
The sheets are **full**, and a longer cell makes its row taller, so never size a retext by eye or
by character count. Measured 11/05: L1 A4.1 has **0.12"** under the keynote table before the
ceiling table and 0.18" under that before LEGEND; L2 S1.2 has the keynote stack **butted straight
onto viewport E880 — zero room**. Two traps:
- **Stacked tables.** A column is often four tables butted exactly (gap 0.000). Growing one means
  **moving every table below it down by the same amount**, or its rows run into the next table.
- **Table breaking.** A table can be split into side-by-side segments (L2 S1.2 FOUNDATION NOTES is
  two). Then a **taller row is not a taller table** — the growth is absorbed by the spare segment,
  the bbox never moves, and a row-height test reports a clash that does not exist.

So guard **geometrically**: snapshot every paper-space bbox and the set of overlapping pairs,
write the cell, read the table's **bounding box** (not its row height) to get the real growth, move
the butted tables down by it, then recompute — **any NEW overlap reverts the whole edit**. The same
test placed the 78" note on 5/D1.1: the left note column looks empty but the sloped slab section
and the `1-1/2" MAX.` dim run through it, and the edit auto-reverted. Also **find cells by content,
never by row index** — the same keynote is row 23 on one layout and row 24 on another.
A table bbox **wider than the sum of its column widths** means breaking is on.

## 7. Annotation conventions, and checking them
**The same annotation can exist in two FORMS in one drawing.** A keynote tag is either a
dynamic **block** with an attribute, or **MText + a Circle + a "TYP." MText** (the Lot 3 form).
A scan that iterates `AcDbBlockReference` silently misses every tag of the second kind — on
S3.1 Lot 1 that hid five hand-drawn tags. Scan for **both**, and compare the two lots: a form
that exists on one lot and not the other is a divergence worth raising, not a detail.

**To satisfy an angle convention, move the ARROW, not the leader.** When a leader must sit at a
set angle to the thing it annotates and the corridor is blocked by a label, lengthening it does
not help and bending it breaks the convention. If the callout is a **TYP.** one, any point on
the annotated run is a correct target, so slide the arrow along it — a few inches inside one
framing bay freed three blocked tags at a true 90°. Concede the angle only as a last resort,
and **print which obstacle forced it**; never let a fallback look like a success.

**An orphaned leader is evidence that text was deleted, and the last plot set is the proof.**
A plot is a dated snapshot of the sheet, so when the plot carries an annotation the live DWG
no longer has, something erased it — the drawing lost content, which no amount of re-scanning
the drawing can show you. Measured 11/07: Lot 2 S3.1's 10/30 plot had five `11/SD3.1` notes
and the DWG had four, and the missing one's 45° leader line was still on the sheet pointing
at its beam with no text on it. That turns a judgement call ("should this lot have this
note?") into a restore. Check the leader, the beam and the bearing hatch are all still there
under the same handles as the other lot before concluding it; if the leader is gone too,
nothing was deleted and the lots simply differ.

**Count the annotation on the PLOT before believing a COM scan found all of it.** A plot
PDF's text layer is a complete, form-blind census: `page.get_text("words")` sees MText,
MLeader text and block attributes alike, so grepping the PDF counts citations a model-space
sweep can miss. Use the lot that agrees as the control — if Lot 1's plot count matches its
live DWG and Lot 2's does not, the scan is short, not the sheet. Measured 11/07: a live sweep
reported Lot 2 S3.1 citing `11/SD3.1` four times against Lot 1's six, and the plots said 6
and **5** — the "2-note gap" was one note, and copying both would have stacked an MText on
one already there. The counts survive rotation; the **coordinates do not** — `search_for`
quads for 45° text come back with negative, meaningless y, so locate by cropping, not by quad.

**A plot PDF is also a renderer that works when AutoCAD does not.** Paper inches map to PDF
points at exactly 72/in with the origin at the bottom-left, because the title block is at 0,0
and the plot offset is 0,0, so a saved viewport state converts a model box straight to a
`fitz` clip rect. `sd11_pdfcrop.py` does this and needs no COM at all — when AutoCAD is stuck
mid-command, review crops are still available from the last plot set. Check the crop against
a known landmark before concluding anything from it: a blank crop means either a bad mapping
or nothing there, and those look identical. Re-snapshot the viewport to tell them apart - on
Lot 2 S3.1 the state was fine and the blank crop *was* the finding (that corner of the plan
genuinely differs from the other lot).

**Before copying an annotation from one lot to its mirror, confirm the CONDITION exists, not
just that the annotation is absent.** Derive the mirror from annotations that already pair —
if every pair's insertion point *and* bbox centre sum to the same constant, that constant and
the `rot' = 2π − rot`, `AttachmentPoint 1 ↔ 3` flip are measured rather than assumed. Then
probe the target: one of two "missing" notes had its beam, its 45° note line and its bearing
hatch all present on the other lot under the same handles (a real gap), while the other had
none of the three (a framing divergence for the EOR, where adding the note would have
annotated nothing).

**A text-box check does not cover bubble vs bubble.** Two keynote bubbles can clear each
other's *text* and still sit almost rim to rim — measured 3.8" once, which reads as two
keynotes butted together. Give bubbles their own rule: centre distance ≥ r1 + r2 + 6, the
same `2R+6` roof_kn_tags.py already uses between siblings.

**Mirroring an MText means mirroring its bbox CENTRE, never its InsertionPoint.** For any
attachment other than centred, the insertion point is a *corner*, so reflecting it slides the
glyphs sideways — enough to print a keynote number outside its own circle. Measured 11/07 on
a 47"-wide note: **43.99" off**. A true mirror also flips the attachment (TopLeft 1 ↔ TopRight
3) and the rotation (`rot' = 2π − rot`); get the constant by pairing annotations that already
exist on both lots and requiring at least three to agree, then create, read the real bbox
back, move onto the mirrored centre, and abort if it is off by more than 0.01". Create the text,
read its real bbox, then move it onto the mirrored centre.

**A "mirror" of a sheet is not a mirror of the geometry.** Lots that look identical diverge:
on S3.1 Lot 2 the rafters run the other way in two places and one area has none, so all five
mirrored tags failed a rigid reflection. Mirror the **seed**, then **re-derive** from the
target drawing's own geometry — and cap the drift (60" worked), because past some distance the
result is a new annotation, not a mirror, and that is the user's call.

**Two traps that make an overlap check cry wolf.** (1) A dimension's `GetBoundingBox` spans its
**extension lines**, not its text — measure dimensions with the text-only `dim_box()` the
placement code already uses. (2) **Linework and hatch are not a clash**: a keynote bubble must
sit over rafters. Checking naively gave **79 collisions on 19 tags**; fixing both left 7, and
all 7 were still false — a 260"-wide beam block whose visible text is far from its bbox, and
blocks on a layer that is **frozen in that sheet's viewport so it never plots**. `vis()` tests
the layer's global On/Freeze, not per-viewport freeze, so geometry can be an obstacle in the
script and invisible on the sheet. **The render is what decides** — always look.

## 7b. Dimensions stay clear of the linework (a standing rule)
**No dimension may overlap a line or cross into the drawn objects.** That means the
dimension LINE never runs along or through cabinetry, walls, floor or finish lines, and the
dimension TEXT never sits on a line. Extension lines are exempt: they touch what they
measure. The rule is for every drawing and every dimension, existing ones included. Check it
after any dimensioning work, before saying a sheet is done:
`load_lisp_file lisp/dimclear.lsp`, then `(dimclear:run "<object layers>" "<dim layers>")`.
It returns nil when everything is clear, otherwise each dimension with what it hits.

Fixes that worked (Casa Ridge, 12-18: 50 raw findings became 17 real ones, all fixed or
reported):
- A **finish-floor line running under a kick dim**: trim the floor line 1" short of the dim.
- A **chain drawn inside a wall hatch**: move the whole chain 3" past the face.
- **Text straddling an edge**: slide the text along its own line (set DIMTMOVE flag 128 in
  group 70, move group 11); when no spot on the line clears, move the dim line into the open
  area first.
- A **hidden adjustable-shelf line under a dim**: break the shelf line 1" clear.
- **No room at all** (2" between an opening and a column): move the dim to where the
  matching sheet puts it.
**Never mask dimension text** to clear a finding: a mask hides the dimension's own subject.
**Two false positives to filter out first:** arrows and ticks land on their own extension
lines (dimclear shortens the dim line 1.6 at each end for this). A tall object's bbox also
swallows the dims beside it, so test real segments, not bboxes. Look at a check plot before
moving anything.
**Dimensions belong on the OUTSIDE of the run; that outranks the clearance check.** In plan,
a chain outboard of the cabinets that crosses a wall to reach its end points is correct: leave
it. Never pull a chain inside to the room side to clear a wall (Casa Ridge SD-02, 12-18: John
reverted it). Run the check on plans with the wall layer left out of the object layers.

## 8. Marking up a form PDF (the City's letter)
The checker boxes are **not** form fields or annotations — they are two paren glyphs in the
text, `N.   (        )  text`. Find them from `get_text("words")`: a line whose FIRST token
matches `^\d+\.$` near the left margin, then that line's `(` to the **FIRST `)` at or after
it**. Taking the LAST `)` is wrong — a couple of items put body text on the same text line,
and the first code cite in it (`(CRC R319.1)`) stretched the box from 32 pt to 431. A real
box has a constant width, so **assert it** instead of trusting the parse.

**Headings and items must be walked together in y order.** Collecting a page's headings
first and then its items gives every item on the page the page's *last* section — four
sections start on page 2 of this letter, so PERMIT 1–4 came out tagged FIRE. Merge both into
one list keyed on y, headings before items at equal y. And match a heading by **exact string**
only (§ `pcc_extract.py`): a loose all-caps test eats the bare line `AND/OR` inside an item
and silently drops the items after it.

**Draw marks as vectors, never glyphs.** `✓` U+2713 and `✗` U+2717 are absent from the
base-14 fonts and drop silently or print hollow. A 3-point polyline and two crossed lines
always render and always print. Keep every mark inside the box and put anything else in a
margin that is measurably empty — here body text ends by x=562 on a 612-wide page, so the
right margin takes the owner tag.

**Per-item notes belong in annotations, not printed text** — the page is dense and nothing
may cover the authority's words, and a reader's markups panel then lists every one of them,
which is how a plan-check markup is normally worked. But **annotations do not print by
default**, so append a printable index as well, and say so wherever the file is recorded.
Trim the index text even though the sticky keeps everything: boilerplate that repeats on
every row of a group (here the same EOR sentence on all 35 engineer-gated items) is already
said by the group heading and otherwise eats the one line the real requirement needed.

**Never write the authority's file in place**, and prove you did not: hash the inputs before
and after, and diff the extracted text page by page so the only difference is what you added.

## 9. Scripts
All read-only except `ck_*.py` and `pq_pdf.py`. Run with no args for usage.

- `wait_q.py` — block until AutoCAD is up, quiescent and enumerable. Run first.
- `probe_q.py` — prints `IsQuiescent`; the mid-command check.
- `fp_recon0.py` — open DWGs, which hold unsaved edits, mtimes.
- `state.py` — snapshot a sheet's layouts, plot props, title block, viewports (+ raw DXF).
  Required by `render_m.py`.
- `render_m.py` — plot a **model-coordinate** crop through whichever viewport covers it.
- `land_inv.py` — door blocks, building outline, keynote tags, in xref coords.
- `land_perim.py` — outline vertices + candidate area polylines/hatches inside the xref.
- `land_slab.py` — host-side concrete polylines, hatches, existing dimensions.
- `land_hatch.py` — host-side hatches/polylines on a sheet (catches off-sheet palettes).
- `land_out.py` — walks outward from each door over the slab rings: the shortlist.
- `land_over.py` — overlay door bboxes, and with `--slab` the concrete, on a `render_m` PNG.
  Takes the insert index (see 5).
- `ck_mine.py` — the open checker rows that are ours; pass a copy if Excel holds the file.
- `pq_pdf.py` — rebuild the partner-questions handout from the live workbook.
- `bs4_room.py <lot> <A4.1|S1.1>` — free vertical room below every paper-space table, per layout.
- `bs4_tblgeo.py`, `bs4_dump.py`, `bs4_inv.py`, `bs4_d11.py` — table geometry, full cell dump,
  R311-text inventory, and a windowed model-space dump of one detail. All read-only.
- `bs4_text.py <lot> [dry|--go|undo]` — the guarded table retext described in 6.
- `bs4_d11note.py <lot> [dry|--go|undo]` — add a note to a detail by `Copy()`ing one of its own,
  with the same revert-on-overlap guard.
- `roof_kn6_perp.py <L1|L2> [dry|--go|undo]` — re-aim the S3.1 kn06/07 leaders perpendicular to
  the local rafter run (§7). Re-aims existing tags only; slides the arrow rather than bending
  the leader; sidecar `roof_kn6_perp_<lot>.json` holds the undo.
- `kn6_check.py <lot>` — post-write overlap check done right: dimensions by `dim_box`, linework
  ignored. Read-only.
- `kn6_mtext_scan.py <lot>` — finds the **Lot-3-form** (MText + circle) keynote tags that a
  block scan misses, and measures their leaders. Read-only.
- `kn6_mirror.py [dry|--go|undo]` — mirror L1's Lot-3-form tags onto L2, re-deriving arrow and
  leader from L2's own rafters, with a drift cap and the bubble-gap rule above. `undo` deletes
  exactly what it created (sidecar `kn6_mirror_L2.json`).
- `dim_pts.py <dwg> <tag> [handle ...]` — the definition points of DIMENSION entities via entget
  (DXF 13/14 = the two extension-line origins, 10 = dim line, 50 = angle). Read-only. COM does
  **not** expose `ExtLine1Point` on a RotatedDimension, so this is the only way to read the two
  faces a linear dimension measures — and an existing dimension is the most trustworthy source
  for them, better than hunting the geometry.
- `cs_site4.py` / `cs_gen5.py` / `cs_site2.py` / `cs_t24.py` `<L1|L2> [dry|--go|undo]` — the CS
  package (11/06). Each is dry by default with a sidecar for undo.
- `e11_blk_id.py` / `e11_inv2.py` / `e11_sym.py` / `e11_blknames.py` / `e11_sw2.py` `<lot>` —
  E1.1 recon: block refs incl. anonymous EffectiveName, layer x type census, symbol radii and
  the paper-space legend, xref block names, and a radius probe around a point. All read-only.
- `e11_xinv.py` / `e11_near2.py` `<lot> [..]` — the floor-plan xref seen from a sheet: layer
  census + all text in world coords, and everything within R of a world point. Read-only.
- `e11_rooms.py <lot>` — assigns every receptacle label to a room by LINE OF SIGHT (PLAYBOOK 13)
  and measures distance to the nearest plumbing fixture both straight-line and in-space.
- `e11_gfci.py <lot>` — the earlier nearest-label version; superseded by e11_rooms.py.
- `e11_gfci_fix.py <lot> [dry|--go|undo]` — the AFCI -> GFCI retext. Targets are listed in the
  script with their expected ORIGINAL string and asserted before writing; sidecar per lot.
- `e11_elec8.py <lot>` — fixture/switch census per room. **Counts are NOT trustworthy in an
  open plan** — see PLAYBOOK 13 and the 11/06 PROGRESS entry before using it.
- `wl_inv.py <lot> [S4.1 SD3.1 SN1.1 SN1.2]` — read-only text inventory of a sheet: every
  MText/Text/attribute/table cell/dimension override with layer, space and position, plus an
  entity census. Opens the file if needed, never saves. The fastest way to ask "is this
  already drawn?" across a set of sheets.
- `band_clear.py <dwg> <x0> <y0> <x1> <y1> [dpi]` — is a paper-space band BLANK ON THE PLOT?
  Plots it through the layout's own page setup and measures the ink (see 16). Read-only.
- `lat45_note.py <lot> [dry|--go|undo]` — the LAT-4/LAT-5 allowable-unit-shear note on S4.1,
  per-lot band, sidecar undo.
- `lat45_text.py <lot> [dry|--go|undo]` — the earlier attempt to put the PLF in the SHEAR
  PANELS cells. Kept because its REVERT is the evidence for why the note exists instead.
- `lat6_note.py <lot> [dry|--go|undo]` — appends the LAT-6 plate-washer sentence to that note;
  ink-checks the growth band before writing (§20).
- `ck_wall_1106b.py [--go]` — the **second-lot** tick. Writes column 2 only and refuses any row
  whose column 1 is not already ticked, so a two-pass package cannot be half-ticked by accident.
  The pattern for every future same-name-two-files package.
- `sd31_wallnotes.py <lot> [dry|--go|undo]` — builds a whole new **detail cell** (title bubble,
  bar, number, title, multi-column notes) in model space. The worked example of §19/§20/§21.
- `sheetsafe.py <dwg path> ...` — live sheet-safety check on **open** drawings: plot device,
  media, CTB, plot origin, title-block insertion, real viewports locked (skips the overall
  pseudo-viewport, §22), and diffs against `state_<tag>.json` where one exists.
- `band_clear.py <dwg> x0 y0 x1 y1 [dpi]` — plots a paper-space band and counts ink. The only
  trustworthy "is this space free?" test (§16, §20).
- `ondisk_check.py <dwg> [handle ...]` — what is actually SAVED on disk, independent of the
  open session: copies the file and opens the copy through ObjectDBX. Prints mtime, layouts
  and any handle's table contents. The answer to "is this DIRTY drawing's work at risk?"
  (42). Read-only, and it does not touch the live document or its lock.
- `p11_inv.py` / `p11_tbl.py` / `p11_tags.py` / `p11_kn.py` — P1.1 recon: the keynote table
  by handle on both lots, its cells side by side, diameter strings on the plan, and every
  KEYNOTE tag host-side and through the xref. All read-only. The worked example of 40.
- `p11_kn_sync.py [dry|--go|undo]` — the P1.1 Lot 2 keynote retext (rows 01/02/04 only),
  moving the note under the table by the table's MEASURED growth. Sidecar undo.
- `s41_append.py [dry|--go|undo]` — the S4.1 Lot 2 SILL ANCHORS append, checked AFTER the
  write against the shear-wall note below and reverted if the gap closes. Sidecar undo.
- `ps_region.py <dwg> <layout> x0 y0 x1 y1` — paper-space entities of ONE named layout inside a
  sheet-inch window, with handle, layer and bbox. The right inventory tool on a multi-layout DWG,
  and the only one that takes the layout by name. Read-only.
- `probe_txt.py` — dumps a named text object's style, height, width, colour, attachment and
  LineSpacingFactor. Edit the target list at the top. The way to measure a sheet's own
  conventions before matching them (§21). Read-only.
- `roof16_note.py <lot> <S3.1|S1.2> [dry|--go|undo]` — the free-standing paper-space note:
  budgets the block height from the character count BEFORE placing, refuses if the heading would
  wrap or the block would outgrow its ink-checked band, and reverts on any new overlap. Sidecar
  per lot AND sheet. The pattern for a note that has to land on several differently-composed
  sheets.
- `ck_roof16_1106.py [--go]` — ticks BOTH lot columns plus the row note and the **"Response
  letter text"** column (col 11), which most ticked rows still leave empty.

- `sd05_sw.py <lot> [--allspans]` - shearwall extents on S3.1 from the sheet's own
  `S-LATERAL` holdown + sill-anchorage tags. Two readings; see 26. Read-only.
- `sd45_plan.py <lot>` - the eave-by-eave 04 vs 05 proposal (keep / move / retext / new),
  with ONE global bubble-gap list (26, 27). Read-only; writes `sd45_plan_L<lot>.json`.
- `sd05_callout.py <lot> [dry|--go|undo]` - the writer for that plan: new callouts by
  `Copy()`, retexts and moves in one undo mark, sidecar restores all three.

- `pcc_mark.py [--go] [--no-notes]` — stamp the City's Lot 1 letter with our DONE/OPEN status
  from the live workbook (§8): vector marks in the checker boxes, owner tag in the right
  margin, a sticky note per item, and an appended printable index of the open ones.
  Read-only on every input; writes only `PCC_B26-08912_MARKED_*.pdf`.

## 10. Things COM will quietly lie to you about
All found the hard way on 11/06 (the CS package). Each one produced a guard that *passed* while
the drawing was wrong, which is worse than no guard.

- **A fixed-width MText's bounding box never moves.** `GetBoundingBox` returns the DEFINED box,
  not the content, so it is byte-identical before and after a retext — a clearance guard built
  on it is measuring a number that cannot respond to the edit. `Width` is effectively
  **read-only**: assigning 0 (or anything) is silently ignored and the value reads back
  unchanged, so you cannot even measure the natural text width with a temp copy. What actually
  matters for a rotated note is whether a line **wraps** (an extra line widens it sideways into
  whatever narrow yard it sits in). Measure the wrap limit once on a render — at h10 in a
  248.84" box it was **31 characters, 36 wrapped** — then guard on character count and confirm
  on a render anyway.
- **Never read "the original" off the live object.** If a revert silently fails, the next run
  captures the *new* text as the original and the true value is gone. Keep the original as a
  constant in the script and assert the object still holds it before touching anything.
- **An xref's bbox is not an obstruction.** It spans the whole drawing, so every clearance test
  returns "overlapping" and the guard trips on everything. Skip `IsXRef` block references.
  (Same family as §4: a container is not geometry.)
- **`AddLine` / `AddMText` hand back a dispatch that goes bad in a loop.** After the 4th or 5th
  call, `seg.Layer = "..."` raised *"Property 'AddLine.Layer' can not be set"* and on the next
  run `.Handle` itself raised — each time leaving a stray entity on whatever layer was current.
  Re-bind `ModelSpace`/`Block` each iteration, grab the handle inside a `retry`, re-fetch with
  `HandleToObject`, then set properties and **assert the layer took**.
- **`AddDimRotated` ignores the dim style's unit overrides.** Setting `.StyleName` afterwards
  does not fix it — a new dim printed `4'-3 1/16"` beside the sheet's own `8'-6"`. Copy
  `UnitsFormat`, `PrimaryUnitsPrecision`, `Fit`, `TextInside`, `TextMovement` from an existing
  dimension on that sheet. Here `Site Standard` = architectural (4), precision 2 (nearest 1/4").
- **A linetype can plot solid no matter what you do.** Six throwaway lines (DASHED @24 and @96,
  PHANTOM @24 and @96, ACAD_ISO09W100 @96, DASHDOT @48) all plotted solid, and the layer's own
  ACAD_ISO09W100 plotted solid at LinetypeScale 2304; the dashed property lines visible on the
  sheet are inside the xref, on its colours. The CTB appears to force a solid linetype for the
  host colours. Don't fight it — **draw the dashes as real line segments**. Deterministic, and
  no plot style can override geometry.
- **`layout_viewports` returning 0 does not mean there is no viewport.** It skips the overall
  one and missed the real one too; the CS has two `AcDbViewport`s and the real one is the entry
  with **DXF 69 = 2**. Read the raw DXF before concluding a sheet draws everything in paper
  space.
- **Renaming a layout invalidates every `state_*.json` captured before it**, because
  `render_m.py` takes `LAYOUT` from the state file. Recapture immediately after a rename.

## 11. Two more annotation conventions
- **MText: write a plain `"` for an inch mark.** `\"` prints the backslash.
- **`\pxqc;` centres the text inside a fixed-width MText box.** Without it the text sits at the
  box's left edge, so centring the *box* on something still prints the *text* off to one side.
- **A background mask solves an overlap by hiding the other thing.** It cleanly masked a
  schedule over the site plan — and cut the xref's "(E) 8" WATER MAIN" label to "WATER M".
  Prefer narrowing or moving the block; reach for a mask only when nothing readable is behind.
- **Paper-space columns can collide with model space showing through.** Where a viewport covers
  the whole sheet, xref annotation surfaces in any gap between the column's blocks. Check both
  the left edge (model text bleeding in) and the right (the title block border) before deciding
  a block's width — on the CS the usable band was x 26.40–32.30, narrower than the column.

## 12. A COM edit does not refresh the screen — always Regen
Hit 11/06: the user saw the new Title 24 block apparently **"copied onto itself"** on the Lot 1
cover sheet, and reasonably worried the session had drawn things twice. It had not. Three
independent checks agreed there was exactly one of everything: paper-space entity count
(103 before -> 104 after, i.e. +1), no two objects sharing a bounding box, and no repeated
MText string in paper space on either lot.

- **AutoCAD does not redraw an open drawing after a COM edit.** Move or delete an object through
  COM and the old image can stay on screen until something forces a regen, so the person
  watching sees the object in both places. **End any writing script with `doc.Regen(1)`** when
  the drawing may be open in front of someone — the cost is nothing and the confusion is real.
- **UNDO in the AutoCAD UI unwinds scripted work.** Every `StartUndoMark`/`EndUndoMark` pair is
  one more step on the undo stack, so each Ctrl+Z peels off one scripted operation. On 11/06 a
  `_u MOVE` (then `_mredo … 1 MOVE`) left the Lot 1 schedule stranded at x19.27 instead of
  x26.40 — the object was fine, its position was not.
- **After anyone has pressed undo, do not trust the sidecar.** The sidecar records what the
  script *made*, not where things now *are*. Re-verify each handle's actual position and layer
  against the intended values; that check found the one displaced block and confirmed the other
  33 objects were untouched.
- Corollary for the recon loop (§4): a render through `render.py`/`render_m.py` plots the real
  database and is therefore **more trustworthy than the screen**. When the screen and a fresh
  render disagree, the screen is the one that is wrong.

## 13. Which room is this symbol in? (and when the answer is wrong)
Annotation has to be judged per room — "is this receptacle in a bathroom", "does this room have
a switch" — and the drawing has no room polygons, only room *label* text.

- **Nearest room label is not room membership.** Room names repeat (6 "Bath", 5 "guest suite"),
  so a tally keyed on the *name* merges six rooms into one. Key on the label **instance**
  (name + position), and never trust a bare nearest-label match.
- **What works: nearest label with LINE OF SIGHT.** Take the nearest room label whose
  connecting segment crosses **no wall line**, by segment-intersection against the wall layer.
  It is a dozen lines of code, runs fast over ~700 walls, and settled every receptacle in a
  5,000 sq ft plan where nearest-label got a third of them wrong.
- **Its failure mode is a DOORWAY, and it is not rare.** A door is a *gap* in the wall lines,
  so the sight line strolls through it and claims the next room. Measured: it put two bedroom
  receptacles "in a Bath". **Every hit near a room boundary still has to be settled on a
  render.** To fix it properly, close the door openings before testing — i.e. build real room
  polygons.
- **Line of sight is also the honest test for a distance rule.** A code clause like "within
  6 ft of a sink" reads differently if the sink is through a wall. Compute **both** — straight
  line and nearest-fixture-with-line-of-sight — report the two numbers, pick the same-space
  reading as the default, and put the other list in a question rather than silently choosing.
- **Open plan defeats all of this.** With no wall between a great room, hall and kitchen, every
  label is mutually visible and the counts become meaningless — one run credited **60 fixtures
  to a single bathroom and none to the garage**. The moment the space is open, stop and build
  polygons; do not ship the tally.

## 14. A same-length retext makes every geometric guard a no-op
Changing `AFCI` to `GFCI` is 4 characters for 4. Combined with §10 (a fixed-width MText's
bounding box never moves), the before/after bbox is **byte-identical**, so a clearance guard
built on it reports "no new overlap" having measured nothing at all. The guard is not wrong,
it is **vacuous** — and a vacuous guard that prints OK is worse than no guard.

So for any retext: state the character count explicitly, and treat the **render as the only
evidence**. Equally, when the replacement is *longer*, the bbox still will not move, so the
character count is the only thing that predicts a wrap (§10).

## 15. Symbols are not always blocks
A whole discipline's symbols can be **raw geometry with no block references at all** — circles,
splines and polylines on a few layers, with a separate MText carrying the only information that
says what the device is. A scan that iterates `AcDbBlockReference` then returns the *other*
discipline's leftovers (structural keynotes sitting in the same model space on layers frozen in
that sheet's viewport), which reads as a confident answer about the wrong thing. That is how an
earlier pass recorded "the light and switch symbols are anonymous blocks `*U25..*U38`" when
`*U25` was a foundation keynote.

- **Inventory by layer × ObjectName before believing anything**, and check the counts against
  something you can see: 188 circles of one radius matched 188 recessed cans on the render.
- Build the vocabulary from the sheet's **own legend**, rendered and read, then match each
  legend entry to a radius or a glyph signature. A switch turned out to be a cluster of six
  2.8" splines plus a bar; a receptacle a circle of a different radius plus a stem plus a label.
- A layer called `...-CONNECTIONS` held the **dashed home-run curves**, not the connectors
  between symbol parts — radii up to 270" gave it away. Check the size distribution before
  assuming what a layer holds.

## 16. A paper-space guard is blind to whatever shows through a viewport
The §6 overlap guard compares **paper-space bounding boxes**. Where a viewport covers the area —
and on these sheets one usually does — the model space seen through it is not in that list, so
the guard returns "no overlap" for a spot that already has the floor plan printed on it. Same
family as §10: a guard that *passes* while the drawing is wrong.

Hit 11/06 placing the LAT-4 note on S4.1. The bbox test passed on both lots. The render showed
Lot 2's note sitting on a wall line and a faint section bubble, with the line struck straight
through "PROVIDE 3x FRAMING". Lot 1, same script, same band, was genuinely clear.

- **Make the plot the guard.** `band_clear.py` plots the candidate band through the layout's own
  page setup and counts dark pixels. It sees viewport geometry, xrefs and hatch alike, because
  it is measuring the thing that actually prints.
- **Read the number, then look.** Expect a small non-zero: a band flush against a table picks up
  that table's own border rule. On Lot 2's chosen band 0.15% ink was the left border line, and
  the render confirmed the interior was empty. Under ~0.05% is clear; anything more wants eyes.
- **`free below` from a room report is paper-space-only** and will happily offer you 5.72" that
  the plan is already using. Treat it as a shortlist, exactly like §4.
- **Two lots are not one sheet.** L1 and L2 S4.1 are composed differently — L2 puts SILL ANCHORS
  in its own left column and runs the ADU plan under the schedule stack. The same note went
  under the stack on L1 and under the sill-anchor column on L2. Don't force identical
  coordinates; find each sheet's own clear band.

## 17. A schedule row's symbol is a separate block from the schedule
Each row of the S4.1 SHEAR PANELS / TOP PLATES / HOLDDOWN schedules has its legend glyph — the
triangle, square or hexagon carrying the type code — drawn as its **own paper-space block beside
the table**, not as table content. So when a row grows, the text moves down and the symbol does
not: the schedule silently re-pairs every code with the wrong description.

That makes "just add a column / append to the cell" the wrong instinct on a schedule. The §6
chain-below logic moves butted *tables*; it does not know about the loose symbols, and the
overlap check is what catches it (it fired on 7 pairs). Measured on S4.1: +0.176" for 24 extra
characters in one cell, +1.02" for a sentence.

- **Check first whether the tables already overflow.** On both lots here they do — the TOP PLATES
  header rule prints through "...PER SHEAR SCHEDULE." That is a sheet with zero slack, and no
  edit to it will be clean.
- **Prefer a free-standing note in verified-clear space** to growing a full table. It closes the
  same checker row, moves nothing, and is trivially undoable from a sidecar.

## 18. A consultant PDF may be a pure scan
The EOR's calcs here are **64 pages, 0 text characters, 1 image per page** — `get_text()` returns
nothing and a keyword search reports "not mentioned" for things that are plainly on the page.
Always measure `len(page.get_text())` before concluding a PDF does not say something.

- **Contact-sheet it to navigate**: tile every page as a thumbnail with its page number burned in,
  read that once, then render only the 2–3 pages that matter at 190–230 dpi. 64 pages became two
  images and three targeted reads.
- What it bought here: the EOR's calcs turned out to contain a **ready-made detail set** (pp.45–64
  — holdowns, shear transfer, strapping, sill anchorage) whose tags match the schedule codes
  already on our sheets, and the per-wall-line allowables that no schedule states.

## 19. Two drawings can share a file name — and then only one can be open
A set that keeps per-lot copies of a shared sheet (`2047\SD3.1 ....dwg` and `2071\SD3.1 ....dwg`,
byte-different but identically named) hits a hard AutoCAD limit: **two documents with the same
file name cannot be open at once.** So a "do it on both lots" package silently becomes two passes.

- **Check for the name clash before planning the session**, not after writing lot 1. `Documents`
  is keyed by base name, so `get_doc(path)` will happily hand you the *other* lot's drawing —
  always re-assert `os.path.normcase(db.FullName) == os.path.normcase(expected)` before writing.
- **Parameterise the writer by lot from the start.** Lot 1 then costs the recon and lot 2 costs
  one command, and the checklist tick has to be **per lot**: tick only the column you actually
  drew, and say in the row note which lot is still outstanding. Measured 11/06: lot 1 was a whole
  session, lot 2 was ~25 minutes including both renders and the checklist.
- **The hand-over is a script, not a request to the user.** `sheetsafe.py` on lot 1 → `Save()` →
  `Close()` → **assert it has left `Documents`** → `Documents.Open(lot2)` → re-assert `FullName`.
  Saving lot 1 is unavoidable: you cannot close a dirty drawing without losing the work, and the
  edits were render-verified before the close.
- **`Documents.Open()` raises `Call was rejected by callee` while the file is still loading.** The
  open has already succeeded. Do **not** retry — that opens it twice or hangs a busy app. Run
  `wait_q.py`, then re-read `Documents` and find the doc by `FullName`.
- **Any per-sheet state or snapshot file keyed on the file BASENAME now points at the wrong lot.**
  `sheetsafe.py` checking lot 2 reported "vs `state_sd31L1.json`" — the other lot's drawing. It
  was harmless there only because the two sheets happen to be identical on every field compared.
  Tag these files by **lot**, and make the check print which snapshot it used so the mismatch is
  visible.

## 20. Finding blank space: count ink, never bounding boxes
A bbox occupancy grid over model space reported **zero** free area on a sheet that had a whole
empty detail cell. Two entities did it: the sheet border and an imported `PDF_Geometry` frame,
both **rectangles**, whose bboxes cover everything inside them while the ink is only on the edge.

- A bbox says "something's extent includes this point", never "something is drawn here". For
  emptiness, **plot it and count dark pixels** (`band_clear.py`), or just look at a render.
- **Trim the band to the area the text will really occupy.** A band that reaches 0.05" into a
  neighbouring frame rule reports ~0.3% ink and fails; the same band stopped short reports 0.00%.
- An ink check *after* writing cannot tell your own new text from a collision — it will read ~18%
  either way. Ink-check the band **before** writing, then confirm the result on a render.
- **To FIND the blank space rather than test a guess, work in pixels too.** Render the whole sheet
  at ~70 dpi, downsample to a 0.1" grid, mark any cell that is not white, and run a
  largest-rectangle-in-histogram over the blank cells. That hands you every usable pocket in one
  pass, ranked by area, on a sheet whose viewport covers everything. Then confirm the chosen one
  with `band_clear.py` at 220 dpi and look at it.
- **Do not filter the bbox inventory by size when hunting obstacles.** A "list entities bigger
  than 6 inches" pass hid three schedule tables that are 4.44 x 2.9 (`F2BF`, `E8A7`, `E8A6`), and
  all three read as free space. Size is not what makes something an obstacle — being drawn is.

## 21. Match a sheet's conventions by measuring them — except when they are wrong
Copy an existing element's real numbers rather than eyeballing: entity type, layer, colour, text
style, height, and the offsets between the parts. A detail-title group here was four objects, and
the column pitch (8.0633) and bubble radius (0.3335) came straight off the neighbouring cell, so
the new one lands in the grid exactly.

- **`AcDbText` does not wrap.** Measure the sheet's own characters-per-inch (0.1397" per character
  at h 0.1778 here) and check every heading against the column width, or it will run off the sheet.
- **But do not inherit a defect.** These sheets set notes at `LineSpacingFactor` **0.6413** — a
  0.1003" pitch under a 0.0938" cap — so the lines physically collide. Faithfully copying it
  produced an unreadable block. Use ~0.90 and drop the text height to buy the space back; raise it
  as a question rather than silently re-spacing the old blocks.
- Budget the height **before** placing: lines ≈ chars ÷ (column width ÷ inches-per-char), plus
  about one extra line per numbered item, times the pitch.

## 22. A layout's first viewport is not a real viewport
The first `AcDbViewport` in a layout is that layout's **overall pseudo-viewport**. It is never
plotted and its `Width`/`Height`/`StandardScale`/`CustomScale` just record the editor's current
zoom — so it changes every time anything activates the tab, including a plot-based render.

- A sheet-safety check that counts it will report a spurious "unlocked viewport" and a spurious
  geometry change after every render. Skip index 0 and check the real viewports only.
- Corollary: a "the drawing changed!" diff is only meaningful on plot device, media, CTB, plot
  origin, title-block insertion and the *real* viewports' lock and scale.

## 23. A layout's name is not the sheet's name — and the ink check does not inherit it
A DWG can hold several sheets as several layouts, and the layout names are not the sheet names:
here `S1.1 Prop Foundation` and `S1.2 Prop Foundation` live in the one `S1.1` DWG, and S3.1's
layout is `S3.1 Prop Roof`. So "sheet S1.2" is a layout, not a file — nothing extra to open.

- **`render.py` picks the layout from the `LAYOUT` environment variable**, and falls back to the
  **first** non-model layout. **`band_clear.py` shells out to `render.py` and never passes one.**
  On a multi-layout DWG that means the ink check silently measures a different sheet and reports
  a clear band that is clear somewhere else. Export `LAYOUT` for every check and every render.
- **Prove it with a control, once per session.** Run the same band against the *other* layout and
  check the numbers differ: 0.00% on S1.2 against 1.02% on S1.1 is what makes the 0.00% worth
  anything. A guard that cannot fail has told you nothing (§14).
- Same family: any helper that takes a *file* and not a *layout* answers about whichever layout it
  happened to pick. `ps_region.py` takes the layout by name — prefer it on these DWGs.
- And a corollary to §21: **conventions are per sheet, not per job.** SD3.1's notes are set at a
  collided `LineSpacingFactor` 0.6413 and the fix there was 0.90; S3.1 and S1.2 are at a correct
  1.0. Carrying the *correction* across would have been just as wrong as carrying the defect.
  Measure the host sheet every time.

## 24. A reference drawing from someone else may not be the drawing they plotted

The partner's Lot 3 S3.1 PDF carries ~30 detail-callout bubbles. The Lot 3 **DWG** we hold has
none of them, and its floor-plan xref (`.\xref\..._recover.dwg`) does not exist on this machine.
A scan of that DWG therefore returned a clean, confident "there are no callouts here" — and a
whole package got shelved on it for nine days.

- **When a received DWG and its own PDF disagree, the PDF is usually the newer truth.** Check
  the PDF first; it is one `get_text()` away and it cannot be out of date relative to itself.
- **An unresolved xref makes every scan look conclusive.** `Blocks.Item(name).Count == 1` on an
  xref block is the tell. Check the xref's `.Path` resolves before believing a negative result.
- Match such a reference by **measuring the PDF** (counts, positions, what each callout points
  at) and then building from **your own drawing's** approved element. Here `1BDB0` on S3.1 was
  the same `DETAIL CALLOUT-SECT` block, so nothing had to be copied across files at all.
- Same family as §18 and §7: a scan that answers about the wrong thing is worse than no scan.

## 25. Eave or rake? Ask the rafters. And the wall is a fixed offset inside the roof edge

To place anything on an exterior roof edge, two questions have to be answered from geometry:

- **Is this roof line an edge or a ridge?** Count rafters on each side within ~48": an edge has
  them on one side only. (Don't use bounding boxes — §20.)
- **Is the edge an eave or a rake?** An eave carries rafter **ENDS** (they bear on it); a rake
  only has rafters running **alongside** it. On S3.1 L1 that split four rakes off eleven eaves
  with no ambiguity, where a perpendicular/parallel ratio over a loose window was noisy.
- **The wall is a fixed offset inside the edge**, set by the eave overhang: 12" U.N.O. here puts
  the bearing-wall centreline **15"** in. Verify it on two or three edges against the real
  bearing hatch, then use the number — the hatch's own bbox is useless as a centreline, because
  corner hatches are L-shaped and their boxes are fat.

## 26. Two details whose titles differ by one condition split ALONG the thing, not across it

`04 EAVE TRANSFER AT SHEARWALL` and `05 EAVE TRANSFER AT EXTERIOR FINISH` are the same eave
drawn with and without a shear panel. So the second group is not "the eaves the first group
missed" — both can be right on **one wall run at different stations**, and the reference sheet
showed exactly that (a 05 and a 04 84 pt apart on the same wall). Read both detail titles
before picking targets; the difference between them IS the placement rule, and it tells you
which layer to go and measure.

Two consequences that cost a pass here:

- **Placing the first group blind to that rule mislabels it.** The 04 pass put one callout at
  each eave's MIDDLE and 7 of 11 landed over wall with no shear panel. Finishing the second
  group therefore means **re-sorting the first**, not just adding to it — otherwise the same
  condition prints under two different numbers 48" apart. Retext what is simply the wrong
  number and slide what is merely in the wrong place; both are reversible from a sidecar, and
  a move keeps the leader angle and `Distance1` so nothing else has to be re-derived.
- **The reference drawing may not carry the data the rule needs.** Lot 3's roof plan has zero
  holdown labels, so their 04/05 split cannot be read off it at all; ours carries 45 holdowns
  and 20 sill-anchorage tags on `S-LATERAL`. Deriving the rule from **our** drawing is stronger
  evidence than copying theirs — say so in the question rather than treating it as a guess.

**When two readings of the same tags both look defensible, count them against the reference.**
"a holdown span is a shearwall only if a sill tag is beside it" is the tidier rule — 20 spans,
20 tags, each used exactly once — and it produced the **inverse** of the reference sheet's mix
(7/10 against 13/5). The looser "any holdown-to-holdown span" gave 9/5. The ratio is a cheap,
honest tie-break when the condition itself cannot be seen.

Watch the assignment direction when matching tags to spans: letting every span claim any tag
within 70" gave 26 claims for 20 tags, because two parallel walls sat 17" apart. Assign each
**tag** to its nearest span, never each span to its nearest tag, and assert the totals.

## 27. A clearance list must cover the whole sheet, and bubbles need the linework too

Two ways a placement guard passes while the drawing is wrong, both found placing the 05s:

- **A per-region `used` list is not a clearance check.** Picking one callout per eave with the
  bubble-gap rule applied *within* the eave put a new bubble **31" from the callout on the next
  eave along** (rule: 38"). Keep ONE list for the sheet: let everything that is staying put
  claim its spot first, then the moves, then the new ones. Expect it to cost you a placement —
  two eaves here ended up with no callout because nothing on them was far enough from the
  neighbours, and that is the right answer.
- **A bubble that clears every text box can still land on a hip.** §7 says linework is not a
  clash for a bar callout — true for the bar, which must cross rafters and a wall, but not for
  the **bubble**, whose number has to stay readable. One bubble passed the text check and the
  paper check and printed with the hip line through "SD3.1" and a neighbouring leader's
  arrowhead on its rim. Give the bubble its own test against the **diagonal** roof lines and
  the existing `AcDbLeader` paths: 19" from a 16" rim reads as a hit, 25" reads clear. The
  orthogonal lines need no test — the eave logic already stands the bubble off them.

## 28. A host-only annotation scan is blind to the xref text that actually prints

A clearance guard built from `doc.ModelSpace` sees none of the xref's own text, and some of
it plots. The first 07 callout of the 11/06 package passed every check and printed with its
bubble sitting inside the xref's big blue `ROOF PITCH: 6:12 / EAVES: 12" UNO` note.

- Walk the xref block definition too and transform its text bboxes into host coordinates
  (insertion + scale + rotation), exactly as §5 does for frames.
- **Filter by visibility or the guard over-blocks.** That xref held **150** text objects; only
  **4** are on a layer that is ON in the host (`A-ROOF LABEL`, `A-ROOF-LABEL-PITCH`). The room
  labels and the `TEXT` layer are switched off and must NOT be treated as obstacles — adding
  all 150 took a crowded plan from "tight" to "nothing fits". Read `doc.Layers.Item(<xref
  layer>).LayerOn` and `.Freeze`; the xref's layers appear in the HOST layer table as
  `<xref name>|<layer>`.
- `viewport.GetFrozenLayerList()` throws over COM when the list is empty or unset — do not
  rely on it; the host layer table is the answer.

## 29. A beam or holdown ANNOTATION block's bbox is its leader, not its text

`GetBoundingBox` on an `H-10` / `RB-14` / `LST8` block returns the whole tag **including its
leader line** — 110" wide for a 16"-tall label. Used as a text obstacle it blocks every
station along the wall the beam sits on, which is precisely where a section callout's bar
has to go. (Session 7 checked 8 of these on renders; all 8 were false alarms.)

- Keep those boxes for the **bubble** test (a 32" filled circle really does collide).
- Drop them from the **leader/bar** test when they are wider than ~50" on
  `S-HEADERS & BEAMS` / `S-LATERAL`, and settle it on a crop render instead.
- And report the **first** failure per station only if you also log the rest: a single
  `why` string makes "the whole wall is full" look like one dimension's fault. When a wall
  genuinely has no clear station, say so and leave the callout out — do not shrink the
  clearance until something fits.

## 30. A partner question is not a record — the package is open until the `ck_*` script ran

Three sessions placed callouts on a sheet and wrote only `pq_*.py`. The Partner Questions tab
filled up (Q50, Q51), the checklist rows stayed `[ ] [ ]` with their original "not called out
yet" note, and nothing looked wrong: the questions read like the record of the work. The
drawing was ahead of the checklist by two whole packages.

- `pq_*` records what you **had to ask**. `ck_*` records what you **did**. A package needs both,
  and the `ck_*` one is the deliverable — the checklist is what gets resubmitted against.
- Close-out test: for every row the package touched, re-read the **live** workbook and print the
  tick and the note. Not the dry run, not the script's own diff — the file.
- Make the writer **idempotent** (every cell reports `=` on a second run) so a missed package can
  be swept up later without any risk of double-appending. Then a re-run costs nothing and
  proves the state.
- When a package is one lot of two, write the lot into the cell (`L1: S3.1 (8 x 04) | L2: -`),
  not just into the note. A half-done row that looks like a done row is worse than an open one.
- And derive counts in the write script from the **recon JSON of the drawing**, never from the
  session log: between the placement and the write-up, the user had deleted one callout by hand
  and two others had been retexted to a different detail number.

## 31. A detail number is local to its sheet set — only the engineer's own code travels

Two sets drawn from the same engineer's details will **number those details differently**. A
citation copied from a reference set therefore points at the wrong tile in yours, and the error
is invisible: both sheets have a detail with that number.

- The tell is a **cite whose wording you can match**. If the reference set's keynote says
  `...BRACED w/ 2x6 STRUTS @ 4'-0" O.C. SEE DETAIL 13/SD3.1` and *your* keynote with the same
  wording cites `12/SD3.1`, then their 13 is your 12 — and every other bare number they use is
  suspect too.
- What *does* travel is the **engineer's own code**, usually printed small at the end of each
  detail's title bar (`R1`…`R7`, `A`/`B`, `1`…`4`). Map by that, never by the number.
- So before using a reference sheet's citations, check you actually **hold the sheet they point
  at**. Holding their plan but not their detail sheet means their bare numbers are unresolvable,
  and the only safe transfer is detail *content* → your number.

## 32. A callout is not always a bubble — grep the text before believing a row is open

A detail can be cross-referenced by a **plain MText note** (`DBL. STUDS w/ NOTCH PER 11/SD3.1`)
with no block, no leader and no bubble. A block-reference scan reports the detail as uncited and
a checklist row then sits open for weeks while the drawing has been right all along.

- Scan **text entities and block attributes** for the sheet name (`/SD3.1`), not just blocks.
  A bubble stores its number and sheet as two separate attributes, so a plain-text search for
  `11/SD3.1` finds the notes and **misses the bubbles** — you need both passes to get a count.
- Which form is correct is a drafting convention, so read it off the standard: if the reference
  set cites that detail as a note too, the note *is* the callout and adding a bubble is wrong.
- Before drafting anything to close a "not called out yet" row, re-verify the claim against the
  live drawing. The row records what someone believed on the day it was written.

## 33. Read numbers off the live DWG; a plotted PDF is a snapshot that goes stale

A plot is only true for the day it was made. A sheet's detail numbers, schedules and titles can
all have moved since — on one set the plot printed the same number on two different tiles, and
the live drawing had already renumbered one of them.

- Use the plot for things it is good at: **what prints**, overlap, legibility, and reading a
  title or a small code off a rendered tile.
- Use the **DWG over COM** for anything you are going to key work off: numbers, counts, handles,
  coordinates. Where the two disagree, the DWG wins and the plot is the thing to re-issue.
- Counting in a PDF has its own trap: a single note can come back as **several text blocks**
  (`TRPL CRPL STUDS` / `w/ NOTCH PER` / `11/SD3.1` as three), so a block count over-reports and
  a phrase search under-reports. Count on the drawing.

## 34. Two lots that mirror each other will tell you exactly what one of them is missing

When a pair of sheets were copied from one another, matching entities **keep the same handle**,
and their geometry is related by a single constant: `x1 + x2 = K` at equal `y`.

- Derive `K` from the entities that *do* pair up (take the modal sum, not the first one), then
  anything left unpaired on one lot is a genuine gap — and `K - x` is the exact coordinate it
  should sit at on the other. That turns "Lot 2 looks behind" into a one-command fix with
  coordinates, instead of a fresh pick.
- Identical handles across two files are strong evidence of the copy, so an entity whose handle
  exists on only one lot was **added after the split** — which is usually the real story behind
  a count mismatch.
- Write the gap to a sidecar (`*_gap_L2.json`). The next session should not have to re-derive it.

## 35. Editing a long table in a Claude Doc: address cells by block id, not by position

A status-tracking doc (a response letter, a row-per-item register) drifts behind the workbook that feeds it, and
bringing it level is a cell-by-cell job, not a rewrite. What works:

- **Diff first, write only the disagreements.** Dump the source spreadsheet from a scratchpad COPY (the user may
  have it open in Excel) and compare its own done/not-done columns against the doc's Status column. Rewriting rows
  that already agree burns calls and risks clobbering prose someone else improved.
- **A whole-table read overflows one tool result.** `read(payload={"kind":"view","parentId":"<table id>"})` on a
  100-row table is ~80 KB; the harness saves it to a file instead. Parse that file with python — `json.load` fails
  because the result is a JSON array of text parts followed by more data, so join the parts and use
  `JSONDecoder().raw_decode`. Pull out `data.xml` once, then regex the rows for each cell's **paragraph id + `h`**.
- **Target the paragraph inside the cell**, not the cell and not a `find` on its words: a status column has the word
  PENDING forty times over, so a find is ambiguous, while `{"kind":"blocks","ids":["<session>.<clock>"]}` with
  `ifHash` (that block's newest `h`) and `ifRev` (the rev of the read that showed it) is exact and refuses if
  someone else changed that cell. Ids must be the FULL form — the read prints later ones short (`.4452` means
  `<first full id's prefix>.4452`).
- **8 ops per call is comfortable**, grouped by section so the person watching the doc sees it fill in blocks.
- A `blocks` map for chips (a date, a mention) rides in `with` **beside** `from` and `as`, never inside `from`:
  `"with":{"from":{...},"as":"markdown","blocks":{...}}`. Inside `from` it is refused and NOTHING in the call lands.
- **Bump the as-of date chip in the byline** in the same pass. A letter whose status column is current but whose
  date says three weeks ago reads as stale to the person who has to sign it.
- **A row the tracker ticks is not always a row the letter can claim.** Our tick means the drafting is done; the
  letter is a statement to a plan checker. Where an open question still hangs over the content (a code limit the
  engineer's number exceeds), leave the letter's status PENDING and say so in the doc's own pre-send checklist.

## 36. Never carry a binary through your own output - make the tool result spill to disk

A connector that hands back a file (an export as base64, an attachment, an image) returns it
**inline in the tool result**. Re-typing that base64 into a file to decode it does not work and
fails in the most expensive way possible: the copy came out with exactly the right byte length
and a **corrupt deflate stream** (`BadZipFile: Bad CRC-32 for 'word/document.xml'`), i.e. the
damage was pure character substitution, invisible until the file was opened. A brute force over
every single-character base64 substitution in the damaged member - 1.4 million candidates,
CRC-32 as a perfect oracle, four minutes of CPU - found nothing, which proves there was more
than one slip. Treat a hand-copied binary as guaranteed corrupt, however careful the copy felt.

**What works instead:** the harness writes any tool result over its size limit to a file in
`...\<session>\tool-results\*.txt` and gives you the path. So ask for something big enough to
spill, then let a script read the file:

- A whole-document read (`payload={"kind":"view"}` with no `parentId`) came back as ~147 KB,
  spilled to disk, and a 60-line script turned it into a .docx with **zero transcription** -
  and the same file then fed a spreadsheet backfill. One read, two outputs.
- The spill format is `[{type,text},...]`; join the `text` fields, slice from the first `{`, and
  parse with `json.JSONDecoder().raw_decode` - plain `json.loads` dies on the trailing data.
- Build the office file from the content, not from the vendor's binary: `python-docx` (install it
  if missing) reproduces headings, bold runs, real tables and bullets faithfully, and the result
  is verifiable - re-open it, count paragraphs/tables/rows, print the first and last paragraphs,
  and grep the visible text for leaked markup (`<paragraph`, `<cell`, `&amp;`).
- A deliverable rebuilt this way is a **snapshot, not the master**. Say so where it is logged, so
  the next session re-exports rather than editing the copy.

Corollary for delegation: this conversion is a self-contained scripting job with its inputs on
disk, which is exactly the shape a cheap subagent handles well - hand it the absolute input path,
the absolute output path, the fidelity rules and the verification it must print back.


## 37. State that lives in more than one file WILL drift -- generate, never maintain
The Lot 1 -> Lot 2 note-sync status lived in four files (a standalone workbook, a tab in the
master checklist, two CSVs) plus a markdown summary, each written by its own script. On 11/17
three of them were current and the workbook sat stale all evening; earlier the same day the CSV
said `MISSING SHEETS` for P1.1 while the workbook said `NEEDS YOU`, because the two writers had
each grown their own copy of the same if/elif ladder.

The fix is not discipline, it is shape:
- **one JSON holds the state** (`sync_state.json`), and it is the only file a human edits;
- **one function decides a row** (`ns_state.rows()` = the machine scan, overridden by a `declared`
  block a human wrote), and every writer calls it -- no writer may decide a status;
- **one driver rewrites every output** (`ns_sync.py --go`), so they cannot be refreshed apart;
- each generated file says, in its own header, that it is generated and will be overwritten.

A per-file "mark it done" script (`ns_done.py` here) is the smell, not the cure: it fixes one
output and leaves the others lying. Fold it into the declarations and delete it.

## 38. A sheet is not on the drawing set until the cover sheet says so
Adding a layout is half the job: the cover-sheet index has to list it, and the response letter's
sheet list too. Check the index as a matter of course -- it is the thing nobody looks at. On this
job both cover sheets turned out to carry TWO index MTexts: the one that plots listed 4 sheets of
20-odd, and the complete one was parked at x 38-43, behind the title-block strip, where it does
not read. Neither lot had ever indexed its own set. So: search the layout for *every* entity that
looks like the thing you are about to edit, by content, before editing one of them -- the one at
the plausible coordinates may be the copy nobody sees. A render settles which is which.


## 39. On OneDrive, "wrote ..." does not mean the file landed
A generated workbook in `_claude/` was written twice by `nd_xlsx.py`, both runs printing
`wrote ...`, and both times OneDrive filed the write as a **conflict copy** --
`18-Ajit Lot2 Note Sync Checklist-bletch.xlsx`, then `-bletch-2.xlsx` -- because another app
(LibreOffice, whose `.~lock.<name>#` file was sitting right there) held the original open. The
stale original stayed in place under the real name. Worse, the swap is **asynchronous**: a check
run a minute after the write PASSED, and the same check failed five minutes later once OneDrive
had finished shuffling the files.

So, for any generated file on OneDrive:
- **guard before writing**: `~$<name>` (Excel), `.~lock.<name>#` (LibreOffice) and a failed
  `open(path, "r+b")` -- refuse on any of them (this is PLAYBOOK 3 guard 1, which the *writing*
  `ck_*` scripts had and the *generator* did not);
- **look for `<stem>-*<ext>` after writing** and report what you find -- a conflict copy is the
  receipt of a write that did not land;
- **verify by re-reading from disk**, not by trusting the write, and do it a few minutes later
  as well. `ns_audit.py` does this for the note-sync outputs and `ns_sync.py --go` now ends by
  running it.

**Deleting the conflict copy is not the fix.** Once a file is in this state the two versions keep
trading places: delete the `-bletch` copy and the next sync pass recreates it, and it will swap
which of the two names holds the current bytes (seen twice on 11/17, minutes apart - an audit
passed, then failed, then passed, then failed, with nobody touching the file). What clears it is
**deleting BOTH names and regenerating from scratch**, so there is no older cloud version left to
win. That is only safe for a file that is generated; for a file holding the only copy of
something, copy the good bytes somewhere outside OneDrive first and close whatever has it open.
A generated file does not have to live in a synced folder at all - the real fix is to put it
where nothing else can write it.


## 40. "N notes still to place" is a text count, not a placement count -- histogram the handle first
The note-sync scan counts TEXT PAYLOADS. One table, one schedule, one wrapped MText is many
payloads, so the checklist can say "15 need a spot on the Lot 2 sheet" when the actual job is a
single edit, or nothing at all. Both sheets opened on 11/17 went this way:

- **P1.1** -- "7 notes need a spot". All 7 shared Lot 1 handle `31BBD`, and so did the 5
  "Lot 2 only" rows: `31BBD` is the paper-space KEYNOTES **table**, present on both lots. The
  real diff was 4 retexts, 1 missing row and 1 engineering difference.
- **S4.1** -- "15 need a spot". 14 shared Lot 1 handle `AFD8`: the cells of the FOOTINGS
  schedule, which on Lot 1 is parked **off-sheet** at x 38.06-42.50 on a 36" sheet, so it does
  not plot there either. Lot 2 already carried FOOTINGS on S1.1 where it belongs, plus an
  off-sheet copy on its own OVERFLOW DRAFTS layout. Nothing was missing; the sheet was done.

So before planning any placement work:
1. **Group the rows by Lot 1 handle.** A handle repeated across rows is one entity -- a table, a
   schedule, a multi-line MText -- and the work is an edit, not N placements.
2. **Get the entity's `ObjectName` and bbox.** `AcDbTable` means PLAYBOOK 6, not free placement.
   Run the bbox through `ndlib.outside_sheet` -- a source entity parked off-sheet does not plot
   on the source lot, so copying it propagates something nobody sees (PLAYBOOK 38).
3. **Look for it elsewhere in the set before calling it missing.** The FOOTINGS schedule was on
   S1.1 all along. List every paper-space table on the candidate sheets, both lots, by title.
4. **A number that differs between lots is usually correct.** Plan number (1 vs 2), scale
   (1/4" vs 3/16"), pipe size (1 1/4" vs 1 1/2") -- these are lot-specific data, not drift.
   `2BED5`/`2BED8` on this job are the plan-number and scale MTexts on every sheet; they will
   show up as "NEW"/"MANUAL" forever and must never be synced.

And the converse, which is the expensive half: **a legend row is only as good as its tags.**
Lot 2's P1.1 plan carries 14 `KEYNOTE` tags against Lot 1's 138 -- no 09, no 10, no 13 at all.
Adding the missing kn13 row, or Lot 1's "PIPE DIA. DENOTED" wording for kn12, would have put
orphan keynotes in the legend. Count the tags on the plan for a number before you add or retext
its legend row; the scan never looks at them.


## 41. A guard that writes to a fixed filename can pass on the PREVIOUS run's file
`band_clear.py` rendered to `bandchk.png`, then did `if not os.path.exists(png): fail`. When
`render.py` started failing, the stale PNG from an earlier run was still sitting there, the
existence check passed, and the guard happily measured **the wrong picture**. Three different
bands returned byte-identical ink -- 1176 dark pixels every time -- which is the only reason it
was caught. This is the PLAYBOOK 10 failure mode with a new cause: a guard that *passes* while
the drawing is wrong.

Two separate bugs were behind it, both worth knowing:
- it shelled out to the hardcoded 3.11 path that the 2026-11-12 reinstall deleted (PLAYBOOK 1);
  `render.py` had already been fixed for this, `band_clear.py` had not. **When one script is
  patched for an environment change, grep the whole folder for the same literal.**
- a fixed output name also deadlocks: `bandchk.pdf` stayed locked by a viewer and the next run
  died on `os.remove`.

Fix for any render-and-measure guard: **unique tag per run** (`bandchk_<epoch_ms>`), sweep old
ones by mtime, and never let a pre-existing file satisfy the "did it render?" check.

Also: a band clipped at x 32.50 always reports ~0.59% ink on these sheets -- that is the
**title-block border line**, not content. Pull the window in to 32.44 before believing a
"NOT CLEAR". An ink percentage that does not change when the band's height changes is the tell.


## 42. "DIRTY" means the SESSION differs from the file -- it does not tell you which edits are unsaved
`fp_recon0.py` flags a document DIRTY straight off AutoCAD's `Saved` property, and a drawing goes
dirty for trivial reasons -- activating a layout, a Regen, a read-only script that opened it. So
DIRTY does not mean "the work you did is at risk", and a clean flag does not mean the file on
disk is what you last looked at.

To settle it, read **the file**, not the session: copy the .dwg aside and open the copy through
`ObjectDBX.AxDbDocument`, which does not touch the live session or the lock. `ondisk_check.py
<dwg> [handle ...]` does this -- it prints the on-disk mtime, the layout list and any handle's
table contents.

Worked example, 11/17: P1.1 was reported DIRTY on both lots and it looked like the day's isometric
work was unsaved. On disk, Lot 2 already had `P1.2 Prop Plumb` and `P1.3 Prop Plumb` (saved
21:03) -- the declared work was safe. What was actually unsaved was that evening's keynote
retext: the file still held 13 rows at 6.3371 high. Lot 1 was dirty with no content change at
all. Always name WHICH edits are unsaved before telling anyone their work is at risk.

## 43. Three env fixes that had silently broken the whole S3.1 toolchain
Found 11/18, all three in one session, none of them announced themselves as an error.

- **`render.py` was plotting LETTER.** The -PLOT paper-size prompt was answered with `""`
  (= take the default), and after the 2026-11-12 reinstall the DWG To PDF default is Letter,
  not the layout's ARCH D. The plot still succeeded, the PNG still appeared, and it showed a
  corner of the sheet with the plan missing. Now the layout's own `CanonicalMediaName` is
  named explicitly (`MEDIA` overrides). **Check a render's PAGE SIZE, not just that a file
  appeared** - `pymupdf.open(pdf)[0].rect` in inches, 36 x 24 or it is wrong.
- **`e11lib.JOB` pointed at `D:\OneDrive\...`, a junction onto the same tree.**
  `os.path.exists()` follows it happily, so nothing looked broken - but an OPEN document's
  `FullName` is the C: path, so every `normcase(JOB-path) == FullName` match failed and the
  lot-parameterised scripts asserted "S3.1 Lot 2 is not open" with the drawing open on screen.
  ObjectDBX also refuses to `Open` through it. `ndlib` had already worked around this for
  itself; `e11lib.JOB` now derives from `__file__` the same way, which fixes every caller.
- **`sd04_plan.py` kept the LAST xref insert it saw.** Fine on Lot 1, which has one. Lot 2 has
  **four**: its own plan twice (main house + ADU) and two UNRESOLVED "Lot 1" xrefs with 0
  entities, one of them pasted in off-plan. It ended on an empty one and reported **0 roof
  lines** - not an error, just a recon with nothing in it. Now it keeps every insert and uses
  the ones whose block actually holds A-ROOF geometry.

The shape of all three: **a silent zero or a silent default, never an exception.** When a
recon returns 0 of something the other lot has plenty of, that is the bug, not the drawing.

## 44. Two target lists that never get compared will collide
`s31_l2_place.py` solved the 04/05 eave callouts with a bubble-to-bubble clearance test, then
**appended** the 07/08 targets from `r7_pick.py` afterwards. Each list was internally clean, so
both guards passed - and a 04 landed 22" from an 08 on the same wall, the two 32"-diameter
bubbles printing on top of each other. Nothing caught it but the contact sheet.

Fix, and the general rule: **seed the shared constraint with the list that cannot move, then
solve the one that can.** The 07/08s are pinned to a specific joint; a 04/05 can slide along
its eave. Solve the pinned set first, put its results into `taken`, then run the sliding set.

And the reason it was caught at all: **one crop per callout, tiled.** A whole-sheet render at
60 dpi would not have shown two overlapping bubbles 0.5" apart on a 36" sheet. Crop every
placement, every time - and cut the crops out of ONE plotted PDF rather than replotting per
callout, which is both faster and immune to the stale-file trap in PLAYBOOK 41.

## 45. "Mirrored lot" is a per-layer claim, never a whole-drawing one
Lot 2's S3.1 roof is a clean mirror of Lot 1's at **x2 = 1268.92 - x1** (measured: 21 of the
vertical roof edges pair on that sum; the round 1269 is 0.08 out, enough to make an exact
dictionary lookup of an eave miss every time). Its **holdowns are not mirrored at all** - 72
S-LATERAL blocks at Lot 1's exact coordinates, 0 at mirrored ones.

So a derived annotation inherits the mirror state of **whatever layer it keys off**:
- 04/05 key off roof edges + bearing hatch -> mirrored -> they place.
- 07 keys off the diamond-3 STRUTS & TIES tags -> mirrored -> they place.
- 04's shear requirement and all of 08 key off the holdown spans -> NOT mirrored -> 6 of 8
  04s have no shearwall under their eave on Lot 2 and cannot be placed at all.

Before mirroring any annotation, run the per-layer test: for each layer group, count how many
entities match under identity and how many under the mirror. A group that scores **N identical
and 0 mirrored** was copied, not mirrored, and anything derived from it is suspect. Use block
`InsertionPoint` as the key - a line's `StartPoint` swaps ends under a mirror and understates
the match.

## 46. Where this library is going
As of 2026-11-18 the kernel these lessons describe is being promoted into a real MCP server
rather than a folder of 469 sibling scripts. **`_claude/MCP_DESIGN.md`** holds the proposed
tool surface and, more importantly, the list of invariants the server should ENFORCE rather
than leave to memory - each one traced back to the playbook section where it was learned the
expensive way (41 stale render, 42 the Saved flag, 43 silent zeros and defaults, 44 two guards
that never compared notes, 45 mirrored-is-per-layer).

The relevant fact for anyone writing new scripts in the meantime: **47 of the 107 writers in
this folder have an undo.** That ratio is the single best argument for the server. Until it
exists, write the sidecar by hand - `s31_l2_place.py` is the current reference implementation
(dry / --go / undo, before+after per handle).

## 47. Headless or live: pick the backend before the first write
Two backends sit behind `cad_plan`, `cad_modify`, `cad_undo` and `cad_render`:
- `backend="live"`: COM, in the AutoCAD the user has open. This is the default.
- `backend="headless"`: `accoreconsole.exe`, a separate process working on **scratch copies**.

**Rule: use live for quick queries and small edits to the drawing that is open. Use headless for
multi-file work, xref edits, batches and exports, and for anything that should run while the user
keeps working.**

| | live | headless |
|---|---|---|
| touches the user's open AutoCAD | yes; it contends with them | no |
| one step | immediate | open, run, save, quit: about 2-4 s a run |
| API | COM / ActiveX | AutoLISP `entget`/`entmod`/`entmake`/`command` only (§48) |
| xrefs, several sheets, batch export | awkward | natural |
| what it saves | nothing, ever | only its own scratch copies |

`cad_query` and `cad_check` are live only. They read the session, not a scratch copy. So a
headless edit is checked by rendering it (§49), not by `cad_check`.

**Where a headless edit lands.** `cad_plan(backend="headless", dwg=<job drawing>)` stages a
**workspace**, a scratch tree inside the job's `_claude` (or `CADKIT_STATE`) folder:
- one canonical copy of each file, at its job-relative path;
- **alias** copies wherever a host's saved xref path points instead. A `.\20-X- Plan.dwg` path whose
  file really lives in `xref\` is the usual case. Aliases are refreshed from the canonical copy and
  are never promoted.

Pass `workspace=` on every later call. Without it, each `cad_plan(dwg=)` makes a **new** workspace
and flags any older one that already holds that drawing; that flag usually means the call forgot
`workspace=`. If the xref lookup finds more than one candidate, it refuses; answer with
`xref_hints={"name.dwg": "<path>"}`.

**Promotion is the user's act.** `cad_modify` returns `promote`, a list of edited copies and the job
files they came from. Nothing copies them back. Show the user the list and the overlay (§49), and
let them copy the files. `conflict: true` means the job file changed after staging, and copying
would overwrite that change. A job root may also be read-only by the user's rule; on Awad, only
`JohnExport\` may be written. Set `CADKIT_STATE` into the writable folder before staging there.

**LISP libraries:** `cad_plan(..., lisp=["SC1"])` inlines a file **by name** from `lisp_dir`. That
folder is the trust boundary: paths are refused. Each file's sha256 goes into the plan, and
`cad_modify` refuses if the file changed since. A library command that prompts or uses ActiveX will
not run headless; give it a plain function such as `(sc1:axis-scale ss base dir factor copy)`.

## 48. Headless pitfalls (every one hit for real)
**The script**
- **A wrong answer to a prompt hangs the console forever.** The timeout is mandatory, and on a
  timeout the runner kills that PID only, never by image name. After any timeout, check the DWG's
  hash.
- **A LISP line over ~134 characters is truncated without a word**, and the console then waits
  forever for the closing parens. `build_script` refuses such lines rather than sending them. Split
  data over lines; for a long path, `headless.set_string` builds it into a variable over several
  lines. A OneDrive job path alone can pass 134.
- **A character outside the ANSI code page is refused** (an arrow, for one), not turned into
  mojibake in the drawing. Use `(chr n)`, an MText `\U+` escape, or an ASCII spelling.
- **The body may not save or QUIT.** The runner appends `(setvar "FILEDIA" 1)`, the save (only
  inside the workspace, and never past a `.dwl` lock) and `QUIT`/`Y`. The console **starts with
  FILEDIA=0**, and a script that left it there broke the user's GUI dialogs.
- **SECURELOAD blocks `(load "x.lsp")`** from untrusted folders. Inline the code (`lisp=`). Do not
  change SECURELOAD.
- **`CMDACTIVE` has bit 4 set whenever a script runs**, which in the console is always. So
  `(while (> (getvar "CMDACTIVE") 0) (command ""))` never ends. Test `(logand 3 (getvar
  "CMDACTIVE"))` and cap the loop. This hung every first SC1 run until the timeout.
- **The log helper is `cklog`.** A function named `log` shadows AutoLISP's logarithm.

**The API**
- **No ActiveX.** `vlax-get-acad-object` returns, but `vlax-ename->vla-object` returns nil.
  `layoutlist` is undefined; read layouts from the ACAD_LAYOUT dictionary.
- **`entnext` walks model space and the CURRENT paper space only.** `tblnext "BLOCK"` never
  returns `*Model_Space` or `*Paper_Space<n>`. For every layout's paper space use `(ssget "_X"
  '((67 . 1)))`. Before this was fixed, a bare CTAB switch planned as 108 ops.
- **A DIMSTYLE record's handle is group code 105, not 5.**
- **`write-line` slows as its file grows**: 10k calls took 0.3 s on a new file and 9 s at 1 MB.
  Write one line per object, and start a new file every few hundred objects.

**Exports**
- **`-EXPORT` writes `plot.log` into the console's working directory.** The runner sets `cwd=` to
  its work folder; without that the log lands in the job.
- **PDF export:** first `(setvar "CTAB" "<layout>")`, then `-EXPORT` `_P` `_C` `_N` `<path>`. It plots
  through "AutoCAD PDF (General Documentation).pc3" on the layout's own media. That's why `media=`
  is refused headless, and why the page size is asserted afterwards.
  - "All layouts" skips the "Detailed?" prompt, so a scripted `N` became a file named `N.pdf`.
  - **`layout="Model"` hung the console**; it's refused before any run.
- **DXFOUT:** `(command "_.DXFOUT" path "_V" "2018" "16")`. A wrong sequence hung the console.
- **Don't diff two DXFOUTs.** Two exports of an untouched drawing differ in ~30 objects, because
  every table rebuilds its cache under new handles. The edit diff is an `entget` dump taken in the
  same run, before and after the body. An empty body diffs to 0 ops. MTEXT 42/43 and a
  layout's own VIEWPORT (id 1) move with no edit, so the dump skips them.
- **QSAVE leaves a `.bak` beside the copy.** That's noise, not an edit.

**Geometry**
- **Associative hatches:** moving boundary lines one at a time made a hatch follow once, then revert
  and lose associativity. Edit the hatch's own boundary vertices, and expect it to become
  non-associative.
- **Hatch islands added with `entmod` did not render** until `(command "_.-HATCHEDIT" ent "_S"
  "_N")`. `-HATCHEDIT ent "_P" pattern scale angle` re-evaluates a hatch after a vertex edit. For
  holes in a solid hatch, do the polygon difference in Python (shapely) and rewrite the paths.
- **Rotated xrefs:** the Awad plan is inserted rotated 45°. Work in a frame rotated back, where the
  walls are axis-aligned, and transform the result back to the insert.
- **The same geometry can exist two or three times** in an xref and its siblings. Prove which copy
  the sheet shows by its insertion point and rotation before editing it (§5, §16).
- **A test object on layer 0 may be invisible**: in 18-Ajit, layer 0 is OFF. Draw test geometry on
  `(getvar "CLAYER")`, or check the layer first.

## 49. The headless review loop: edit, render, compare, then hand over
1. `cad_plan(backend="headless", dwg=<job drawing>, code=..., intent=...)`. Read the ops; the
   digest is repeatable, so re-planning the same code gives the same ops.
2. `cad_modify(plan_id, code)`. It snapshots the copy, runs with the save, and diffs again. If the
   diff no longer matches the plan, it restores the snapshot and refuses. `cad_undo(op_id)` restores
   the snapshot byte for byte, and can itself be undone.
3. `cad_render(backend="headless", workspace=, dwg=<sheet>, layout=)` exports the sheet and proves
   the page size. Pass `paper_window=` or `model_window=` to zoom. **Look at it** (§4).
4. `cad_compare(workspace=, sheets=[...])` renders each sheet twice. The before comes from a fresh
   staging of the job's files; the after loads the edited copies. It returns numbered regions as
   `paper_window`s (inches from the bottom-left), so a region can go straight back to
   `cad_render` for a close look. Red is removed, blue is added.
   - **Every region should be an edit you meant.** Anything else is a side effect: find it before
     handing over.
   - **Pass every other sheet that xrefs an edited file** in `sheets=`. Each must come back at 0
     (`side_effects_clear: true`). The tool does not find these sheets for you, so list them;
     on Awad, CS and A2.1 also loaded the plan. A side-effect sheet that `loads_edited` nothing can
     only come back 0, and it's flagged as such.
   - **A 0 is a claim; read its proof.** `ink_pct` of both pages, `changed_px`, and
     `zero_is_meaningful`, which is false for a blank page or identical files. A workspace with
     nothing edited is flagged as a control run. On a real control, two exports of one sheet were
     pixel-identical, so a 0 there is real.
5. **Hand over:** the `promote` list, the overlay PDF and the HTML viewer (overlay, swipe, blink,
   side by side). The user reviews them and copies the files. The server never does.

**The before has to be rendered on this PC from the last-issued DWG.** A PDF plotted elsewhere,
with other fonts or another ctb, lights up every label, and every region is then noise. For the
same reason, freeze old `REV CLOUD*` layers in the after copy before a revision compare.
Otherwise one old whole-sheet cloud makes one region the size of the sheet.

Timing, for planning: ~58 s for 2 sheets x 2 layouts, about 25 s of it in the console.

## 50. Office standards: check them, report them, never fix them unasked
The office's drawing standards (for PJC: `00 - PJC Office Standards.md`, with a machine-readable
copy `pjc_standards.toml` beside it) are what a sheet must meet before it is issued. Point the
server at the TOML with `standards` in cadkit.toml or `CADKIT_STANDARDS`. Unset, nothing below
runs, and `cad_check` says so.

**What `cad_check` checks**, headless, on a copy of each drawing as saved (about 3-6 s each):
- **Fonts.** Every text style that printed text uses must be Arial (`Arial Baltic`), and so must
  any inline MTEXT font override. Inherited sets fail this: Felix Titling, `romans`, arch*.shx.
- **Printed height.** Nothing may print under 3/32". Model text is measured through each
  viewport's scale (`height / scale`), xrefs and blocks included, with their insert scale and
  rotation, and dimension text is the MTEXT in the dimension's own block. Hidden text is skipped:
  layers off, frozen, frozen in that viewport, or set not to plot.
- **Plot setup.** Every plotted layout on `PJCPlot.ctb` and ARCH paper.

`pass` stays the sheet invariants; the standards come back as `standards_ok` and
`sheets[i].standards`. `cad_check(backend="headless", dwg=...)` checks the standards only, on a
job drawing nobody has open; with `workspace=` it checks an edited copy before promotion.

**A headless render refuses when the console reports a missing font**
("Substituting [simplex.shx] for [archs.shx]", "[arch-ss.shx] could not be located"). AutoCAD drew
other letters, so the PDF is not what the drawing says. On Awad, lowercase room names that
Felix Titling drew as capitals came out lowercase. `fonts="review"` returns the PDF marked
`deliverable: false`, for looking only. `cad_compare` always renders that way, because both
sides substitute the same fonts, so its diff stays true. The reply lists `pdf_fonts`, and a
non-Arial font in it is flagged.

**Rules:**
- **Report, don't fix.** Never restyle, resize or re-case text in a set already under way
  unless John or Peter asks (Office Standards 1, "Existing jobs"). A font change moves text on
  every sheet. If asked, convert the whole set, then compare every sheet (Office Standards 5).
- **Findings are grouped**, by style for fonts and by layout, viewport and height for small
  text, with samples and handles. Read the samples before reporting: a group of title-block
  labels at 0.065" is one decision for John, not 40 problems.
- **Confirm a surprising height on a render.** Crop `cad_render` to the text at 300-400 dpi and
  measure the letters. Ajit A4.1's "FREEZER" was computed at 0.0496" and measured 20 px at
  400 dpi, about 0.05".
- **Known limits** come back in `notes`: MTEXT inline `\H` height changes are not applied, a
  clipped viewport counts as its rectangle, text in tables is not reached, and a twisted
  viewport is skipped.
