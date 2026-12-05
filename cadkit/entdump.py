"""A per-handle dump of a drawing, taken inside a headless run, and the diff of two of them.

This is how a headless edit gets a sidecar. The live backend records each write as it makes it,
through `ops`; a console script is AutoLISP, and it records nothing. So the run dumps the
drawing before the body and again after it, in the same process, and the difference between
the two dumps *is* the change: a handle only in the second is a `create`, only in the first a
`delete`, in both with different tags a `modify`.

**Why not DXFOUT**, which `docs/headless/HANDOFF.md` suggested. Measured on 2026-12-04 against a
real sheet (18-Ajit A4.1): two DXFOUTs of an untouched drawing, one after the other, differ in
about thirty objects. Every ACAD_TABLE entity rebuilds its cache on export -- new 310 blobs,
a new 360 pointer -- and the XRECORDs and DICTIONARYs behind those caches are freed and
re-allocated under fresh handles each time. A diff built on that reports edits nobody made, on
every run. This dump is plain `entget`, which allocates nothing, so a run with an empty body
diffs to zero, and `tests/test_entdump.py` pins that a zero here is a real zero.

What is dumped:

* every entity `entnext` walks: model space and the CURRENT layout's paper space only,
  sub-entities (attributes, old-style vertices) included
* every layout's paper space, through `(ssget "_X" '((67 . 1)))`, with each entity's
  attributes or vertices up to its SEQEND. Without this a body that switched CTAB showed one
  sheet's paper space as deleted and another's as created -- 108 ops for a bare
  `(setvar "CTAB" ...)` on a real sheet. (`tblnext` does not list `*Paper_Space<n>` records
  at all, so the block walk below cannot reach them.) The current layout's entities are
  reached twice; `parse` keeps one
* the entities of every block definition, and its BLOCK header -- except xrefs and
  xref-dependent blocks, whose contents belong to another file
* LAYER, LTYPE, STYLE and DIMSTYLE records, except xref-dependent ones
* the LAYOUT objects, which hold each sheet's plot setup

Not dumped: the header, VPORT/VIEW/UCS records (a zoom changes them), dictionaries and other
objects. A change confined to those is not seen, and `diff` cannot say so -- the docstring of
`cad_modify`'s headless form does.

The format is one line per tag, written by the LISP below:

    @<handle>|<type>
    <code>=<value>          reals by rtos at 16 places, points as x,y,z, enames as #<handle>
    x<app>:<code>=<value>   extended data
    !ERR <message>          an entity the dump could not serialise
    END                     the dump finished

A dump without END, or with any !ERR, is refused rather than diffed: a partial dump would show
the missing half of the drawing as deleted.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from .headless import lisp_path, set_string
from .results import Refused

#: The serialiser. Every line is under `headless.MAX_LINE`. Names are `ckd:` so a body is
#: unlikely to collide with them, and a body that redefines one breaks only its own run.
#:
#: Two measurements shaped it (2026-12-04, 18-Ajit A4.1, ~4,000 objects):
#:
#: * **`write-line` slows down as its file grows.** 10,000 calls took 0.3 s at the start of a
#:   file and 9 s once it held a megabyte. One call per tag made a dump take 30 s. So each
#:   object is built into one string and written with one call, and the dump starts a new part
#:   file every `PART` objects; `read` stitches the parts back together.
#: * `entget`, `entnext` and `tblnext` are cheap: walking every block definition's 3,260
#:   entities with `entget` took 31 ms.
PART = 400

DUMP_LISP = [
    ";; A DIMSTYLE record keeps its handle in 105, every other object in 5.",
    "(defun ckd:hd (d) (cond ((cdr (assoc 5 d))) ((cdr (assoc 105 d))) (\"?\")))",
    "(defun ckd:h (e / d) (if (setq d (entget e)) (ckd:hd d) \"?\"))",
    "(defun ckd:j (l sep / s) (setq s (car l))",
    "  (foreach x (cdr l) (setq s (strcat s sep x))) (if s s \"\"))",
    "(defun ckd:s (v / ty) (setq ty (type v))",
    "  (cond ((= ty 'REAL) (rtos v 2 16)) ((= ty 'INT) (itoa v)) ((= ty 'STR) v)",
    "        ((= ty 'ENAME) (strcat \"#\" (ckd:h v)))",
    "        ((= ty 'LIST) (ckd:j (mapcar 'ckd:s v) \",\"))",
    "        (T (vl-prin1-to-string v))))",
    "(defun ckd:t (k v) (setq ckd:a (cons (strcat k \"=\" (ckd:s v)) ckd:a)))",
    "(defun ckd:w (e / d c)",
    "  (setq d (entget e '(\"*\")))",
    "  (setq ckd:a (list (strcat \"@\" (ckd:hd d) \"|\" (cdr (assoc 0 d)))))",
    "  (foreach p d (setq c (car p))",
    "    (cond ((member c '(-1 5 105)))",
    "          ((= c -3) (foreach a (cdr p) (foreach q (cdr a)",
    "             (ckd:t (strcat \"x\" (car a) \":\" (itoa (car q))) (cdr q)))))",
    "          (T (ckd:t (itoa c) (cdr p)))))",
    "  (write-line (ckd:j (reverse ckd:a) \"\\n\") ckd:f))",
    "(defun ckd:o () (if ckd:f (close ckd:f))",
    "  (setq ckd:f (open (strcat ckd:p \".\" (itoa ckd:k)) \"w\") ckd:k (1+ ckd:k) ckd:c 0))",
    "(defun ckd:x (e / r) (setq r (vl-catch-all-apply 'ckd:w (list e)))",
    "  (if (vl-catch-all-error-p r)",
    "    (write-line (strcat \"!ERR \" (vl-catch-all-error-message r)) ckd:f))",
    "  (setq ckd:c (1+ ckd:c)) (if (>= ckd:c %d) (ckd:o)))" % PART,
    "(defun ckd:dump (path / e b n nm tn ss i)",
    "  (setq ckd:p path ckd:k 0 ckd:f nil) (ckd:o)",
    "  (setq e (entnext))",
    "  (while e (ckd:x e) (setq e (entnext e)))",
    ";; entnext stops at the CURRENT layout's paper space. Every layout's, with sub-entities:",
    "  (if (setq ss (ssget \"_X\" '((67 . 1))))",
    "    (repeat (setq i (sslength ss)) (setq e (ssname ss (setq i (1- i)))) (ckd:x e)",
    "      (if (= 1 (cdr (assoc 66 (entget e))))",
    "        (while (and (setq e (entnext e))",
    "                    (progn (ckd:x e) (/= \"SEQEND\" (cdr (assoc 0 (entget e))))))))))",
    "  (setq b (tblnext \"BLOCK\" T))",
    "  (while b (setq nm (cdr (assoc 2 b)))",
    "    (if (and (= 0 (logand 52 (cdr (assoc 70 b))))",
    "             (not (wcmatch (strcase nm) \"`*MODEL_SPACE,`*PAPER_SPACE*\")))",
    "      (progn (setq n (tblobjname \"BLOCK\" nm))",
    "             (while n (ckd:x n) (setq n (entnext n)))))",
    "    (setq b (tblnext \"BLOCK\")))",
    "  (foreach tn '(\"LAYER\" \"LTYPE\" \"STYLE\" \"DIMSTYLE\")",
    "    (setq b (tblnext tn T))",
    "    (while b (if (= 0 (logand 16 (cdr (assoc 70 b))))",
    "               (ckd:x (tblobjname tn (cdr (assoc 2 b)))))",
    "      (setq b (tblnext tn))))",
    "  (foreach p (dictsearch (namedobjdict) \"ACAD_LAYOUT\")",
    "    (if (= 350 (car p)) (ckd:x (cdr p))))",
    "  (write-line \"END\" ckd:f) (close ckd:f) (setq ckd:f nil) (princ))",
]


def dump_call(path: str | os.PathLike) -> list[str]:
    """The script lines that dump the open drawing to `path` (its parts are `path.0`, ...)."""
    return set_string("ckd:dp", lisp_path(path)) + ["(ckd:dump ckd:dp)"]


@dataclass
class Obj:
    handle: str
    kind: str
    tags: list[tuple[str, str]]

    def keyed(self) -> dict[str, str]:
        """Tags by key, with a repeated code numbered: `10`, `10#1`, `10#2`. A polyline's
        vertices are all code 10, and they are told apart by position."""
        seen: dict[str, int] = {}
        out: dict[str, str] = {}
        for code, value in self.tags:
            n = seen.get(code, 0)
            seen[code] = n + 1
            out[code if n == 0 else f"{code}#{n}"] = value
        return out

    @property
    def layer(self) -> str | None:
        return next((v for c, v in self.tags if c == "8"), None)


def parse(text: str, *, source: str = "dump") -> dict[str, Obj]:
    """Read a dump. Refuses one that did not finish, or that could not serialise something."""
    objs: dict[str, Obj] = {}
    cur: Obj | None = None
    errors: list[str] = []
    finished = False
    for ln in text.splitlines():
        if ln == "END":
            finished = True
            break
        if ln.startswith("@"):
            handle, _, kind = ln[1:].partition("|")
            #: The same handle walked twice -- a block entity reached by `entnext` and by its
            #: definition -- is the same object; keep the first.
            cur = None if handle in objs else Obj(handle, kind, [])
            if cur is not None:
                objs[handle] = cur
        elif ln.startswith("!ERR"):
            errors.append(ln[5:])
        elif cur is not None:
            code, eq, value = ln.partition("=")
            if eq:
                cur.tags.append((code, value))
            elif cur.tags:
                #: A string with a raw newline in it. Rare, but it is one value, not a tag.
                c, v = cur.tags[-1]
                cur.tags[-1] = (c, v + "\n" + ln)
    if not finished:
        raise Refused(f"the {source} did not finish (no END line), so a diff would show the "
                      "rest of the drawing as deleted. Read the run's stdout tail.")
    if errors:
        raise Refused(f"the {source} could not serialise {len(errors)} object(s): "
                      f"{errors[:3]}. Refusing to diff a partial picture of the drawing.",
                      errors=errors[:20])
    return objs


def read(path: str | os.PathLike, *, source: str = "dump") -> dict[str, Obj]:
    """Read a dump from its part files, `<path>.0`, `<path>.1`, ... in order."""
    parts: list[str] = []
    k = 0
    while os.path.exists(f"{path}.{k}"):
        with open(f"{path}.{k}", "r", encoding="mbcs" if os.name == "nt" else "cp1252",
                  errors="replace") as fh:
            parts.append(fh.read())
        k += 1
    if not parts:
        raise Refused(f"the {source} was never written ({path}.0): the run stopped before it. "
                      "Read the run's stdout tail.")
    return parse("".join(parts), source=source)


def remove(path: str | os.PathLike) -> None:
    """Delete a dump's part files."""
    k = 0
    while os.path.exists(f"{path}.{k}"):
        os.remove(f"{path}.{k}")
        k += 1


