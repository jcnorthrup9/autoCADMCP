"""The `ops` object a writer's code talks to, in dry mode and in apply mode.

A writer does not touch COM properties directly. It says what it wants:

    ops.modify(entity, {"InsertionPoint": (x, y), "dyn.Angle2": a})
    ops.create({"kind": "Line", "layer": "D-DETAIL-LINE", "p1": ..., "p2": ...})
    ops.refuse("no clear band for callout 04")

In **dry** mode the recorder reads the current values, computes the proposed `after`, and
applies nothing -- that is `cad_plan`. In **apply** mode it writes, and records the same
before/after per handle -- that is `cad_modify`'s sidecar. One code path produces both, which
is what lets the plan and the write be compared at all.

## The honest limit of invariant 1

The charter says invariant 1 makes undo "structural". It does not, quite, and the difference
matters enough to write down:

A snippet is handed a real COM entity. `e.InsertionPoint = pt(x, y)` works whatever names the
sandbox provides, so a determined or careless writer can mutate the drawing without telling
the recorder. What the server can do is **notice**: after applying, it re-reads every handle
the plan mentioned plus the drawing's own modification evidence, and a change it did not record
is reported as `SidecarIncomplete`. The sidecar is still written, so the change is still
undoable.

So the guarantee is not "no write without a sidecar". It is **"no write without a sidecar, or a
loud failure"** -- which is worth having, and is not the same claim.

## The three mutation shapes

Property names are namespaced because AutoCAD has three different setters for what looks like
one idea, and the source library uses all three:

    "InsertionPoint"   a plain COM property
    "dyn.Angle2"       GetDynamicBlockProperties(), matched on PropertyName
    "attr.DETNUM"      GetAttributes(), matched on TagString
"""
from __future__ import annotations

from typing import Any

from cadkit.com import pt, retry
from cadkit.log import get_logger
from cadkit.results import Refused
from cadkit.sidecar import Op

log = get_logger(__name__)

DYN = "dyn."
ATTR = "attr."

#: `create` specs we know how to build and, crucially, how to undo.
CREATE_KINDS = ("Line", "LWPolyline", "MText", "Text", "Circle", "InsertBlock")


