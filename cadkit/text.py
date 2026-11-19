"""MText, and why you cannot compare drawing text with `==`.

Ported from the job library's `ndlib.py`, which is the best-tested code in the kernel -- it has
the only real unit test in 469 scripts, and that test exists because there are *two*
independent implementations of the same normalisation here and they must agree.

## What the problem is

An MText entity's `TextString` is not its text. It is text interleaved with formatting codes:

    {\\fArial|b0|i0;\\H0.75x;3,621}\\P\\pxqc;SQ. FT.

`\\P` is a line break, `\\p...;` is paragraph properties, `\\S1/2;` is a stacked fraction,
`%%d` is a degree sign, `\\~` is a non-breaking space, and braces group a format run. Two
entities can read identically on the sheet and share no bytes.

So there are two functions, and the distinction between them is the whole module:

* **`norm`** is a lossy *comparison key*. Lowercased, whitespace-collapsed, formatting
  discarded. Use it to decide whether two strings say the same thing. **Never write it back to
  a drawing** -- it would strip the formatting it ignored.
* **`norm_map`** returns the same key *plus an index*, mapping each character of the key back
  to its offset in the raw string. That is what makes a surgical edit possible: find the span
  in normalised space, convert it with `raw_span`, and splice the raw string so every
  formatting code outside the edit survives untouched.

## Two warnings carried over from the source

**Never retype an MText literal; copy `TextString` off the live entity.** Several formatting
codes are valid Python escapes -- in a plain literal `"\\f"` becomes a form feed, silently
corrupting the font run while the source still *looks* right. Writing the file through a shell
heredoc can eat the backslashes again before Python ever sees them.

**A same-length retext makes every geometric guard a no-op.** If the replacement normalises to
the same length as the original, nothing moves, so any check that looks for movement passes.
Compare the text, not the geometry.
"""
from __future__ import annotations

import functools
import re

#: `\pxsm1.5;` `\pxqc;` -- paragraph properties. Dropped.
RE_PPROPS = re.compile(r"\\p[^;\\]*;")
#: `\P` is a LINE BREAK, not a deletion. Treating it as nothing joins two lines into a word.
RE_PBREAK = re.compile(r"\\P")
#: `\S1/2;` `\S1^2;` -- a stacked fraction. Both halves are real text and must be kept.
RE_STACK = re.compile(r"\\S([^;\\]*);")
#: `\~` is a non-breaking space.
RE_NBSP = re.compile(r"\\~")
#: `\\` `\{` `\}` and stray escaped punctuation.
RE_ESCAPED = re.compile(r"\\([\\{}~'\"])")
#: `%%d` and friends. Order matters: `%%%` must come after the two-letter forms.
PCT = [("%%u", ""), ("%%o", ""), ("%%k", ""), ("%%U", ""), ("%%O", ""), ("%%K", ""),
       ("%%d", "\u00b0"), ("%%c", "\u00d8"), ("%%p", "\u00b1"), ("%%%", "%")]
PCT3 = dict(PCT)
#: Any remaining `\X...;` run, a bare `\X`, or a grouping brace.
STRIP = re.compile(r"\\[A-Za-z][^;\\]*;|\\[A-Za-z]|[{}]")
RE_WS = re.compile(r"\s+")


def _stack_sub(m: re.Match) -> str:
    body = m.group(1)
    for sep in ("^", "/", "#"):
        if sep in body:
            a, b = body.split(sep, 1)
            return f"{a.strip()}/{b.strip()}" if a.strip() and b.strip() else a + b
    return body


@functools.lru_cache(maxsize=65536)
def norm(s: str) -> str:
    """A raw MText string -> a comparison key. Lossy on purpose; never written back."""
    if not s:
        return ""
    t = RE_PPROPS.sub("", s)
    t = RE_PBREAK.sub("\n", t)
    t = RE_STACK.sub(_stack_sub, t)
    t = RE_NBSP.sub(" ", t)
    t = RE_ESCAPED.sub(r"\1", t)
    for a, b in PCT:
        t = t.replace(a, b)
    t = STRIP.sub("", t)
    return RE_WS.sub(" ", t).strip().casefold()


#: The original spelling, kept because the playbook and the job scripts say `NORM`.
NORM = norm


