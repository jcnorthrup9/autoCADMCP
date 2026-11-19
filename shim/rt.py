"""COMPAT SHIM for `rt.py`. `robust` now lives in `cadkit.com`.

The original: re-run a whole COM scan from scratch if AutoCAD rejects a call mid-way, because
a rejection poisons the live enumerator and retrying a single property is not enough. That is
tier 2, and it is the retry tier the charter's invariant 5 undercounts -- only 30 of 469
scripts import it.

One behavioural change: the original printed each restart to stdout. cadkit logs to stderr,
so a script's stdout stays byte-identical.
"""
import sys, os                                                  # noqa: F401,E401

try:
    import cadkit  # noqa: F401
except ImportError:                                             # pragma: no cover
    _home = os.environ.get("CADKIT_HOME")
    if _home:
        sys.path.insert(0, os.path.abspath(_home))

from cadkit.com import robust                                   # noqa: E402,F401
