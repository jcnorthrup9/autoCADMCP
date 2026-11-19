"""Structured results. MCP_DESIGN invariant 6: a query returning zero of something says so.

The scar: `sd04_plan.py` kept the last xref insert it saw. Lot 2 has four, two of them
unresolved, so it reported **0 roof lines** -- not an error, just a recon with nothing in it.
The pattern behind every expensive failure on this job is the same: *a silent zero or a silent
default, never an exception.*

So a result is not a list. It is rows plus the counts of what the caller said it was looking
for, and a count of zero on an *expected* category is a FLAG -- surfaced at the top of the
payload where a model reading the result cannot skim past it.

    r = Result()
    r.expect("roof_lines", "beams")          # declare up front what we are hunting
    for ln in found:
        r.add("roof_lines", handle=ln.Handle, layer=ln.Layer)
    r.flags   # -> ["ZERO: expected 'beams', found none"]

`expect()` is the whole mechanism. A category nobody declared can legitimately be empty; a
category the caller asked about cannot be empty quietly.
"""
from __future__ import annotations

from typing import Any, Iterable


class Result:
    """Rows, per-category counts, explicit flags, and free-form notes."""

    __slots__ = ("rows", "expected", "notes", "_flags", "meta")

    def __init__(self, **meta: Any):
        self.rows: list[dict] = []
        self.expected: list[str] = []
        self.notes: list[str] = []
        self._flags: list[str] = []
        self.meta: dict = dict(meta)

    # -- declaring intent -----------------------------------------------------
    def expect(self, *categories: str) -> "Result":
        """Declare the categories this query is hunting for. Zero of any is a flag."""
        for c in categories:
            if c not in self.expected:
                self.expected.append(c)
        return self

    # -- accumulating ---------------------------------------------------------
    def add(self, category: str, **fields: Any) -> "Result":
        self.rows.append({"category": category, **fields})
        return self

    def extend(self, category: str, items: Iterable[dict]) -> "Result":
        for it in items:
            self.add(category, **it)
        return self

    def note(self, msg: str) -> "Result":
        self.notes.append(msg)
        return self

    def flag(self, msg: str) -> "Result":
        """Raise a flag by hand -- something the caller must not skim past."""
        if msg not in self._flags:
            self._flags.append(msg)
        return self

    # -- reading --------------------------------------------------------------
    @property
    def counts(self) -> dict:
        out: dict = {c: 0 for c in self.expected}
        for r in self.rows:
            c = r.get("category", "?")
            out[c] = out.get(c, 0) + 1
        return out

    @property
    def flags(self) -> list[str]:
        """Hand-raised flags, plus one per expected-but-empty category."""
        counts = self.counts
        auto = [f"ZERO: expected {c!r}, found none" for c in self.expected
                if counts.get(c, 0) == 0]
        return self._flags + auto

    @property
    def ok(self) -> bool:
        """True only if nothing is flagged. A zero on an expected category is not ok."""
        return not self.flags

    def of(self, category: str) -> list[dict]:
        return [r for r in self.rows if r.get("category") == category]

    def __len__(self) -> int:
        return len(self.rows)

    def __bool__(self) -> bool:
        """Deliberately NOT emptiness.

        `if result:` on a plain list is how a silent zero reads as "nothing to do". Here a
        Result is truthy when it is *trustworthy*, so an unflagged empty result is True and a
        flagged one is False. Use `len(r)` when you want a row count.
        """
        return self.ok

    # -- serialising ----------------------------------------------------------
    def to_dict(self) -> dict:
        """Flags first, so a model reading the payload meets them before the rows."""
        d: dict = {}
        if self.flags:
            d["flags"] = self.flags
        d["ok"] = self.ok
        d["counts"] = self.counts
        if self.meta:
            d["meta"] = self.meta
        if self.notes:
            d["notes"] = self.notes
        d["rows"] = self.rows
        return d

    def to_text(self, limit: int = 200) -> str:
        """Human-readable, flags loudest. Mirrors the fixed-width tables the scripts print."""
        out: list[str] = []
        for f in self.flags:
            out.append(f"!! {f}")
        counts = self.counts
        if counts:
            out.append("counts: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
        for n in self.notes:
            out.append(f"   {n}")
        for r in self.rows[:limit]:
            cat = r.get("category", "?")
            rest = ", ".join(f"{k}={v}" for k, v in r.items() if k != "category")
            out.append(f"   {cat:<16} {rest}")
        if len(self.rows) > limit:
            out.append(f"   ... {len(self.rows) - limit} more rows")
        if not out:
            out.append("(no rows, nothing expected)")
        return "\n".join(out)

    def __repr__(self) -> str:
        return f"Result(rows={len(self.rows)}, flags={len(self.flags)}, ok={self.ok})"


class Refused(RuntimeError):
    """A guard said no.

    The scripts spell this `sys.exit("REFUSED: ...")` in 42 places. In a server we need it as
    an exception so the tool layer can report it without killing the process. MCP_DESIGN §8.4:
    refuse hard and early -- friction at the right moment is the entire value.
    """

    def __init__(self, msg: str, **detail: Any):
        super().__init__(msg if msg.startswith("REFUSED") else f"REFUSED: {msg}")
        self.detail = detail