class Recorder:
    """Collects ops. `apply=False` is a dry run."""

    def __init__(self, doc: Any, apply: bool = False, space: Any = None):
        self.doc = doc
        self.apply = apply
        self.space = space
        self.ops: list = []
        self.refusals: list = []
        self._touched: set = set()

    # -- reading --------------------------------------------------------------
    def _read(self, entity: Any, name: str) -> Any:
        if name.startswith(DYN):
            want = name[len(DYN):]
            for p in retry(lambda: entity.GetDynamicBlockProperties()):
                if p.PropertyName == want:
                    return _plain(p.Value)
            raise Refused(f"no dynamic property {want!r} on handle {entity.Handle}")
        if name.startswith(ATTR):
            want = name[len(ATTR):]
            for a in retry(lambda: entity.GetAttributes()):
                if a.TagString == want:
                    return a.TextString
            raise Refused(f"no attribute {want!r} on handle {entity.Handle}")
        return _plain(retry(lambda: getattr(entity, name)))

    def _write(self, entity: Any, name: str, value: Any) -> None:
        if name.startswith(DYN):
            want = name[len(DYN):]
            for p in retry(lambda: entity.GetDynamicBlockProperties()):
                if p.PropertyName == want:
                    retry(lambda: setattr(p, "Value", value))
                    return
            raise Refused(f"no dynamic property {want!r} on handle {entity.Handle}")
        if name.startswith(ATTR):
            want = name[len(ATTR):]
            for a in retry(lambda: entity.GetAttributes()):
                if a.TagString == want:
                    retry(lambda: setattr(a, "TextString", str(value)))
                    return
            raise Refused(f"no attribute {want!r} on handle {entity.Handle}")
        if name in ("InsertionPoint", "Coordinates", "Center", "StartPoint", "EndPoint"):
            value = pt(*value[:3]) if name != "Coordinates" else value
        retry(lambda: setattr(entity, name, value))

    # -- the writer's API -----------------------------------------------------
    def modify(self, entity: Any, after: dict, **meta: Any) -> dict:
        """Record (and in apply mode make) a change to an existing entity."""
        handle = str(retry(lambda: entity.Handle))
        layer = str(retry(lambda: entity.Layer))
        before = {name: self._read(entity, name) for name in after}
        normalised = {k: _plain(v) for k, v in after.items()}

        if self.apply:
            for name, value in after.items():
                self._write(entity, name, value)

        op = Op.modify(handle, before, normalised, layer=layer,
                       object=str(retry(lambda: entity.ObjectName)),
                       applied=bool(self.apply), **meta)
        self.ops.append(op)
        self._touched.add(handle)
        return op

    def create(self, spec: dict, **meta: Any) -> dict:
        """Record (and in apply mode draw) a new entity."""
        kind = spec.get("kind")
        if kind not in CREATE_KINDS:
            raise Refused(
                f"cannot create {kind!r}; known kinds are {CREATE_KINDS}. An entity we "
                "cannot build is also one we could not restore on undo.")
        layer = spec.get("layer")
        if not layer:
            raise Refused(
                "a create spec must name its layer: the recorded layer is what makes the "
                "delete on undo safe.")
        handle = None
        if self.apply:
            entity = self._draw(spec)
            retry(lambda: setattr(entity, "Layer", layer))
            handle = str(retry(lambda: entity.Handle))
            self._touched.add(handle)

        op = Op.create(handle, spec, layer=layer, applied=bool(self.apply), **meta)
        self.ops.append(op)
        return op

    def delete(self, entity: Any, restore: dict | None = None, **meta: Any) -> dict:
        """Record (and in apply mode perform) a deletion.

        `restore` is mandatory in practice: `cadkit.sidecar` refuses a delete op without one,
        so an irreversible delete cannot reach a sidecar.
        """
        handle = str(retry(lambda: entity.Handle))
        layer = str(retry(lambda: entity.Layer))
        if restore is None:
            raise Refused(
                f"delete of handle {handle} has no restore spec, so it could never be "
                "undone. Build one, or do not delete.")
        if self.apply:
            retry(lambda: entity.Delete())
        op = Op.delete(handle, restore, layer=layer, applied=bool(self.apply), **meta)
        self.ops.append(op)
        self._touched.add(handle)
        return op

    def refuse(self, why: str, **detail: Any) -> None:
        """Record that a target was considered and rejected.

        This is the mechanism behind "18 targets became 12": the ones that did not make it
        are part of the plan's output, not an absence from it.
        """
        self.refusals.append({"why": why, **detail})

    # -- drawing --------------------------------------------------------------
    def _draw(self, spec: dict) -> Any:
        space = self.space if self.space is not None else self.doc.ModelSpace
        kind = spec["kind"]
        if kind == "Line":
            return retry(lambda: space.AddLine(pt(*spec["p1"][:3]), pt(*spec["p2"][:3])))
        if kind == "Circle":
            return retry(lambda: space.AddCircle(pt(*spec["center"][:3]),
                                                 float(spec["radius"])))
        if kind == "MText":
            return retry(lambda: space.AddMText(pt(*spec["point"][:3]),
                                                float(spec.get("width", 0.0)),
                                                str(spec["text"])))
        if kind == "Text":
            return retry(lambda: space.AddText(str(spec["text"]), pt(*spec["point"][:3]),
                                               float(spec.get("height", 0.125))))
        if kind == "LWPolyline":
            from win32com.client import VARIANT
            import pythoncom

            flat = [float(v) for p in spec["points"] for v in p[:2]]
            arr = VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, flat)
            poly = retry(lambda: space.AddLightWeightPolyline(arr))
            if spec.get("closed"):
                retry(lambda: setattr(poly, "Closed", True))
            return poly
        if kind == "InsertBlock":
            return retry(lambda: space.InsertBlock(
                pt(*spec["point"][:3]), str(spec["name"]),
                float(spec.get("scale", 1.0)), float(spec.get("scale", 1.0)),
                float(spec.get("scale", 1.0)), float(spec.get("rotation", 0.0))))
        raise Refused(f"no draw routine for {kind!r}")  # pragma: no cover

    # -- results --------------------------------------------------------------
    @property
    def touched(self) -> set:
        return set(self._touched)

    def summary(self) -> dict:
        counts = {"modify": 0, "create": 0, "delete": 0}
        for op in self.ops:
            counts[op["kind"]] += 1
        counts["refused"] = len(self.refusals)
        return counts


def _plain(value: Any) -> Any:
    """COM values into JSON-able ones. Tuples become lists; everything else passes."""
    if isinstance(value, (tuple, list)):
        return [_plain(v) for v in value]
    if isinstance(value, (int, float, str, bool)) or value is None:
        return value
    return str(value)
