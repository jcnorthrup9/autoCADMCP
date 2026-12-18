# autocad-legacy

The original minimal AutoCAD MCP server (built 2026-12-03 on loxly). It is kept on purpose
alongside `cadmcp`, because it does what `cadmcp` deliberately does not: drive the **live**
AutoCAD GUI directly.

| Tool | Does |
|---|---|
| `eval_lisp(code)` | Runs AutoLISP in the active drawing and returns the last form's value |
| `load_lisp_file(path)` | Evaluates a `.lsp` file's contents (no SECURELOAD prompt) |
| `send_command(text)` | Types raw input at the command line |
| `screenshot(path)` | Captures the AutoCAD window |
| `status()` | Active drawing name, and whether a command is running |

Use it to develop and test your own LISP routines, and for job helpers such as Casa Ridge's
`casa-helpers.lsp`. For drafting on real sheets (plan/modify/undo, verified renders, compare),
use `cadmcp`.

**Caution:** it always targets `ActiveDocument`. Don't run `pytest -m live` (which opens a
scratch drawing) while a session is driving AutoCAD through this server.

## Register (runs from this repo's own .venv; it only needs `mcp` and `pywin32`)

    claude mcp add -s user autocad-legacy <repo>\.venv\Scripts\python.exe <repo>\legacy\autocad_legacy_server.py
