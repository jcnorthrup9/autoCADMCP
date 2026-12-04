"""The invariants that are claims about the whole package, enforced by scanning it.

Three rules cannot be checked at any one call site, because they are properties of every call
site. Each has cost a real failure somewhere, so each gets a test rather than a comment:

* **invariant 8** -- the server never saves a drawing. The charter says this rule "has held all
  month" by discipline. Discipline is what 60 of 107 writers lacked an undo for; a scan holds.
* **stdout is the MCP transport.** 461 of the 469 source scripts print, and several functions
  promoted into this package printed from inside themselves. One stray print corrupts JSON-RPC
  and the failure looks like a dead server, not a bad line.
* **no module-level COM dispatch**, or importing the package needs AutoCAD -- which would make
  the whole suite un-runnable in CI and on any machine without it.
"""
from __future__ import annotations

import ast
import pathlib

import cadkit
import cadmcp

PACKAGES = [pathlib.Path(cadkit.__file__).parent, pathlib.Path(cadmcp.__file__).parent]

#: `cadkit.cli` and `cadmcp.__main__` are console entry points: their stdout is a human's
#: terminal, and keeping it byte-identical is what lets the job scripts go on working.
STDOUT_EXEMPT = {"cli.py", "__main__.py"}


def _sources():
    for pkg in PACKAGES:
        for py in sorted(pkg.rglob("*.py")):
            yield py, ast.parse(py.read_text(encoding="utf-8"), filename=str(py))


def _attr_chain(node: ast.AST) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def test_nothing_in_the_package_saves_a_drawing():
    """Invariant 8, structurally. The user saves."""
    offenders = []
    for py, tree in _sources():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in ("Save", "SaveAs"):
                    offenders.append(f"{py.name}:{node.lineno} .{node.func.attr}()")
    assert not offenders, "invariant 8 violated: " + ", ".join(offenders)


def test_a_headless_save_is_spelled_only_behind_its_guard():
    """Invariant 8's headless form. A script's `_.QSAVE` is a string, invisible to the scan
    above, so this one scans string constants: the save command may appear only in
    `cadkit/headless.py`, where `guard_save` limits it to a scratch copy."""
    import re

    pat = re.compile(r"\b_?\.?(Q?SAVE|SAVEAS)\b", re.I)
    offenders = []
    for py, tree in _sources():
        if py.name == "headless.py" and py.parent.name == "cadkit":
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                for ln in node.value.splitlines():
                    if pat.fullmatch(ln.strip()):
                        offenders.append(f"{py.name}:{node.lineno} {ln.strip()!r}")
    assert not offenders, "a save command outside cadkit.headless: " + ", ".join(offenders)


def test_the_library_never_writes_to_stdout():
    offenders = []
    for py, tree in _sources():
        if py.name in STDOUT_EXEMPT:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = (node.func.id if isinstance(node.func, ast.Name)
                        else _attr_chain(node.func))
                if name == "print" or name.endswith("stdout.write"):
                    offenders.append(f"{py.name}:{node.lineno} {name}")
            if isinstance(node, ast.Attribute) and _attr_chain(node).endswith(
                    "stdout.reconfigure"):
                offenders.append(f"{py.name}:{node.lineno} stdout.reconfigure")
    assert not offenders, (
        "stdout is the MCP transport; log to stderr instead: " + ", ".join(offenders))


def test_no_module_level_com_dispatch():
    """Importing the package must not need AutoCAD running."""
    bad_calls = {"GetActiveObject", "Dispatch", "GetInterfaceObject", "DispatchEx"}
    offenders = []
    for py, tree in _sources():
        for node in tree.body:  # module level only
            for sub in ast.walk(node):
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    break
                if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                    if sub.func.attr in bad_calls:
                        offenders.append(f"{py.name}:{sub.lineno} {sub.func.attr}")
    assert not offenders, "COM dispatched at import time: " + ", ".join(offenders)


def test_no_sys_exit_in_the_library():
    """The source spells refusal `sys.exit("REFUSED: ...")` in 31 files. A server cannot
    exit, so refusal has to be an exception the tool layer can report."""
    offenders = []
    for py, tree in _sources():
        if py.name in STDOUT_EXEMPT:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _attr_chain(node.func) == "sys.exit":
                offenders.append(f"{py.name}:{node.lineno}")
    assert not offenders, "raise Refused instead of exiting: " + ", ".join(offenders)


def test_every_module_imports_cleanly():
    """Catches a circular import or a module-level side effect before a tool hits it."""
    import importlib

    for pkg in PACKAGES:
        for py in sorted(pkg.rglob("*.py")):
            if py.name == "__init__.py":
                continue
            mod = f"{pkg.name}.{py.relative_to(pkg).with_suffix('').as_posix().replace('/', '.')}"
            importlib.import_module(mod)
