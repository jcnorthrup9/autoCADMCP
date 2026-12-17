"""AutoLISP through `SendCommand`, and the poll loop it forces on every caller.

Some things COM does not expose -- raw DXF group codes, and `-PLOT` with its prompts -- so the
library injects AutoLISP via `doc.SendCommand`. The catch: **SendCommand is fire-and-forget.**
It returns as soon as the command is queued, not when it has run. So every LISP call in the
source is followed by a hand-rolled loop watching for an output file:

    state.py    polls 30 x 0.5s, then `break`s after one extra 0.5s sleep
    render.py   polls 90 x 1.0s, then `sys.exit("plot did not produce a file")`

Both have the same hole, and it is the one the whole server exists to close: **"the file
exists" is not "the file is finished".** LISP opens the file, writes lines, and closes it; a
poll that fires between the open and the close reads a truncated harvest. `state.py` sleeps
half a second and hopes. The consequence is not an error -- it is a *plausible wrong answer*,
which is the failure class behind every scar in the charter.

The fix has to be a *guarantee*, not a better guess. Waiting for the size to stop changing is
only a heuristic: if the writer pauses for longer than the settle window -- which it will, on a
drawing big enough to be slow -- the reader wakes up on a truncated file and cannot tell. So
every program this module generates ends by writing a **sentinel line**, and `wait_for_file`
will not return until it sees it. A harvest without its terminator is a failed harvest.

`parse_dxf` then refuses anything it cannot parse completely, rather than returning the part it
understood. The source parses this output with `ast.literal_eval` on string munging in one
place and a bare `eval` in another; neither raises on a short read, and a short read of a
viewport harvest yields a *believable* viewport.
"""
from __future__ import annotations

import os
import time
from typing import Any

from .log import get_logger
from .results import Refused

log = get_logger(__name__)


def lisp_path(path: str) -> str:
    """LISP wants forward slashes in a string literal."""
    return path.replace("\\", "/")


#: The command line truncates input at around 2,000 characters, and it does so silently. A
#: truncated expression has unbalanced parens, so AutoCAD sits at a "(_>" prompt and every
#: later SendCommand queues behind it: the session hangs instead of failing. So no single
#: SendCommand may exceed this. (Carried over from the original autocad-mcp server.py, where a
#: long eval_lisp hung the session that way on 2026-12-08.)
MAX_LINE = 1800


