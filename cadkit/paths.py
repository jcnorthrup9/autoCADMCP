"""Path resolution. MCP_DESIGN invariant 7: one derived path root, never a literal.

The scar, preserved from e11lib.py's own comment because it is the best documentation of it:

    JOB used to be a hardcoded D: OneDrive path. That is a junction onto the same tree, so
    os.path.exists() follows it happily -- but an OPEN document's FullName is the C: path,
    so every normcase() match against JOB failed and lot-parameterised scripts asserted
    "... is not open" with the drawing open in front of you. ObjectDBX also refuses to Open
    through the junction.

`e11lib` then fixed it by deriving the root from `__file__`::

    SCRATCH = os.path.dirname(os.path.abspath(__file__))
    JOB     = os.path.dirname(os.path.dirname(SCRATCH))   # scripts -> _claude -> job

That is correct *only* because the scripts folder happens to sit two levels inside the job.
An installed package has no such relationship, so deriving from `__file__` here would resolve
to site-packages. This module therefore **never** looks at `__file__`:

    explicit argument  ->  $CADKIT_JOB  ->  ./cadkit.toml upward search  ->  refuse

The other half of the fix is that SCRATCH is no longer the code directory. In the job folder
SCRATCH == the scripts folder, which is why ~1,900 generated PNGs, PDFs, JSONs and TXTs live
among 469 source files. Here it defaults to `<JOB>/_claude/scratch`.
"""
from __future__ import annotations

import os

#: Set by the MCP server stanza; see .mcp.json.
JOB_ENV = "CADKIT_JOB"
SCRATCH_ENV = "CADKIT_SCRATCH"
#: Moves the whole `<job>/_claude` root -- sidecars, plans and the default scratch -- for a job
#: whose own rules forbid writing at its root. The Awad job (20-3383) is one: its owner's rule
#: is "write only inside JohnExport", so there this is `<job>/JohnExport/_claude`. It must
#: still be inside the job, because sidecars are the job's record (see SIDECAR.md).
STATE_ENV = "CADKIT_STATE"
STATE_REL = "_claude"

#: Where permanent sidecars land, relative to JOB. The user's §8.3 call: these are the
#: defensible record of a submittal, so they are in the job's git, not in scratch.
SIDECAR_REL = os.path.join("_claude", "sidecars")
#: Where unclaimed cad_plan dry runs wait. Scratch -- a plan is not a record.
PLAN_REL = os.path.join("_claude", "scratch", "plans")
SCRATCH_REL = os.path.join("_claude", "scratch")


class PathError(RuntimeError):
    """Refused: we do not know where the job is, so we will not guess."""


def _norm(p: str) -> str:
    return os.path.normpath(os.path.abspath(p))


def find_job(start: str | os.PathLike | None = None) -> str | None:
    """Walk up from `start` looking for a `cadkit.toml`. Returns None if there is none."""
    cur = _norm(str(start) if start else os.getcwd())
    while True:
        if os.path.exists(os.path.join(cur, "cadkit.toml")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def resolve_job(job: str | os.PathLike | None = None,
                env: dict | None = None,
                start: str | os.PathLike | None = None) -> str:
    """The job root, by the documented precedence. Raises rather than guessing."""
    env = os.environ if env is None else env
    for cand in (job, env.get(JOB_ENV)):
        if cand:
            p = _norm(str(cand))
            if not os.path.isdir(p):
                raise PathError(f"REFUSED: job root does not exist: {p}")
            return p
    found = find_job(start)
    if found:
        return found
    raise PathError(
        "REFUSED: no job root. Pass job=..., set %s, or put a cadkit.toml at the job root. "
        "Deriving it from the package location is exactly the bug invariant 7 exists to "
        "prevent." % JOB_ENV)


class Paths:
    """Resolved roots for one job. Create once, pass around."""

    __slots__ = ("job", "state", "scratch")

    def __init__(self, job: str | os.PathLike | None = None,
                 scratch: str | os.PathLike | None = None,
                 env: dict | None = None,
                 start: str | os.PathLike | None = None,
                 state: str | os.PathLike | None = None):
        env = os.environ if env is None else env
        self.job = resolve_job(job, env=env, start=start)
        st = state or env.get(STATE_ENV)
        if st:
            st = str(st)
            # A relative state root is relative to the JOB, not the server's cwd.
            st = _norm(st if os.path.isabs(st) else os.path.join(self.job, st))
            if not self.inside_job(st):
                raise PathError(f"REFUSED: {STATE_ENV} must be inside the job ({self.job}); "
                                f"got {st}. Sidecars are the job's record.")
        self.state = st or os.path.join(self.job, STATE_REL)
        self.scratch = _norm(str(scratch or env.get(SCRATCH_ENV)
                                 or os.path.join(self.state, "scratch")))

    # -- derived roots --------------------------------------------------------
    @property
    def sidecars(self) -> str:
        return os.path.join(self.state, "sidecars")

    @property
    def plans(self) -> str:
        return os.path.join(self.state, "scratch", "plans")

    def ensure(self) -> "Paths":
        """Create scratch, plan and sidecar directories. Safe to call repeatedly."""
        for d in (self.scratch, self.plans, self.sidecars):
            os.makedirs(d, exist_ok=True)
        return self

    # -- membership -----------------------------------------------------------
    def inside_job(self, path: str | os.PathLike) -> bool:
        """Is `path` within the job tree? Uses normcase, like get_doc's FullName match."""
        p = os.path.normcase(_norm(str(path)))
        root = os.path.normcase(self.job)
        return p == root or p.startswith(root + os.sep)

    def scratch_file(self, name: str) -> str:
        os.makedirs(self.scratch, exist_ok=True)
        return os.path.join(self.scratch, name)

    def __repr__(self) -> str:
        return f"Paths(job={self.job!r}, state={self.state!r}, scratch={self.scratch!r})"


def same_file(a: str | os.PathLike, b: str | os.PathLike) -> bool:
    """The comparison that the junction broke.

    normcase + abspath is what `get_doc` matches an open document's `FullName` with. Where the
    OS can tell us (both paths exist), `os.path.samefile` sees *through* a junction, so a
    `D:\\OneDrive\\...` literal and the live `C:\\Users\\...\\OneDrive\\...` path compare equal
    here even though their strings never will. Callers matching against a live `FullName` still
    need the string form -- AutoCAD reports one spelling and only that spelling.
    """
    an, bn = _norm(str(a)), _norm(str(b))
    if os.path.normcase(an) == os.path.normcase(bn):
        return True
    try:
        return os.path.samefile(an, bn)
    except OSError:
        return False
