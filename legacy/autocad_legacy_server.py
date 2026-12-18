"""Minimal AutoCAD MCP server: drives the running AutoCAD over COM.

Tools:
  eval_lisp(code)      run AutoLISP, return the value of the last form
  send_command(text)   type raw input at the command line (commands, points, Enter)
  load_lisp_file(path) evaluate a .lsp file's contents (no SECURELOAD prompt)
  status()             drawing name, whether a command is active

Code is sent through SendCommand as one line (comments stripped), so
nothing is loaded from disk and no trusted-path change is needed.
Results come back through a temp file written by the wrapper.
"""
import os
import tempfile
import time
import uuid

import pythoncom
import win32com.client
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("autocad")
OUT_DIR = os.path.join(tempfile.gettempdir(), "autocad-mcp")
os.makedirs(OUT_DIR, exist_ok=True)


def _doc():
    pythoncom.CoInitialize()
    return win32com.client.GetActiveObject("AutoCAD.Application").ActiveDocument


def _retry(fn, tries=50):
    # AutoCAD rejects COM calls while busy (RPC_E_CALL_REJECTED); wait it out.
    for i in range(tries):
        try:
            return fn()
        except pythoncom.com_error as e:
            if e.hresult in (-2147418111, -2147417846) and i < tries - 1:
                time.sleep(0.1)
                continue
            raise


def _one_line(src: str) -> str:
    """Strip ; and ;| |; comments, collapse whitespace outside strings."""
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
    return "".join(out).strip()


# The AutoCAD command line truncates long input (~2,000 chars). A truncated
# expression has unbalanced parens, so AutoCAD waits at a "(_>" prompt and
# every later request queues behind it. Keep each SendCommand well under that.
MAX_LINE = 1300  # code per chunk; the wrapper adds ~400 chars


def _forms(src: str) -> list:
    """Split one-lined AutoLISP into its top-level forms."""
    forms, depth, start, i, n = [], 0, None, 0, len(src)
    while i < n:
        c = src[i]
        if c == '"':
            if start is None:
                start = i
            j = i + 1
            while j < n and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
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
            if depth == 0:
                forms.append(src[start:i + 1])
                start = None
        elif c == " " and depth == 0 and start is not None:
            forms.append(src[start:i])
            start = None
        elif c not in " " and start is None:
            start = i
        i += 1
    if depth != 0:
        raise ValueError("unbalanced parentheses in code")
    if start is not None:
        forms.append(src[start:])
    return forms


def _chunks(forms: list) -> list:
    chunks, cur = [], ""
    for f in forms:
        if len(f) > MAX_LINE:
            raise ValueError(
                "one top-level form is %d chars (limit %d); split it into smaller defuns"
                % (len(f), MAX_LINE))
        if cur and len(cur) + 1 + len(f) > MAX_LINE:
            chunks.append(cur)
            cur = f
        else:
            cur = (cur + " " + f) if cur else f
    if cur:
        chunks.append(cur)
    return chunks


def _run_lisp(code: str, timeout: float) -> str:
    doc = _doc()
    if _retry(lambda: doc.GetVariable("CMDACTIVE")):
        return "AutoCAD is busy in a command; finish it or use send_command first."
    try:
        chunks = _chunks(_forms(_one_line(code)))
    except ValueError as e:
        return "ERROR (not sent): %s" % e
    if not chunks:
        return "ERROR (not sent): no code"
    path = os.path.join(OUT_DIR, uuid.uuid4().hex + ".txt").replace("\\", "/")
    # Earlier chunks run first; the first error is kept in mcp:e and later
    # chunks are skipped, so the result file reports it.
    _retry(lambda: doc.SendCommand("(vl-load-com) (setq mcp:e nil) "))
    for ch in chunks[:-1]:
        pre = ("(if (not mcp:e) (progn (setq mcp:r (vl-catch-all-apply (function (lambda () "
               + ch + ")))) (if (vl-catch-all-error-p mcp:r) (setq mcp:e mcp:r)))) (princ)\n")
        _retry(lambda: doc.SendCommand(pre))
    wrapper = (
        "(progn (setq mcp:r (if mcp:e mcp:e (vl-catch-all-apply (function (lambda () "
        + chunks[-1]
        + "))))) (setq mcp:f (open \"" + path + "\" \"w\"))"
        " (if (vl-catch-all-error-p mcp:r)"
        " (write-line (strcat \"ERROR: \" (vl-catch-all-error-message mcp:r)) mcp:f)"
        " (write-line (vl-prin1-to-string mcp:r) mcp:f))"
        " (close mcp:f) (princ))\n"
    )
    _retry(lambda: doc.SendCommand(wrapper))
    end = time.time() + timeout
    while time.time() < end:
        if os.path.exists(path):
            time.sleep(0.05)
            with open(path, encoding="mbcs", errors="replace") as f:
                txt = f.read().strip()
            os.remove(path)
            return txt
        time.sleep(0.1)
    return ("No result within %ss: the code may be waiting for user input "
            "(getpoint, ssget...) - answer with send_command." % timeout)


@mcp.tool()
def eval_lisp(code: str, timeout: float = 20) -> str:
    """Evaluate AutoLISP in the active drawing; returns the last form's value
    (prin1 format) or 'ERROR: ...'. Multiple forms allowed; comments ok.
    Do not call interactive functions here; drive those with send_command."""
    return _run_lisp(code, timeout)


@mcp.tool()
def load_lisp_file(path: str, timeout: float = 30) -> str:
    """Evaluate a .lsp file's contents in the active drawing (like LOAD,
    without the SECURELOAD prompt)."""
    with open(path, encoding="utf-8", errors="replace") as f:
        return _run_lisp(f.read() + " T", timeout)


@mcp.tool()
def send_command(text: str) -> str:
    """Type raw text at the AutoCAD command line, as if from the keyboard.
    Use '\\n' (or a space) for Enter, e.g. 'SC1\\n' then '100,200\\n'.
    Returns immediately; check results with eval_lisp afterwards."""
    doc = _doc()
    _retry(lambda: doc.SendCommand(text))
    time.sleep(0.3)
    return "sent; command active: %s" % bool(_retry(lambda: doc.GetVariable("CMDACTIVE")))


@mcp.tool()
def screenshot(path: str = "") -> str:
    """Capture the AutoCAD main window to a PNG and return its path
    (read it with the Read tool to see it). Captures what is on screen,
    so AutoCAD must not be covered or minimised."""
    import win32gui
    from PIL import ImageGrab
    hwnd = _doc().Application.HWND
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    path = path or os.path.join(OUT_DIR, "acad_%d.png" % int(time.time()))
    ImageGrab.grab(bbox=(l, t, r, b), all_screens=True).save(path)
    return path


@mcp.tool()
def status() -> str:
    """Active drawing, AutoCAD version, and whether a command is running."""
    doc = _doc()
    app = doc.Application
    return "AutoCAD %s | %s | CMDACTIVE=%s | CMDNAMES=%s" % (
        app.Version, doc.Name,
        _retry(lambda: doc.GetVariable("CMDACTIVE")),
        _retry(lambda: doc.GetVariable("CMDNAMES")))


if __name__ == "__main__":
    mcp.run()