def norm_len(s: str) -> int:
    return len(norm(s))


@functools.lru_cache(maxsize=4096)
def norm_map(raw: str) -> tuple:
    """-> `(key, idx)` where `idx[k]` is the offset in `raw` of the k-th character of `key`.

    A single pass, deliberately: this duplicates `norm`'s logic, and the two agreeing is what
    `tests/test_text.py` checks on every case. They are separate because `norm` is a chain of
    regex substitutions, which cannot track positions, and this needs to.
    """
    out: list = []
    idx: list = []
    i, n = 0, len(raw)
    while i < n:
        c = raw[i]
        if c == "\\" and i + 1 < n:
            d = raw[i + 1]
            if d == "P":
                out.append("\n"); idx.append(i); i += 2; continue
            if d == "~":
                out.append(" "); idx.append(i); i += 2; continue
            if d in "\\{}'\"":
                out.append(d); idx.append(i); i += 2; continue
            if d == "S":                                       # \S1/2; -> 1/2
                sc, bs = raw.find(";", i + 2), raw.find("\\", i + 2)
                if sc != -1 and (bs == -1 or sc < bs):
                    m = RE_STACK.match(raw, i)
                    if m:
                        for ch in _stack_sub(m):
                            out.append(ch); idx.append(i)
                        i = m.end(); continue
                i += 2; continue
            if d.isalpha():                                    # \p...; \f...; \H...; or \L
                sc, bs = raw.find(";", i + 2), raw.find("\\", i + 2)
                if sc != -1 and (bs == -1 or sc < bs):
                    i = sc + 1; continue
                i += 2; continue
            out.append(c); idx.append(i); i += 1; continue      # a lone backslash
        if c == "%" and raw[i:i + 3] in PCT3:
            for ch in PCT3[raw[i:i + 3]]:
                out.append(ch); idx.append(i)
            i += 3; continue
        if c in "{}":
            i += 1; continue
        out.append(c); idx.append(i); i += 1

    #: Collapse whitespace, strip and casefold -- carrying the map along.
    o2: list = []
    i2: list = []
    prev_ws = True
    for ch, src in zip(out, idx):
        if ch.isspace():
            if prev_ws:
                continue
            o2.append(" "); i2.append(src); prev_ws = True
        else:
            o2.append(ch); i2.append(src); prev_ws = False
    while o2 and o2[-1] == " ":
        o2.pop(); i2.pop()
    return "".join(o2).casefold(), tuple(i2)


def raw_span(raw: str, i: int, j: int, idx: tuple | None = None) -> str:
    """The slice of `raw` whose normalisation is `key[i:j]`. Empty when the span is empty."""
    if idx is None:
        _, idx = norm_map(raw)
    if i >= j or not idx:
        return ""
    i = max(0, min(i, len(idx) - 1))
    j = max(i + 1, min(j, len(idx)))
    start = idx[i]
    end = idx[j] if j < len(idx) else len(raw)
    return raw[start:end]


def raw_split_at_norm_len(raw: str, target: int) -> tuple:
    """`(head, tail)` where `norm(head)` is the first `target` normalised characters."""
    _key, idx = norm_map(raw)
    if target <= 0:
        return "", raw
    if target >= len(idx):
        return raw, ""
    cut = idx[target]
    return raw[:cut], raw[cut:]


