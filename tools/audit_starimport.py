"""Does the shim actually cover what a job's scripts use? Read-only.

`from e11lib import *` appears in 267 of the 469 scripts in the source library, so "the shim
re-exports the right names" is not something to take on faith -- a missing name is an
`AttributeError` in the middle of someone's permit resubmittal.

This parses every script, collects the names it uses but never defines or imports, and reports
which of those the shim would have to supply. It imports nothing from the job and executes
nothing.

    py -3.12 tools/audit_starimport.py "<job folder>" [--shim shim]
"""
from __future__ import annotations

import argparse
import ast
import os
import pathlib
import sys

STAR_MODULES = ("e11lib", "ndlib", "rt")


class Scope(ast.NodeVisitor):
    """Collect names a module binds, and names it reads."""

    def __init__(self) -> None:
        self.bound: set = set()
        self.used: set = set()
        self.star_from: set = set()
        self.named_from: dict = {}

    def visit_Import(self, node: ast.Import) -> None:
        for a in node.names:
            self.bound.add((a.asname or a.name).split(".")[0])

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for a in node.names:
            if a.name == "*":
                self.star_from.add(node.module or "?")
            else:
                self.bound.add(a.asname or a.name)
                if node.module in STAR_MODULES:
                    self.named_from.setdefault(node.module, set()).add(a.name)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.bound.add(node.name)
        self._args(node)
        self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._args(node)
        self.generic_visit(node)

    def _args(self, node: ast.AST) -> None:
        args = getattr(node, "args", None)
        if args is None:
            return
        for group in (args.posonlyargs, args.args, args.kwonlyargs):
            for a in group:
                self.bound.add(a.arg)
        for a in (args.vararg, args.kwarg):
            if a:
                self.bound.add(a.arg)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.bound.add(node.name)
        self.generic_visit(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.name:
            self.bound.add(node.name)
        self.generic_visit(node)

    def visit_comprehension(self, node: ast.comprehension) -> None:  # pragma: no cover
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.bound.add(node.id)
        else:
            self.used.add(node.id)

    def visit_Global(self, node: ast.Global) -> None:
        self.bound.update(node.names)


def shim_surface(shim_dir: str) -> dict:
    """What each shim file would export, by static reading -- no import, no COM."""
    out: dict = {}
    for name in STAR_MODULES:
        path = os.path.join(shim_dir, f"{name}.py")
        if not os.path.exists(path):
            out[name] = None
            continue
        tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8"))
        names: set = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for a in node.names:
                    if a.name != "*":
                        names.add(a.asname or a.name)
            elif isinstance(node, ast.Import):
                for a in node.names:
                    names.add((a.asname or a.name).split(".")[0])
            elif isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        names.add(t.id)
            elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                names.add(node.name)
        out[name] = {n for n in names if not n.startswith("_")}
    return out


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("job", help="the job folder")
    ap.add_argument("--scripts", default=os.path.join("_claude", "scripts"))
    ap.add_argument("--shim", default="shim")
    args = ap.parse_args(argv)

    src = pathlib.Path(args.job) / args.scripts
    if not src.is_dir():
        print(f"no scripts folder at {src}", file=sys.stderr)
        return 2

    surface = shim_surface(args.shim)
    builtins_names = set(dir(__builtins__)) | set(dir(__import__("builtins")))

    star_users: dict = {}
    needed: dict = {}
    unresolved: dict = {}
    total = 0

    for py in sorted(src.glob("*.py")):
        total += 1
        try:
            tree = ast.parse(py.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError as ex:
            unresolved.setdefault("!syntax", set()).add(f"{py.name}: {ex.msg}")
            continue
        scope = Scope()
        scope.visit(tree)
        for mod in scope.star_from:
            star_users.setdefault(mod, []).append(py.name)
        for mod, names in scope.named_from.items():
            needed.setdefault(mod, set()).update(names)

        if not scope.star_from & set(STAR_MODULES):
            continue
        free = scope.used - scope.bound - builtins_names - {"__file__", "__name__", "__doc__"}
        provided: set = set()
        for mod in scope.star_from:
            if surface.get(mod):
                provided |= surface[mod]
        for name in sorted(free - provided):
            unresolved.setdefault(name, set()).add(py.name)

    print(f"scanned {total} scripts in {src}\n")
    print("star imports:")
    for mod in STAR_MODULES:
        users = star_users.get(mod, [])
        have = "shim present" if surface.get(mod) else "NO SHIM"
        print(f"  from {mod} import *   {len(users):>3} file(s)   [{have}]")

    print("\nnames imported explicitly (these MUST be exported):")
    for mod in STAR_MODULES:
        want = sorted(needed.get(mod, ()))
        if not want:
            continue
        have = surface.get(mod) or set()
        missing = [n for n in want if n not in have]
        mark = "OK" if not missing else f"MISSING {missing}"
        print(f"  {mod}: {want}  -> {mark}")

    print("\nfree names in star-importing scripts that no shim provides:")
    if not unresolved:
        print("  (none -- the shim surface is complete)")
    for name, files in sorted(unresolved.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        sample = ", ".join(sorted(files)[:4])
        more = f" (+{len(files) - 4} more)" if len(files) > 4 else ""
        print(f"  {name:<22} {len(files):>3} file(s)  {sample}{more}")
    return 0 if not unresolved else 1


if __name__ == "__main__":
    sys.exit(main())
