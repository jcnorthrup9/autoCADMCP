"""cadkit -- the reusable kernel extracted from a job folder's 469 AutoCAD scripts.

788 lines were carrying all 469. This is those lines, with the job-specific tables removed,
the conventions moved into one config module, and the guarantees from MCP_DESIGN.md §4 made
structural rather than remembered.

Nothing here saves a drawing (invariant 8) and nothing here writes to stdout, because stdout
is the MCP transport. See `cadkit.log`.
"""
from __future__ import annotations

__version__ = "0.1.0"

from .config import Config, load as load_config
from .log import get_logger
from .paths import PathError, Paths, resolve_job, same_file
from .results import Refused, Result

__all__ = [
    "__version__",
    "Config", "load_config",
    "Paths", "PathError", "resolve_job", "same_file",
    "Result", "Refused",
    "get_logger",
]