# ------------------------------------------------------------------ volatile tokens
#: Text that MUST differ between two drawings of the same thing, and must never be copied
#: across. Masking these is what lets "do these two sheets say the same thing?" be answerable.
#:
#: These are patterns, not values, so they generalise -- but the set is a judgement about one
#: jurisdiction's paperwork, so a different job overrides it. The APN entry is a scar: the
#: original `\d{3}-\d{3}-\d{3}` missed Fresno County's two-digit last group, and a sheet diff
#: then offered to copy one parcel number onto another drawing as an ordinary text edit.
VOLATILE = [
    (re.compile(r"\blot\s*[0-9]+\b", re.I), "<LOT>"),
    (re.compile(r"\bb\d{2}-\d{4,6}\b", re.I), "<PERMIT>"),
    (re.compile(r"\bp\d{2}-\d{4,6}\b", re.I), "<PERMIT>"),
    (re.compile(r"\be\d{2}-?\d{3,5}\b", re.I), "<JOB>"),
    (re.compile(r"\b\d{3}-\d{3}-\d{2,3}\b"), "<APN>"),
    (re.compile(r"\b[\d,]+(?:\.\d+)?\s*(?:sq\.?\s*ft\.?|s\.?f\.?)\b", re.I), "<AREA>"),
    (re.compile(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b"), "<DATE>"),
    (re.compile(r"\b\d{3,5}\s+[a-z][a-z .]*?"
                r"(?:street|st|avenue|ave|road|rd|drive|dr|boulevard|blvd|way|lane|ln"
                r"|court|ct|place|pl)\b", re.I), "<ADDR>"),
    (re.compile(r"\.dwg\b", re.I), "<DWG>"),
]


@functools.lru_cache(maxsize=65536)
def mask(key: str, extra: tuple = ()) -> tuple:
    """-> `(key with volatile tokens replaced, tuple of the tags that matched)`.

    `extra` takes `(pattern, tag)` pairs for job-specific values -- drawing numbers, a client's
    file-naming scheme. Pass them as a tuple so the cache still works.
    """
    hits: list = []
    t = key
    for rx, tag in list(VOLATILE) + list(extra):
        if isinstance(rx, str):
            rx = re.compile(rx, re.I)
        if rx.search(t):
            hits.append(tag)
            t = rx.sub(tag, t)
    return t, tuple(sorted(set(hits)))


RE_DIGITS = re.compile(r"[\d,./'\"\u2019-]+")


def digits_only_change(a: str, b: str) -> bool:
    """Do these differ *only* in their numbers?

    A guard, not a convenience. Two strings differing only in digits are usually a quantity
    that was recalculated for this drawing -- a count, an area, a span -- and copying one over
    the other writes a number that was never checked. The scar: a `3,621` -> `3,591` edit on
    an electrical sheet, offered as an ordinary retext.
    """
    ka, kb = norm(a), norm(b)
    if ka == kb:
        return False
    return RE_DIGITS.sub("#", ka) == RE_DIGITS.sub("#", kb)


# ------------------------------------------------------------------ deriving a safe edit
def derive_edits(source_raw: str, target_raw: str, max_ops: int = 12,
                 min_ratio: float = 0.60) -> list | None:
    """`(old, new)` pairs applicable to `target_raw`, or **None** if not safely derivable.

    The problem this solves: you want to make a drawing's text match another drawing's, and
    you cannot write the normalised key back because it has lost the formatting. So: diff the
    *keys*, lift the corresponding *raw* substrings out of each side through `norm_map`'s
    index, and demand each `old` occurs **exactly once** in the raw target.

    Returning None is the feature. Three separate conditions produce it, and every one of them
    means "a human should look at this":

    * the two strings are less than `min_ratio` similar -- two unrelated sentences otherwise
      yield a pile of meaningless word swaps, which would then be *written*;
    * more than `max_ops` changes, which is a rewrite rather than an edit;
    * a changed span cannot be isolated to a unique occurrence in the raw target, so applying
      it could hit the wrong one.
    """
    import difflib

    a, ia = norm_map(target_raw)
    b, ib = norm_map(source_raw)
    if not a or not b:
        return None
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if sm.ratio() < min_ratio:
        return None
    ops = [o for o in sm.get_opcodes() if o[0] != "equal"]
    if not ops or len(ops) > max_ops:
        return None

    pairs: list = []
    seen: set = set()
    for _tag, i1, i2, j1, j2 in ops:
        #: Widen to whole words, so the raw lookup has something unique to find.
        while i1 > 0 and a[i1 - 1] not in " \n":
            i1 -= 1
        while i2 < len(a) and a[i2] not in " \n":
            i2 += 1
        while j1 > 0 and b[j1 - 1] not in " \n":
            j1 -= 1
        while j2 < len(b) and b[j2] not in " \n":
            j2 += 1
        old_r = raw_span(target_raw, i1, i2, ia).strip()
        new_r = raw_span(source_raw, j1, j2, ib).strip()
        if not old_r or old_r == new_r:
            continue
        if target_raw.count(old_r) != 1:
            return None
        if norm(old_r) != a[i1:i2].strip():
            return None
        if norm(new_r) != b[j1:j2].strip():
            return None
        if old_r in seen:
            return None
        seen.add(old_r)
        pairs.append([old_r, new_r])
    return pairs or None


def edit_risk(edits: list | None, extra_volatile: tuple = ()) -> str | None:
    """Why a derived edit set must NOT be applied unattended. None if it is safe.

    Four hazards, each one observed writing something false:

    1. **Volatile text.** The edit touches a permit number, a parcel number, an area, a date.
       Compared on the NORMALISED text, not the raw: a parcel number split across font runs
       (`578-140-4}2{\\fArial...;`) looks like a formatting difference to a raw comparison,
       which once called the edit safe and offered to copy one drawing's APN onto another.
    2. **Digits-only.** An electrical sheet offered `3,621` -> `3,591` and `13,871` ->
       `13,841`. Those are one building's load calculations, derived from its floor area. The
       buildings are not the same size, so copying the numbers is simply false -- and no
       volatile pattern catches a bare comma-separated number. An edit that only moves digits
       is DATA, not wording.
    3. **Overlapping.** One sheet produced `ENTRY, KITCHEN,` -> `KITCHEN,` followed by
       `KITCHEN,` -> `KITCHEN, DINING AREA,`. Applied in order, the second rewrites what the
       first just produced, so the result depends on sequencing rather than on either edit's
       intent.
    4. **Deletions.** A replacement that is shorter and strictly contained in the original is
       *removing* text, which is not what making one drawing match another is for.
    """
    if not edits:
        return None
    for o, n in edits:
        for side in (norm(o), norm(n)):
            hits = mask(side, extra_volatile)[1]
            if hits:
                return "touches volatile text " + ",".join(hits)
    if all(RE_DIGITS.sub("", norm(o)).strip() == RE_DIGITS.sub("", norm(n)).strip()
           for o, n in edits):
        return "digits-only change (recalculated data, not wording)"
    for i, (o1, n1) in enumerate(edits):
        for j, (o2, _n2) in enumerate(edits):
            if i == j:
                continue
            if o2 and (o2 in n1 or (o2 in o1 and o1 != o2)):
                return f"overlapping edits ({o1[:30]!r} interacts with {o2[:30]!r})"
    for o, n in edits:
        if n and n in o and len(n) < len(o):
            return f"edit deletes text ({o[:30]!r} -> {n[:30]!r})"
    return None


# ------------------------------------------------------------------ the title-block fence
#: The decisive rule is the LAYER, not the block name. A title block's variable text is often
#: loose paper-space MText -- a date, the file name, the sheet number -- while the block insert
#: itself reports no attributes at all. A block-name fence would admit the sheet number and the
#: date into every comparison, and since the file name contains the lot, it would manufacture a
#: bogus "these drawings differ" hit on every sheet.
TB_NAME = re.compile(r"^title\s*block", re.I)


def is_tb_layer(layer: str, base: frozenset | set | None = None,
                hint: re.Pattern | None = None) -> bool:
    """Is this layer part of the title block?

    Deliberately makes **no** block-table call. Walking the block table over ObjectDBX is
    unusable here: `Blocks.Count` alone measured 4.80s and enumerating 19 definitions never
    finished, because touching an xref block definition makes DBX resolve the xref from disk.
    The layer name is enough. See `cadkit.dbx.blocks`, which refuses for the same reason.
    """
    from .config import Config

    cfg = Config()
    base = cfg.tb_base if base is None else base
    hint = cfg.tb_hint if hint is None else hint
    lc = (layer or "").casefold()
    return lc in base or bool(hint.search(lc))


def is_container(bbox: tuple | list, min_w: float = 20.0, min_h: float = 15.0) -> bool:
    """A sheet-wide box is the border or a frame, not a note."""
    (x0, y0), (x1, y1) = bbox[0][:2], bbox[1][:2]
    return (x1 - x0) > min_w and (y1 - y0) > min_h


def outside_sheet(bbox: tuple | list, sheet_w: float = 36.0, sheet_h: float = 24.0,
                  tol: float = 0.01) -> bool:
    """Does this bounding box fall off the sheet? Off-sheet text does not print."""
    (x0, y0), (x1, y1) = bbox[0][:2], bbox[1][:2]
    return x0 < -tol or y0 < -tol or x1 > sheet_w + tol or y1 > sheet_h + tol