def _is_text(code: str) -> bool:
    """DXF group codes whose values are strings: names, handles, text. Layer "0" is a name."""
    if code.startswith("x"):                 # extended data: x<app>:<code>
        code = code.rsplit(":", 1)[-1]
    code = code.split("#", 1)[0]
    try:
        c = int(code)
    except ValueError:
        return True
    return (0 <= c <= 9 or c in (100, 102, 105, 999) or 300 <= c <= 369 or 390 <= c <= 399
            or 410 <= c <= 419 or 430 <= c <= 439 or 470 <= c <= 481 or 1000 <= c <= 1009)


def _value(code: str, v: str):
    """A dumped value as JSON: text stays text; a number is a number, a point a list."""
    if _is_text(code) or v.startswith("#"):
        return v
    parts = v.split(",")
    try:
        if len(parts) > 1:
            return [float(p) for p in parts]
        return int(v) if v.lstrip("-").isdigit() else float(v)
    except ValueError:
        return v


def _spec(o: Obj) -> dict:
    return {"type": o.kind, "tags": [[c, _value(c, v)] for c, v in o.tags]}


def is_layout_view(o: Obj) -> bool:
    """A layout's own pseudo-viewport: the VIEWPORT with id 1 (code 69).

    Its centre and height are the layout's current zoom, not anything drawn. Measured: with an
    empty body, the active layout's one moved between the two dumps every time -- the console
    settling its view. A modify of it would be an edit nobody made, so `diff` skips it. Its
    creation or deletion still counts; only a change to an existing one is ignored.
    """
    return o.kind == "VIEWPORT" and any(c == "69" and v.strip() == "1" for c, v in o.tags)


