"""A worked writer: move detail callouts onto measured positions, with a dry run and an undo.

This is the shape `s31_l2_place.py` has in the source library -- the playbook's named reference
implementation for the sidecar/undo contract -- rewritten against `cadkit` to show what the
server does for you and what it still expects you to do yourself.

**It is an example, not a tool.** The judgement in it is per-sheet: where a callout may sit,
how far from linework, which side of a wall. The charter is explicit that this does not belong
in the server ("bake in the *guards*, not the judgement"), and the measurements below are true
of one drawing set. Copy it and re-measure.

What `cadkit` supplies:

* one retry tier for a busy call and another for a poisoned enumerator;
* a walk that counts the entities it had to skip, so a short list cannot read as a clean one;
* a `Result` that flags a zero on a category you declared;
* the sidecar, written before success is reported;
* the dry run, and the refusal to apply a plan that no longer matches the drawing.

What you still have to do:

* **measure, do not assume** -- see `candidate_positions`;
* **confirm on a render** -- geometry narrows a shortlist, a picture decides (PLAYBOOK 4);
* call `ops.refuse` for every target you reject, so it appears in the plan as a decision
  rather than as an absence.

Run it through the server, not as a script:

    cad_context()
    cad_get_skill(sections=["4", "20", "27"])
    cad_plan(code=open("examples/place_callouts.py").read(), intent="place 04/05 callouts")
    cad_render(paper_window=[20, 2, 30, 10], measure_ink=True)   # look before you write
    cad_modify(plan_id=..., code=<the same text>)
    cad_undo(op_id=..., dry=False)                               # if the picture is wrong
"""

# --------------------------------------------------------------------------- measurements
#: Clear space a bubble needs, in model units, measured off this sheet -- not a convention.
BUBBLE_CLEAR = 18.0
#: How far a leader may reach before it stops being readable.
MAX_LEADER = 120.0
#: The layer callout blocks live on here.
CALLOUT_LAYER = "A-ANNO-NOTE"
#: Detail numbers this pass is responsible for.
WANTED = ("04", "05")


def detail_number(entity):
    """The detail number off a callout block's attributes, or None.

    Attributes, not the block name: the same block carries every detail number. And via
    `retry`, because `GetAttributes` rejects while AutoCAD is mid-command.
    """
    try:
        for a in retry(lambda: entity.GetAttributes()):          # noqa: F821
            if a.TagString.upper() in ("DETNUM", "DETAIL", "NUM"):
                return a.TextString.strip()
    except Exception:
        return None
    return None


def callouts(space):
    """Every callout block on this space, with its detail number.

    `walk_block` keeps the try/except that a mid-command AutoCAD forces, but COUNTS what it
    dropped -- so if `skipped` is non-zero the caller knows its list is a floor, not a total.
    That distinction is the whole of PLAYBOOK 43.
    """
    walk = walk_block(space)                                      # noqa: F821
    found = []
    for e in walk:
        try:
            if e.ObjectName != "AcDbBlockReference" or e.Layer != CALLOUT_LAYER:
                continue
        except Exception:
            continue
        num = detail_number(e)
        if num in WANTED:
            found.append((num, e))
    return found, walk


def candidate_positions(num, entity):
    """Where this callout could go. **Stub -- this is the part you must measure.**

    In the real script this reads the sheet's own geometry: the roof edge, the bearing wall
    offset inside it, the existing bubble positions, and the clear bands found by plotting a
    window and counting ink. Returning the current position means "propose nothing", which is
    the right default for an example.

    Do NOT guess coordinates here. Two separate target lists, each passing its own clearance
    guard, once printed one bubble on top of another, and nothing caught it but a picture.
    """
    ip = retry(lambda: entity.InsertionPoint)                     # noqa: F821
    return [(ip[0], ip[1])]


# --------------------------------------------------------------------------- the pass
out.expect("placed", "refused")                                   # noqa: F821

space = layout.Block if layout is not None else ms                # noqa: F821
found, walk = callouts(space)

if walk.skipped:
    out.flag(f"{walk.skipped} of {walk.total} entities could not be read while walking; "      # noqa: F821
             "this target list is a floor, not a total")

seen = {}
for num, entity in found:
    handle = retry(lambda: entity.Handle)                         # noqa: F821
    options = candidate_positions(num, entity)

    if not options:
        ops.refuse(f"no clear position for callout {num}", handle=handle)   # noqa: F821
        out.add("refused", handle=handle, detail=num, why="no clear position")  # noqa: F821
        continue

    x, y = options[0]

    # Two target lists that never get compared WILL collide (PLAYBOOK 44). Compare them.
    collision = next(
        ((h, d) for (px, py), (h, d) in seen.items()
         if abs(px - x) < BUBBLE_CLEAR and abs(py - y) < BUBBLE_CLEAR), None)
    if collision:
        ops.refuse(                                               # noqa: F821
            f"callout {num} at ({x:.1f}, {y:.1f}) is within {BUBBLE_CLEAR} of "
            f"{collision[1]} (handle {collision[0]})", handle=handle)
        out.add("refused", handle=handle, detail=num, why=f"collides with {collision[1]}")  # noqa: F821
        continue

    current = retry(lambda: entity.InsertionPoint)                # noqa: F821
    if abs(current[0] - x) < 1e-6 and abs(current[1] - y) < 1e-6:
        #: Nothing to do is not a failure, but it IS worth saying -- a pass that silently
        #: proposes nothing looks identical to one that found nothing.
        out.note(f"callout {num} (handle {handle}) is already in position")  # noqa: F821
        seen[(x, y)] = (handle, num)
        continue

    ops.modify(entity, {"InsertionPoint": (x, y, 0.0)}, note=num)  # noqa: F821
    out.add("placed", handle=handle, detail=num,                   # noqa: F821
            was=[round(current[0], 3), round(current[1], 3)],
            now=[round(x, 3), round(y, 3)])
    seen[(x, y)] = (handle, num)

if not found:
    out.flag(f"ZERO: no callouts numbered {WANTED} on layer {CALLOUT_LAYER!r}. "  # noqa: F821
             "Check the layer name and the attribute tag before concluding there are none.")
