r"""The render tool hands back a picture, not a filename. CHARTER section 3.

"Confirm on a render" is the first of the four habits this server exists to enforce, and a
path is not a confirmation: a model cannot look at `C:\...\render_1763.png`. So `cad_render`
returns two content blocks -- the payload, then the image -- and the SDK is told so by the
return annotation:

    `_returns_content(list[dict | Image])` is True, so the SDK publishes no output schema and
    unrolls the list into blocks. A bare `-> dict` also publishes no schema, so it would work
    today by luck -- but `-> dict[str, Any]` publishes one, and validating a list against it
    fails. The annotation is what makes that tightening impossible to do by accident.

Everything here runs without AutoCAD: the payloads are the shapes `cadmcp.server` really
produces, including its refusals, which are payloads too and must not crash the adapter.
"""
from __future__ import annotations

import asyncio
import base64

import pytest

from PIL import Image as PILImage

from cadmcp import __main__ as entry


@pytest.fixture
def png(tmp_path):
    path = str(tmp_path / "att.png")
    PILImage.new("L", (8, 6), color=255).save(path)
    return path


def _render(monkeypatch, payload) -> list:
    """Drive the real tool wrapper with a stubbed body."""
    monkeypatch.setattr(entry.srv, "cad_render", lambda session, **kw: payload)
    monkeypatch.setattr(entry, "session", lambda: object())
    return asyncio.run(entry.cad_render())


def test_the_payload_comes_first_and_the_image_second(monkeypatch, png):
    blocks = _render(monkeypatch, {"ok": True, "png": "full.png",
                                   "attach": {"png": png, "attachable": True}})

    assert len(blocks) == 2
    assert blocks[0]["ok"] is True, "block 0 stays the payload every other tool returns"
    content = blocks[1].to_image_content()
    assert content.type == "image"
    assert content.mime_type == "image/png"
    assert base64.b64decode(content.data)[:8] == b"\x89PNG\r\n\x1a\n"


def test_a_refusal_is_one_block_and_not_a_crash(monkeypatch):
    """`envelope` turns a refusal into a payload with no `attach` key at all."""
    blocks = _render(monkeypatch, {"ok": False, "refused": "no plotted layouts",
                                   "fix": "open a sheet"})

    assert len(blocks) == 1
    assert blocks[0]["refused"] == "no plotted layouts"


def test_an_oversized_render_sends_no_image(monkeypatch, png):
    blocks = _render(monkeypatch, {"ok": True,
                                   "attach": {"png": png, "attachable": False,
                                              "why": "over the attach cap"}})
    assert len(blocks) == 1


def test_a_vanished_file_is_logged_not_raised(monkeypatch, tmp_path):
    """The plot is slow and asynchronous; a missing file must not lose the payload."""
    blocks = _render(monkeypatch, {"ok": True,
                                  "attach": {"png": str(tmp_path / "gone.png"),
                                             "attachable": True}})
    assert len(blocks) == 1


def test_the_return_annotation_still_declares_content_blocks():
    """The whole mechanism rests on this, and nothing else would notice it changing."""
    from mcp.server.mcpserver.utilities.func_metadata import _returns_content

    import typing

    #: `from __future__ import annotations` makes these strings, so resolve them the way the
    #: SDK does -- which also proves `Image` is reachable from the module's namespace.
    hints = typing.get_type_hints(entry.cad_render)["return"]
    assert _returns_content(hints), (
        "cad_render's return annotation no longer names Image, so the SDK will publish an "
        "output schema and JSON-dump the picture instead of sending it")


def test_no_other_tool_claims_to_return_content():
    """Only the render and the compare return blocks. A stray `Image` in another tool's return
    annotation would turn its payload into a content block and drop any schema it publishes."""
    from mcp.server.mcpserver.utilities.func_metadata import _returns_content

    import typing

    for fn in entry.TOOL_FUNCS:
        if fn in (entry.cad_render, entry.cad_compare):
            assert _returns_content(typing.get_type_hints(fn)["return"]), fn.__name__
            continue
        assert not _returns_content(typing.get_type_hints(fn)["return"]), fn.__name__
