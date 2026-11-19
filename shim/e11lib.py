"""COMPAT SHIM. The kernel now lives in `cadkit`; this file only re-exports it.

Drop this over `_claude/scripts/e11lib.py` after `pip install -e <autoCADMCP>`. None of the
469 scripts that import it needs editing: they do `from e11lib import *` and keep working.

Why the odd shape:

* `import os, sys, time, json` stays at the top because `from e11lib import *` leaked those
  names and some scripts rely on it.
* `JOB` is derived HERE, not in cadkit. This file genuinely does sit two levels inside the
  job (scripts -> _claude -> job), so deriving it from `__file__` is correct here and wrong
  in an installed package -- which is the whole of invariant 7.
* `SCRATCH` stays the scripts folder. 59 scripts read each other's output from it.
* `E11` and any other job-specific table belong here, not in cadkit.
* `py -3.12 script.py`, never `python -I`: `-I` implies `-P`, which drops the script's own
  directory from sys.path, and then `import e11lib` fails (PLAYBOOK 1).
"""
import os, sys, time, json                                      # noqa: F401,E401
import pythoncom, win32com.client                               # noqa: F401,E401
from win32com.client import VARIANT                             # noqa: F401

sys.stdout.reconfigure(encoding="utf-8")

SCRATCH = os.path.dirname(os.path.abspath(__file__))
JOB = os.path.dirname(os.path.dirname(SCRATCH))                 # scripts -> _claude -> job

try:
    import cadkit.compat as _compat
except ImportError as _ex:                                      # pragma: no cover
    _home = os.environ.get("CADKIT_HOME")
    if not _home:
        raise ImportError(
            "cadkit is not importable and CADKIT_HOME is not set. Run\n"
            "    py -3.12 -m pip install -e <path to autoCADMCP>\n"
            "or set CADKIT_HOME to the checkout. Original error: %s" % _ex) from None
    sys.path.insert(0, os.path.abspath(_home))
    import cadkit.compat as _compat

_compat.bind(job=JOB, scratch=SCRATCH)

from cadkit.compat import (                                     # noqa: E402
    acad, pt, retry, robust, get_doc, find_doc,
    layout_viewports, real_viewports, plotted_layouts, walk_block, regen,
    snapshot, diff_snap,
)

# ---- job-specific, and deliberately NOT in cadkit --------------------------
E11 = {1: os.path.join(JOB, "2047", "18-Ajit E1.1 - Electrical Plan - Lot 1.dwg"),
       2: os.path.join(JOB, "2071", "18-Ajit E1.1 - Electrical Plan - Lot 2.dwg")}