def _derived(kind: str, key: str, ka: dict, kb: dict) -> bool:
    """A key whose change is AutoCAD's bookkeeping, not an edit. Each was measured on a real
    sheet with an empty body or a bare CTAB switch (2026-12-04, 18-Ajit A4.1):

    * MTEXT 42/43 are the computed width and height of the text as laid out. On a layout that
      is not current they are stale until something touches the entity, and the first dump
      does -- so one title-block MTEXT went 5.52 -> 0.95 with nothing in the body. Its
      content (1, 3), box width (41) and height (40) are still compared.
    * VIEWPORT 68/69 are status and ID, assigned when a layout becomes current and 0 while it
      is not. A tab switch changes them on every viewport of both layouts. Only a change to or
      from 0 is skipped, so turning a viewport off on the current layout is still an edit.
    """
    base = key.split("#", 1)[0]
    if kind == "MTEXT":
        return base in ("42", "43")
    if kind == "VIEWPORT" and base in ("68", "69"):
        return "0" in (ka.get("69", "").strip(), kb.get("69", "").strip())
    return False


def diff(pre: dict[str, Obj], post: dict[str, Obj]) -> list[dict]:
    """The ops that take `pre` to `post`, in the sidecar's shape (`cadkit.sidecar.Op`).

    A `modify` carries only the keys that changed, as `dxf.<key>`, so a moved line records its
    two endpoints and not its colour. A `create` carries the whole new object as its spec; a
    `delete` carries the whole old one as its restore spec, so `Sidecar.add` accepts it.
    """
    from .sidecar import Op

    ops: list[dict] = []
    for h in sorted(set(pre) | set(post), key=lambda h: (len(h), h)):
        a, b = pre.get(h), post.get(h)
        #: Either side: a layout that was not current has its view at id 0, and becomes 1.
        if a is not None and b is not None and (is_layout_view(a) or is_layout_view(b)):
            continue
        if a is None:
            ops.append(Op.create(h, _spec(b), layer=b.layer or "", type=b.kind))
        elif b is None:
            ops.append(Op.delete(h, _spec(a), layer=a.layer or "", type=a.kind))
        else:
            ka, kb = a.keyed(), b.keyed()
            changed = sorted(k for k in set(ka) | set(kb) if ka.get(k) != kb.get(k)
                             and not _derived(b.kind, k, ka, kb))
            if changed:
                ops.append(Op.modify(
                    h, {f"dxf.{k}": _value(k, ka[k]) if k in ka else None for k in changed},
                    {f"dxf.{k}": _value(k, kb[k]) if k in kb else None for k in changed},
                    layer=b.layer, type=b.kind))
    return ops
