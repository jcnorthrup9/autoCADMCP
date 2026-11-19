"""Sidecars: the record of every change, and the only way back. MCP_DESIGN invariant 1.

The number behind this module: **107 scripts in the source modify a drawing, and 47 have an
undo.** Writing one by hand is a courtesy, and courtesies are what 60 writers skipped. Here a
write either records before/after for every handle it touched or it does not happen.

The user's call on MCP_DESIGN §8.3 was that these are **permanent**: a stable versioned format
in the job folder, in the job's git, defensible to a plan checker. So `schema` is present from
the first write, and the format is documented in `docs/SIDECAR.md` rather than inferred.

## One schema, three kinds of writer

The source has two incompatible undo conventions, and unifying them is most of the work here:

* **Edit writers** record before/after per handle. `s31_l2_place.py` is PLAYBOOK 46's named
  reference implementation: `{dwg, rows: [{h, det, before: {x,y,a2,d1}, after: {...}}]}`. Its
  `undo()` re-resolves each handle, writes `before` back, and **skips** handles that have
  vanished rather than failing on them -- which is right, and is kept.
* **Geometry writers** create entities, drop a `*_handles.txt` list, and are reverted by
  `fp_undo.py`, which deletes by handle but only on an `OK_LAYERS` allowlist, so "a stale or
  wrong handle file cannot delete someone else's work."

Here both are `ops`: a `modify` op carries `before` and `after`, a `create` op carries only
`after` and is undone by deletion, and a `delete` op carries a full restore spec or **is
refused at plan time**. Irreversible deletes do not happen.

`fp_undo`'s guarantee is kept and strengthened. For sidecars written here the authority is the
layer recorded *at creation*, which a stale handle file cannot match by construction. The
config allowlist remains the only guard for adopted legacy handle files, and a handle outside
it aborts the whole undo before anything is deleted.
"""
from __future__ import annotations

import getpass
import hashlib
import json
import os
import platform
import secrets
import socket
from datetime import datetime, timezone
from typing import Any

from .log import get_logger
from .results import Refused

log = get_logger(__name__)

SCHEMA = "cadkit.sidecar/1"
#: One line per op, so an auditor reads one file to see the whole history of a job.
INDEX_NAME = "index.jsonl"