def one_line(src: str) -> str:
    """Strip `;` and `;| |;` comments and fold whitespace outside strings onto one line.

    A newline at the command line is Enter, so a multi-line program sent as-is is run a line
    at a time. Strings are copied untouched, escapes and all.
    """
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c == '"':
            j = i + 1
            while j < n and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            out.append(src[i:j + 1])
            i = j + 1
        elif src.startswith(";|", i):
            j = src.find("|;", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
        elif c == ";":
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif c in "\r\n\t":
            out.append(" ")
            i += 1
        else:
            out.append(c)
            i += 1
    return _squeeze("".join(out))


def _squeeze(s: str) -> str:
    """Collapse runs of spaces outside strings."""
    out, i, n, prev_space = [], 0, len(s), False
    while i < n:
        c = s[i]
        if c == '"':
            j = i + 1
            while j < n and s[j] != '"':
                j += 2 if s[j] == "\\" else 1
            out.append(s[i:j + 1])
            i, prev_space = j + 1, False
            continue
        if c == " ":
            if not prev_space:
                out.append(c)
            prev_space = True
        else:
            out.append(c)
            prev_space = False
        i += 1
    return "".join(out).strip()


def top_level_forms(src: str) -> list[str]:
    """Split one-lined AutoLISP into its top-level forms. Refuses unbalanced parens."""
    forms: list[str] = []
    depth, start, i, n = 0, None, 0, len(src)
    while i < n:
        c = src[i]
        if c == '"':
            if start is None:
                start = i
            j = i + 1
            while j < n and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            if j >= n:
                raise Refused("unterminated string in LISP source")
            i = j + 1
            if depth == 0:
                forms.append(src[start:i])
                start = None
            continue
        if c == "(":
            if start is None:
                start = i
            depth += 1
        elif c == ")":
            depth -= 1
            if depth < 0:
                raise Refused("unbalanced parentheses in LISP source (extra ')')")
            if depth == 0:
                forms.append(src[start:i + 1])
                start = None
        elif c == " " and depth == 0 and start is not None:
            forms.append(src[start:i])
            start = None
        elif c != " " and start is None:
            start = i
        i += 1
    if depth != 0:
        #: Sending this would leave AutoCAD at "(_>" -- exactly the hang this module prevents.
        raise Refused(f"unbalanced parentheses in LISP source ({depth} unclosed)")
    if start is not None:
        forms.append(src[start:])
    return forms


def chunks(src: str, limit: int = MAX_LINE) -> list[str]:
    """Pack whole top-level forms into command lines no longer than `limit`.

    A form is never split: one that alone exceeds the limit is refused, because the only safe
    fix is in the source (break it into smaller defuns).
    """
    out: list[str] = []
    cur = ""
    for f in top_level_forms(one_line(src)):
        if len(f) > limit:
            raise Refused(
                f"one top-level LISP form is {len(f)} chars (limit {limit}); the command line "
                "would truncate it and hang AutoCAD. Split it into smaller defuns.",
                form_chars=len(f), limit=limit)
        if cur and len(cur) + 1 + len(f) > limit:
            out.append(cur)
            cur = f
        else:
            cur = f"{cur} {f}" if cur else f
    if cur:
        out.append(cur)
    return out


def send(doc: Any, source: str) -> None:
    """Queue a LISP program. Returns immediately -- it does NOT wait.

    The program goes as one or more command lines of whole top-level forms, each under
    `MAX_LINE`, in order. AutoCAD runs queued input in sequence, so a program split this way
    behaves as the one-line original would.
    """
    from .com import retry

    parts = chunks(source)
    if len(parts) > 1:
        log.debug("LISP program sent as %d command lines", len(parts))
    for part in parts:
        line = part + "\n"
        retry(lambda line=line: doc.SendCommand(line))


#: Every generated program writes this as its last line. Its presence is the only proof that
#: LISP finished rather than that the file happened to exist when we looked.
SENTINEL = "#CADKIT-END"


def wait_for_file(path: str, timeout: float = 30.0, poll: float = 0.25,
                  settle: float = 0.5, sentinel: str | None = SENTINEL) -> str:
    """Wait for `path` to be COMPLETE, then read it.

    With `sentinel`, completeness is proven: we return only once that line is present. That
    is a guarantee, and it is why the generated programs all write one.

    With `sentinel=None` -- for a file some other tool produces -- we fall back to waiting for
    the size to stop changing for `settle` seconds. Be aware that this is a heuristic and not
    equivalent: a writer that pauses longer than `settle` will be read mid-write. The source's
    poll loops do not even do this much; `state.py` sleeps 0.5s after first seeing the file
    and hopes.
    """
    deadline = time.time() + timeout
    last_size = -1
    stable_since: float | None = None
    while time.time() < deadline:
        try:
            size = os.path.getsize(path)
        except OSError:
            size = -1
        if size > 0:
            text = _read(path)
            if sentinel is not None:
                if sentinel in text:
                    return text.split(sentinel, 1)[0]
            elif size == last_size:
                if stable_since is None:
                    stable_since = time.time()
                elif time.time() - stable_since >= settle:
                    return text
            else:
                stable_since = None
        last_size = size
        time.sleep(poll)
    detail = (f"no {sentinel!r} terminator" if sentinel is not None
              else f"size never settled (last {last_size})")
    raise Refused(
        f"LISP produced no complete output at {path} within {timeout:.0f}s ({detail}). "
        "Treat this as a failed harvest, not an empty one.")


def _read(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:  # pragma: no cover - the writer holds it for an instant
        return ""


def send_for_file(doc: Any, source: str, out_path: str, timeout: float = 30.0,
                  poll: float = 0.25, settle: float = 0.5,
                  sentinel: str | None = SENTINEL) -> str:
    """Run LISP that writes `out_path`, and return its finished contents.

    Deletes the output first, as `state.py` does. That matters for the same reason invariant 3
    matters: a stale file from the previous run is indistinguishable from a successful one, and
    PLAYBOOK 41 is a guard that passed on the previous run's picture three times before anyone
    noticed.
    """
    try:
        os.remove(out_path)
    except OSError:
        pass
    send(doc, source)
    return wait_for_file(out_path, timeout=timeout, poll=poll, settle=settle,
                         sentinel=sentinel)


# ------------------------------------------------------------------ DXF harvest
def entget_program(out_path: str, selector: str, codes: tuple | list,
                   tag: str = "E") -> str:
    """A LISP program that writes `code=value` lines for every entity `selector` matches.

    `selector` is an `ssget` filter list, e.g. `(quote ((0 . "VIEWPORT")))`.
    """
    code_list = " ".join(str(int(c)) for c in codes)
    return (
        "(progn (vl-load-com) "
        f'(setq _f (open "{lisp_path(out_path)}" "w")) '
        "(defun _w (tg l cs) (foreach c cs "
        '(if (assoc c l) (write-line (strcat tg " " (itoa c) "=" '
        "(vl-prin1-to-string (cdr (assoc c l)))) _f)))) "
        f"(setq _ss (ssget \"_X\" {selector}) _i 0) "
        "(if _ss (while (< _i (sslength _ss)) "
        f'(_w "{tag}" (entget (ssname _ss _i)) (list {code_list})) '
        "(setq _i (1+ _i)))) "
        f'(write-line "{SENTINEL}" _f) '
        "(close _f) (princ))"
    )


def parse_dxf(text: str, tag: str | None = None) -> list[dict]:
    """Parse `TAG code=value` lines into one dict per entity. Strict by design.

    Entities are separated by a repeat of the first code seen. A line that does not parse
    raises -- the source's `eval`/`literal_eval` on string munging silently yields a
    plausible wrong viewport instead, and a plausible wrong viewport is how a render ends up
    cropping the wrong part of a sheet.
    """
    rows: list[dict] = []
    cur: dict = {}
    first_code: str | None = None
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        parts = line.split(" ", 1)
        if len(parts) != 2 or "=" not in parts[1]:
            raise Refused(f"unparseable DXF harvest at line {lineno}: {raw!r}")
        got_tag, rest = parts
        if tag is not None and got_tag != tag:
            continue
        code, _, value = rest.partition("=")
        code = code.strip()
        if not code.isdigit():
            raise Refused(f"non-numeric DXF code at line {lineno}: {raw!r}")
        if first_code is None:
            first_code = code
        if code == first_code and cur:
            rows.append(cur)
            cur = {}
        cur[code] = _value(value.strip(), lineno, raw)
    if cur:
        rows.append(cur)
    return rows


def _value(value: str, lineno: int, raw: str) -> Any:
    """A DXF value: a number, a quoted string, or a point list `(x y z)`.

    An EMPTY value is refused. `E 10=` with nothing after it is a line LISP was still writing
    when we read the file -- the exact truncation this module exists to catch. An empty string
    is a plausible value for a text code, which is what makes accepting it dangerous.
    """
    if not value:
        raise Refused(f"empty DXF value at line {lineno}: {raw!r} (a truncated write)")
    if value.startswith('"') and value.endswith('"') and len(value) >= 2:
        return value[1:-1]
    if value.startswith("(") and value.endswith(")"):
        inner = value[1:-1].replace(",", " ").split()
        try:
            return [float(v) for v in inner]
        except ValueError:
            raise Refused(f"unparseable DXF point at line {lineno}: {raw!r}") from None
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        return value


def parse_point(value: Any, want: int = 2) -> tuple:
    """A point from a harvested value, refusing a short read.

    This replaces `ast.literal_eval(d["10"].replace(" ", ","))`. The difference is the length
    check: a truncated harvest gives a one- or two-element list that the old code happily
    turned into coordinates.
    """
    if isinstance(value, (list, tuple)):
        vals = list(value)
    elif isinstance(value, (int, float)):
        vals = [float(value)]
    else:
        raise Refused(f"not a point: {value!r}")
    if len(vals) < want:
        raise Refused(
            f"short point {vals!r}: wanted {want} coordinates, got {len(vals)}. "
            "A truncated harvest must not be read as a position.")
    return tuple(float(v) for v in vals[:want])
