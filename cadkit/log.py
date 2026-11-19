"""Logging, to stderr, always.

This module exists because of a hazard the charter never mentions: **stdout is the MCP
transport.** A single stray `print()` inside a tool corrupts the JSON-RPC stream, and the
failure does not look like a bad line -- it looks like a dead server.

The library this is extracted from prints everywhere. Counted over the 469 scripts:

    print(                461 files
    sys.stdout.reconfigure  116 files
    import logging            0 files

and several of the functions being promoted into `cadkit` print from inside themselves --
`rt.robust` announces each restart, `sheetsafe` prints its table, `fp_undo` and `print_set`
narrate. Those scripts are right to print; they are CLIs. The library must not.

So: `cadkit` and `cadmcp` log here, to stderr, and `tests/test_no_stdout.py` enforces that by
AST scan over the package. The job-side shims and `cadkit.cli` are the documented exceptions --
their stdout is a human's terminal, and keeping it byte-identical is what lets the 469 scripts
go on working unchanged.
"""
from __future__ import annotations

import logging
import os
import sys

_CONFIGURED = False
ENV_LEVEL = "CADKIT_LOG"


def _configure() -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return
    handler = logging.StreamHandler(stream=sys.stderr)
    handler.setFormatter(logging.Formatter(
        fmt="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S"))
    root = logging.getLogger("cadkit")
    root.handlers[:] = [handler]
    root.setLevel(_level())
    #: Do not let records climb to the root logger, which may have a stdout handler
    #: installed by something else in the process. That is the whole hazard.
    root.propagate = False
    _CONFIGURED = True


def _level() -> int:
    raw = (os.environ.get(ENV_LEVEL) or "INFO").strip().upper()
    return getattr(logging, raw, logging.INFO) if raw.isalpha() else logging.INFO


def get_logger(name: str) -> logging.Logger:
    """A logger under the `cadkit` tree, guaranteed never to write to stdout."""
    _configure()
    if not name.startswith("cadkit"):
        name = "cadkit." + name.rsplit(".", 1)[-1]
    return logging.getLogger(name)
