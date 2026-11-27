"""The namespace caller code runs in.

`cad_query`, `cad_plan` and `cad_modify` take **code**, not enum parameters. That is the
charter's central design call, and the reason is worth restating: the domain has an unbounded
number of operations -- place a callout, retext a table cell, measure a clearance, mirror a
leader -- and a bounded number of *guarantees*. Enumerate the guarantees; let the model write
the operation.

So this module's job is not to restrict what can be expressed. It is to decide what is in
reach, and `INJECTED` below is the answer. `tests/test_sandbox.py` asserts that set exactly,
which makes the test the specification.

## What this is and is not

It is **not** a security boundary. Code arrives from the model driving this server, in the
user's own session, with the user's own AutoCAD; it is not untrusted input and pretending
otherwise would buy nothing. There is no `__import__`, no `open`, no `subprocess` -- not to
contain an attacker but because a writer reaching for them has misunderstood the job, and
failing immediately is kinder than failing later.

What it *does* enforce is the read/write split: `ops` is simply **absent** from a `cad_query`
namespace, so a query has nothing to mutate through. The honest caveat from
`cadmcp.recorder` applies here too -- a snippet still holds a live COM entity and could set a
property directly -- so the real guard is the post-hoc unrecorded-change check, not this.
"""
from __future__ import annotations

import collections
import difflib
import itertools
import json
import math
import re
from typing import Any

from cadkit import com, lisp, render, sheet, state, text, viewport
from cadkit.config import Config
from cadkit.log import get_logger
from cadkit.results import Refused, Result

log = get_logger(__name__)

#: Builtins a writer legitimately needs. No `__import__`, `open`, `eval`, `exec`, `compile`
#: or `input`.
SAFE_BUILTINS = {
    "abs": abs, "all": all, "any": any, "bool": bool, "dict": dict, "divmod": divmod,
    "enumerate": enumerate, "filter": filter, "float": float, "frozenset": frozenset,
    "getattr": getattr, "hasattr": hasattr, "hash": hash, "int": int, "isinstance": isinstance,
    "iter": iter, "len": len, "list": list, "map": map, "max": max, "min": min, "next": next,
    "print": print, "range": range, "repr": repr, "reversed": reversed, "round": round,
    "set": set, "setattr": setattr, "slice": slice, "sorted": sorted, "str": str, "sum": sum,
    "tuple": tuple, "type": type, "zip": zip,
    "True": True, "False": False, "None": None,
    "Exception": Exception, "ValueError": ValueError, "KeyError": KeyError,
    "IndexError": IndexError, "TypeError": TypeError, "AttributeError": AttributeError,
    "ZeroDivisionError": ZeroDivisionError, "StopIteration": StopIteration,
}

#: The names every snippet gets, by group. Kept as data so the test can assert it.
INJECTED = {
    "document": ("doc", "acad", "ms", "ps", "layouts", "layout"),
    "com": ("pt", "retry", "robust", "walk_block", "real_viewports", "plotted_layouts",
            "regen", "find_doc"),
    "measure": ("state", "viewport", "sheet_check", "ink_fraction", "is_clear",
                "page_size_in", "parse_dxf", "parse_point"),
    "mtext": ("norm", "NORM", "norm_map", "raw_span", "raw_split_at_norm_len", "mask",
              "derive_edits", "edit_risk", "digits_only_change", "is_tb_layer",
              "is_container", "outside_sheet"),
    "output": ("out", "Result", "Refused"),
    "config": ("cfg",),
    "stdlib": ("math", "json", "re", "itertools", "collections", "difflib"),
}
#: `ops` is deliberately NOT in INJECTED: it appears only for plan and modify.
WRITER_ONLY = ("ops",)


def build(doc: Any, cfg: Config, layout: Any = None, recorder: Any = None,
          out: Result | None = None) -> dict:
    """The globals dict a snippet executes in."""
    result = out if out is not None else Result()
    ns: dict = {
        "__builtins__": dict(SAFE_BUILTINS),
        # -- the drawing
        "doc": doc,
        "acad": getattr(doc, "Application", None),
        "ms": getattr(doc, "ModelSpace", None),
        "ps": getattr(doc, "PaperSpace", None),
        "layouts": getattr(doc, "Layouts", None),
        "layout": layout,
        # -- COM, with the guarantees already in them
        "pt": com.pt,
        "retry": com.retry,
        "robust": com.robust,
        "walk_block": com.walk_block,
        "real_viewports": com.real_viewports,
        "plotted_layouts": com.plotted_layouts,
        "regen": com.regen,
        "find_doc": com.find_doc,
        # -- measuring, never guessing
        "state": state,
        #: Model-space geometry to paper inches, through the viewport that shows it. The
        #: snippet cannot `import` anything, and without this it cannot ask what a viewport
        #: covers -- which is the question you have to answer BEFORE choosing a model_window
        #: to render, since `cad_render` refuses a window no viewport covers.
        "viewport": viewport,
        "sheet_check": sheet.check,
        "ink_fraction": render.ink_fraction,
        "is_clear": render.is_clear,
        "page_size_in": render.page_size_in,
        "parse_dxf": lisp.parse_dxf,
        "parse_point": lisp.parse_point,
        # -- MText: an entity's TextString is not its text. Compare keys, edit raw.
        "norm": text.norm, "NORM": text.norm, "norm_map": text.norm_map,
        "raw_span": text.raw_span, "raw_split_at_norm_len": text.raw_split_at_norm_len,
        "mask": text.mask, "derive_edits": text.derive_edits, "edit_risk": text.edit_risk,
        "digits_only_change": text.digits_only_change, "is_tb_layer": text.is_tb_layer,
        "is_container": text.is_container, "outside_sheet": text.outside_sheet,
        # -- output
        "out": result,
        "Result": Result,
        "Refused": Refused,
        "cfg": cfg,
        # -- stdlib
        "math": math, "json": json, "re": re,
        "itertools": itertools, "collections": collections, "difflib": difflib,
    }
    if recorder is not None:
        ns["ops"] = recorder
    return ns


def run(code: str, namespace: dict, label: str = "<cad_query>") -> Result:
    """Compile and execute, returning whatever `out` ended up holding.

    A snippet may also assign `out` to a fresh Result; both styles work.
    """
    try:
        compiled = compile(code, label, "exec")
    except SyntaxError as ex:
        raise Refused(f"{label} will not compile: {ex.msg} at line {ex.lineno}") from None
    exec(compiled, namespace)  # noqa: S102 - running caller code is the whole point
    out = namespace.get("out")
    if not isinstance(out, Result):
        raise Refused(
            f"{label} replaced `out` with a {type(out).__name__}. Append rows to it with "
            "out.add(category, **fields), and declare what you are looking for with "
            "out.expect(...) so a zero is flagged rather than returned quietly.")
    return out