KINDS = ("modify", "create", "delete")


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_op_id() -> str:
    """Sortable by time, unique without a lock."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{secrets.token_hex(4)}"


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical(obj: Any) -> str:
    """Stable JSON, for hashing. Sorted keys, no incidental whitespace."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def round_floats(obj: Any, places: int = 6) -> Any:
    """Round floats throughout a structure, for digests that survive a re-read.

    COM returns coordinates like `-982.15736116877`. A dry run re-executed a second later
    must reproduce the same digest, and 6 decimal places is both the precision the source's
    own sidecars record and far finer than any drawing tolerance.
    """
    if isinstance(obj, float):
        return round(obj, places)
    if isinstance(obj, dict):
        return {k: round_floats(v, places) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [round_floats(v, places) for v in obj]
    return obj


def actor() -> dict:
    from . import __version__

    try:
        user = getpass.getuser()
    except Exception:  # pragma: no cover
        user = None
    return {"host": socket.gethostname(), "user": user,
            "cadkit": __version__, "python": platform.python_version()}


# ------------------------------------------------------------------ building
class Op(dict):
    """One recorded change. A dict so it serialises without ceremony."""

    @classmethod
    def modify(cls, handle: str, before: dict, after: dict, **meta: Any) -> "Op":
        return cls(kind="modify", handle=str(handle),
                   before=round_floats(before), after=round_floats(after), **meta)

    @classmethod
    def create(cls, handle: str | None, spec: dict, layer: str, **meta: Any) -> "Op":
        #: `layer` is mandatory: it is what makes the delete on undo safe, and a legacy
        #: handle file's inability to supply it is why that path needs an allowlist.
        return cls(kind="create", handle=(str(handle) if handle else None),
                   before=None, after={"spec": round_floats(spec)}, layer=layer, **meta)

    @classmethod
    def delete(cls, handle: str, restore: dict | None, layer: str, **meta: Any) -> "Op":
        return cls(kind="delete", handle=str(handle),
                   before={"restore": round_floats(restore) if restore else None},
                   after=None, layer=layer, **meta)


class Sidecar:
    """Build, write, read and reverse one record."""

    def __init__(self, dwg: str, tool: str = "cad_modify", intent: str = "",
                 kind: str = "apply", plan: dict | None = None,
                 op_id: str | None = None, undoes: str | None = None):
        self.op_id = op_id or new_op_id()
        self.data: dict = {
            "schema": SCHEMA,
            "op_id": self.op_id,
            "kind": kind,
            "undoes": undoes,
            "tool": tool,
            "created_utc": utc_now(),
            "actor": actor(),
            "plan": plan,
            "intent": intent,
            "target": {"dwg": os.path.abspath(dwg)},
            "ops": [],
            "counts": {},
            "verify": {},
            "undo": {"status": "available", "undone_by": None},
        }

    # -- accumulate -----------------------------------------------------------
    def add(self, op: Op | dict) -> "Sidecar":
        if op.get("kind") not in KINDS:
            raise Refused(f"unknown op kind {op.get('kind')!r}; expected one of {KINDS}")
        if op["kind"] == "delete" and not (op.get("before") or {}).get("restore"):
            #: Invariant 1 taken to its conclusion: a change we cannot undo is not a change
            #: we make. The refusal belongs at plan time, where it is free.
            raise Refused(
                f"delete of handle {op.get('handle')!r} has no restore spec, so it could "
                "never be undone. Refused at record time.")
        op = dict(op)
        op["i"] = len(self.data["ops"])
        self.data["ops"].append(op)
        return self

    def target_stat(self) -> "Sidecar":
        """Stamp the drawing's mtime and size, so a later undo can tell if it moved."""
        p = self.data["target"]["dwg"]
        if os.path.exists(p):
            st = os.stat(p)
            self.data["target"].update(mtime_ns=st.st_mtime_ns, size=st.st_size)
        return self

    def verify(self, **fields: Any) -> "Sidecar":
        self.data["verify"].update(fields)
        return self

    def finalise(self) -> dict:
        counts = {k: 0 for k in KINDS}
        for op in self.data["ops"]:
            counts[op["kind"]] += 1
        counts["total"] = len(self.data["ops"])
        self.data["counts"] = counts
        self.data["ops_digest"] = ops_digest(self.data["ops"])
        return self.data

    # -- persist --------------------------------------------------------------
    def write(self, sidecar_dir: str) -> str:
        """Write the record and append one line to the directory's index."""
        data = self.finalise()
        stamp = datetime.now(timezone.utc)
        out_dir = os.path.join(sidecar_dir, stamp.strftime("%Y"), stamp.strftime("%m"))
        os.makedirs(out_dir, exist_ok=True)
        path = os.path.join(out_dir, f"{self.op_id}_{self.data['tool']}.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1, default=str)
        append_index(sidecar_dir, data, path)
        log.info("sidecar %s (%d ops) -> %s", self.op_id, data["counts"]["total"], path)
        return path


def ops_digest(ops: list) -> str:
    """A digest of the proposed change, stable across a re-run.

    Handles are sorted and floats rounded, so re-executing the same dry run against an
    unchanged drawing reproduces it -- which is what makes `cad_plan` -> `cad_modify`
    hash-matching possible at all.
    """
    norm = sorted(
        ({"kind": o["kind"], "handle": o.get("handle"),
          "before": round_floats(o.get("before")), "after": round_floats(o.get("after")),
          "layer": o.get("layer")} for o in ops),
        key=lambda o: (o["kind"], str(o["handle"])))
    return "sha256:" + sha256(canonical(norm))


def append_index(sidecar_dir: str, data: dict, path: str) -> None:
    os.makedirs(sidecar_dir, exist_ok=True)
    row = {"op_id": data["op_id"], "utc": data["created_utc"], "kind": data["kind"],
           "tool": data["tool"], "dwg": data["target"]["dwg"],
           "counts": data["counts"], "undoes": data.get("undoes"),
           "file": os.path.relpath(path, sidecar_dir).replace(os.sep, "/")}
    with open(os.path.join(sidecar_dir, INDEX_NAME), "a", encoding="utf-8") as fh:
        fh.write(canonical(row) + "\n")


def read(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if data.get("schema") != SCHEMA:
        data = adopt(data, path)
    return data


def mark_undone(path: str, by_op_id: str) -> None:
    data = read(path)
    data.setdefault("undo", {})["status"] = "undone"
    data["undo"]["undone_by"] = by_op_id
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, default=str)


# ------------------------------------------------------------------ reversal
def reverse(data: dict) -> list:
    """The ops that undo `data`, in reverse order.

    A `modify` swaps before and after. A `create` becomes a `delete` -- and carries no restore
    spec, because re-creating something the user asked to remove is not undo. A `delete`
    becomes a `create` from its recorded restore spec.
    """
    out: list = []
    for op in reversed(data.get("ops", [])):
        if op.get("applied") is False:
            continue
        kind = op["kind"]
        if kind == "modify":
            out.append({"kind": "modify", "handle": op["handle"],
                        "before": op.get("after"), "after": op.get("before"),
                        "layer": op.get("layer"), "from_op": op.get("i")})
        elif kind == "create":
            out.append({"kind": "delete", "handle": op["handle"],
                        "layer": op.get("layer"), "from_op": op.get("i"),
                        "before": {"restore": None}, "after": None})
        elif kind == "delete":
            out.append({"kind": "create", "handle": None,
                        "after": op.get("before", {}).get("restore"),
                        "layer": op.get("layer"), "from_op": op.get("i")})
    return out


def may_delete(op: dict, allowlist: frozenset | set | None,
               current_layer: str | None = None) -> None:
    """`fp_undo.py`'s guarantee, kept: a wrong handle must not delete someone's work.

    The recorded layer is the authority where we have one -- a stale handle file cannot match
    a layer it never recorded. The allowlist is the fallback for adopted legacy files, and a
    handle outside it raises, which aborts the undo before anything is deleted.
    """
    recorded = op.get("layer")
    allow = {str(a).casefold() for a in (allowlist or ())}
    if recorded:
        if current_layer is None or str(current_layer).casefold() == str(recorded).casefold():
            return
        raise Refused(
            f"handle {op.get('handle')!r} is now on layer {current_layer!r} but was created "
            f"on {recorded!r}; refusing to delete something that has been moved or reused")
    if not allow:
        raise Refused(
            f"handle {op.get('handle')!r} has no recorded layer and no allowlist is "
            "configured, so a delete cannot be shown to be safe. Set undo_ok_layers.")
    if str(current_layer or "").casefold() not in allow:
        raise Refused(
            f"handle {op.get('handle')!r} is on layer {current_layer!r}, which is not in the "
            f"allowlist {sorted(allow)}; refusing to delete")


# ------------------------------------------------------------------ legacy adoption
def adopt(data: dict, path: str = "") -> dict:
    """Read a pre-cadkit sidecar into schema 1. 421 of these exist.

    Recognised by shape, because none of them carry a version.
    """
    rows = data.get("rows")
    dwg = data.get("dwg") or data.get("lot") or ""
    sc = Sidecar(str(dwg), tool="legacy", intent=f"adopted from {os.path.basename(path)}",
                 kind="apply")
    sc.data["schema"] = SCHEMA
    sc.data["adopted_from"] = {"file": path, "keys": sorted(data)}

    if isinstance(rows, list) and rows and isinstance(rows[0], dict) and "h" in rows[0]:
        #: s31_l2_place.py's shape: x/y/a2/d1 per handle.
        for row in rows:
            before, after = dict(row.get("before") or {}), dict(row.get("after") or {})
            sc.add(Op.modify(row["h"], _lift(before), _lift(after),
                             layer=row.get("layer"), note=row.get("det")))
        return sc.finalise()

    created = data.get("created")
    if isinstance(created, list) and created:
        #: kn6_mirror_L2.json's shape: handles only, so undo is delete-only and needs the
        #: configured allowlist to be safe.
        for h in created:
            handle = h if isinstance(h, str) else (h.get("h") if isinstance(h, dict) else None)
            sc.add(Op(kind="create", handle=handle, before=None,
                      after={"spec": None}, layer=None))
        return sc.finalise()

    raise Refused(
        f"cannot adopt {path or 'this sidecar'}: unrecognised shape with keys "
        f"{sorted(data)}. Adopt it explicitly rather than guessing.")


_LIFT = {"x": "x", "y": "y", "a2": "dyn.Angle2", "d1": "dyn.Distance1",
         "ip": "InsertionPoint", "oldpts": "Coordinates"}


def _lift(d: dict) -> dict:
    """Map a legacy row's short keys onto property names."""
    out: dict = {}
    if "x" in d and "y" in d:
        out["InsertionPoint"] = [d["x"], d["y"], d.get("z", 0.0)]
    for k, v in d.items():
        if k in ("x", "y", "z"):
            continue
        out[_LIFT.get(k, k)] = v
    return out


def from_handle_file(path: str, dwg: str, layer: str | None = None) -> dict:
    """Adopt a `*_handles.txt` list. 24 writers in the source produce these.

    No layer is recorded in the file, so every op here is undoable only against the
    configured allowlist -- which is precisely the guard `fp_undo.py` added, and the reason
    it added it.
    """
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        handles = [ln.strip() for ln in fh if ln.strip()]
    sc = Sidecar(dwg, tool="legacy-handles",
                 intent=f"adopted from {os.path.basename(path)}")
    sc.data["adopted_from"] = {"file": path, "handles": len(handles)}
    for h in handles:
        sc.add(Op(kind="create", handle=h, before=None, after={"spec": None}, layer=layer))
    return sc.finalise()
