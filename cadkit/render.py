"""Plot a layout and PROVE what came back. MCP_DESIGN invariant 3.

Two scars, and this module exists to make both impossible.

**The page size.** `render.py` answered `-PLOT`'s paper-size prompt with `""`, meaning "accept
the default". After the 2026-11-12 OS reinstall the DWG-To-PDF default became Letter, so every
full-sheet render came back 11x8.5 with the plan missing. The plot *succeeded*. The PNG
*appeared*. It was wrong for days. The source now names the layout's own `CanonicalMediaName`
explicitly, which fixes the request -- but **nothing checks the reply.** `assert_page_size` is
the six lines that would have saved those days, and `plot_to_pdf` will not return without it.

**The stale file.** A render guard checked that `bandchk.png` *existed*, so once plotting
started failing it measured the previous run's picture. Three different bands returned
byte-identical ink before anyone noticed (PLAYBOOK 41). The source deletes its PDF first but
takes the PNG name from its caller and never clears it. Here every output filename is unique
per call, so there is no previous run to measure.

Nothing in this module plots to a plotter, and nothing saves the drawing (invariant 8).
"""
from __future__ import annotations

import os
import time
from typing import Any

from .config import Config
from .log import get_logger
from .results import Refused

log = get_logger(__name__)
_DEFAULT = Config()

#: A plotted sheet's size must match config to within this, in inches. PDF points are
#: 1/72 inch and AutoCAD's media sizes are exact, so the slack is for rounding only.
SIZE_TOL = 0.02

#: Longest edge, in pixels, of the copy handed to a model. A 36x24 sheet at `dpi_full` is
#: 2160x1440; a vision model downsamples anything much over this anyway, so shipping the full
#: raster costs bytes and buys no detail. The file on disk stays full size.
ATTACH_MAX_PX = 1400

#: Above this many bytes the copy is reported but NOT handed over. A render that came back
#: enormous is a result worth seeing, not a reason to wedge the client's context.
ATTACH_MAX_BYTES = 4 * 1024 * 1024


class PageSizeWrong(Refused):
    """The plot succeeded and produced the wrong paper. Invariant 3."""


def unique_name(stem: str, ext: str) -> str:
    """A filename no previous run can own."""
    return f"{stem}_{int(time.time() * 1000)}.{ext.lstrip('.')}"


# ------------------------------------------------------------------ measuring
def page_size_in(pdf_path: str) -> tuple[float, float]:
    """The first page's size in inches."""
    import pymupdf

    with pymupdf.open(pdf_path) as doc:
        if doc.page_count < 1:
            raise Refused(f"{pdf_path} has no pages")
        r = doc[0].rect
    return (r.width / 72.0, r.height / 72.0)


def assert_page_size(pdf_path: str, cfg: Config | None = None,
                     tol: float = SIZE_TOL) -> tuple[float, float]:
    """Raise unless the plot came back on the expected paper. Either orientation passes."""
    cfg = cfg or _DEFAULT
    got_w, got_h = page_size_in(pdf_path)
    want = (cfg.sheet_w, cfg.sheet_h)
    for w, h in (want, (want[1], want[0])):
        if abs(got_w - w) <= tol and abs(got_h - h) <= tol:
            return (got_w, got_h)
    raise PageSizeWrong(
        f"plot came back {got_w:.2f} x {got_h:.2f} in, expected "
        f"{want[0]:.2f} x {want[1]:.2f}. The plot SUCCEEDED and the file EXISTS; the paper is "
        f"wrong. Check the layout's media and that -PLOT was given it explicitly.",
        pdf=pdf_path, got=(got_w, got_h), want=want)


def rasterize(pdf_path: str, png_path: str, dpi: int = 60,
              crop: tuple | list | None = None) -> str:
    """PDF to PNG, optionally cropping a sheet-inch window. In-process.

    The source shells out to a second interpreter because pymupdf lived only under 3.11; that
    path is exactly what the OS reinstall broke. pymupdf is importable here, so there is no
    subprocess and no interpreter path to go stale.

    `crop` is `(x0, y0, x1, y1)` in sheet inches from the bottom-left, as the source uses.
    """
    import pymupdf

    with pymupdf.open(pdf_path) as doc:
        page = doc[0]
        clip = None
        if crop:
            x0, y0, x1, y1 = (float(v) for v in crop)
            height = page.rect.height
            #: PDF y runs down from the top; sheet inches run up from the bottom.
            clip = pymupdf.Rect(x0 * 72, height - y1 * 72, x1 * 72, height - y0 * 72)
        page.get_pixmap(dpi=int(dpi), clip=clip).save(png_path)
    return png_path


def ink_fraction(png_path: str, threshold: int = 200) -> dict:
    """What fraction of a PNG is ink. From `band_clear.py`.

    PLAYBOOK 20: to find blank space, count ink -- never bounding boxes. A bounding box lies
    in both directions here: a dimension's box spans its extension lines, a beam tag's box is
    its leader, and a paper-space box is blind to whatever shows through a viewport.
    """
    from PIL import Image

    with Image.open(png_path) as im:
        grey = im.convert("L")
        pixels = grey.width * grey.height
        #: A 256-bin histogram, not a per-pixel loop: same answer, and it does not walk
        #: millions of Python objects for a full-sheet render.
        dark = sum(grey.histogram()[:max(0, min(256, threshold))])
    return {"png": png_path, "pixels": pixels, "dark": dark,
            "ink_pct": (100.0 * dark / pixels) if pixels else 0.0}


def is_greyscale(im: Any) -> bool:
    """Does this image use colour at all? Exact, not a guess.

    `getbbox()` on a channel difference is None only when every pixel is identical, so this
    answers the question outright rather than sampling. Cheap at attachment size.
    """
    from PIL import Image, ImageChops

    if im.mode in ("L", "1", "LA"):
        return True
    if im.mode not in ("RGB", "RGBA", "P"):
        return False
    r, g, b = im.convert("RGB").split()
    return (ImageChops.difference(r, g).getbbox() is None
            and ImageChops.difference(g, b).getbbox() is None)


def attachment(png_path: str, out_path: str, max_px: int = ATTACH_MAX_PX,
               max_bytes: int = ATTACH_MAX_BYTES) -> dict:
    """A copy of a render small enough to hand to a model, and the numbers that justify it.

    **A separate file, always.** `ink_fraction` counts dark pixels, and resampling moves ink:
    a hairline at 60 dpi can average away to nothing at a smaller size, which would make a
    busy band read as clear -- the exact failure PLAYBOOK 20 and 41 are about. So the measured
    PNG is never resized in place, and this copy is never what gets measured.

    **Greyscale, when the render has no colour in it.** Measured on a real ARCH D sheet, a
    naive downscale to 1400px came back *larger than the full-resolution original* -- 351 KB
    against 328 KB, at 42% of the pixels. A plot through `DWG To PDF` with `acad.ctb` is black
    on white, which PNG stores as long identical runs; LANCZOS replaces every crisp edge with
    a band of unique anti-aliased greys and destroys that. Dropping the two redundant channels
    takes the same image to 46% of the original. `is_greyscale` decides exactly rather than
    assuming, so a plot style that really does keep colour keeps it.

    `attachable` is False, with a `why`, when the copy is still too large to send. Callers
    report the dict either way: the path is good even when the bytes are not.
    """
    from PIL import Image

    source_bytes = os.path.getsize(png_path)
    with Image.open(png_path) as im:
        source_px = [im.width, im.height]
        longest = max(source_px)
        if longest <= max_px:
            scale = 1.0
            copy = im.copy()
        else:
            scale = max_px / float(longest)
            copy = im.resize(
                (max(1, round(im.width * scale)), max(1, round(im.height * scale))),
                Image.LANCZOS)
        grey = is_greyscale(im)

    if grey and copy.mode != "L":
        copy = copy.convert("L")
    copy.save(out_path, optimize=True)
    copy.close()

    n_bytes = os.path.getsize(out_path)
    with Image.open(out_path) as im:
        px = [im.width, im.height]
        mode = im.mode
    out = {"png": out_path, "px": px, "source_px": source_px, "scale": round(scale, 4),
           "bytes": n_bytes, "source_bytes": source_bytes, "mode": mode,
           "max_bytes": max_bytes, "attachable": n_bytes <= max_bytes}
    if not out["attachable"]:
        out["why"] = (f"{n_bytes} bytes is over the {max_bytes}-byte attach cap, so the image "
                      f"is NOT inline. The PNG on disk is correct -- open {png_path} directly, "
                      f"or re-render a paper_window instead of the whole sheet.")
    return out


def is_clear(png_path: str, max_ink_pct: float = 0.05) -> dict:
    """Is this window free? The only trustworthy answer is a picture of it."""
    out = ink_fraction(png_path)
    out["clear"] = out["ink_pct"] <= max_ink_pct
    out["threshold_pct"] = max_ink_pct
    return out


# ------------------------------------------------------------------ plotting
def _plot_program(layout_name: str, media: str, offset: str, pdf_path: str) -> str:
    """The `-PLOT` prompt sequence, from `render.py`.

    `BACKGROUNDPLOT` is saved and restored: a background plot returns before the file exists,
    which would defeat the poll loop. Nothing is written to the page setup either way -- the
    `_N` near the end answers "save changes to page setup?".
    """
    from .lisp import lisp_path

    return (
        '(progn (setq _bg (getvar "BACKGROUNDPLOT")) (setvar "BACKGROUNDPLOT" 0) '
        f'(command "_.-PLOT" "_Y" "{layout_name}" "" "{media}" "" "_L" "_N" "_L" "1:1" '
        f'"{offset}" "_Y" "" "" "" "" "" "{lisp_path(pdf_path)}" "_N" "_Y") '
        '(while (> (getvar "CMDACTIVE") 0) (command)) '
        "(setvar \"BACKGROUNDPLOT\" _bg) (princ))"
    )


def resolve_layout(doc: Any, name: str | None = None, cfg: Config | None = None) -> Any:
    """Activate and return a plotted layout. Refuses rather than taking `[0]`."""
    from .com import plotted_layouts, retry

    cfg = cfg or _DEFAULT
    retry(lambda: doc.Activate())
    candidates = plotted_layouts(doc, cfg)
    if name:
        match = [l for l in candidates if l.Name == name]
        if not match:
            raise Refused(
                f"no plotted layout named {name!r}; have "
                f"{[l.Name for l in candidates]}", layout=name)
        lay = match[0]
    else:
        if not candidates:
            raise Refused("this drawing has no plotted layouts")
        if len(candidates) > 1:
            #: PLAYBOOK 23: a layout's name is not the sheet's name. Picking silently is how
            #: the wrong sheet gets measured, so say which one and why.
            log.warning("no layout given; using %r of %s", candidates[0].Name,
                        [l.Name for l in candidates])
        lay = candidates[0]
    #: Setting ActiveLayout can reject while AutoCAD is mid-command.
    retry(lambda: setattr(doc, "ActiveLayout", lay))
    return lay


def plot_to_pdf(doc: Any, out_dir: str, layout: str | None = None,
                media: str | None = None, cfg: Config | None = None,
                stem: str = "render") -> dict:
    """Plot one layout to a unique PDF and assert its page size before returning."""
    from .lisp import send

    cfg = cfg or _DEFAULT
    lay = resolve_layout(doc, layout, cfg)
    #: Name the layout's OWN media explicitly. "" means "accept the default", and the default
    #: is whatever the OS last decided -- which is how every sheet came back Letter.
    use_media = media or lay.CanonicalMediaName.replace("_", " ")
    os.makedirs(out_dir, exist_ok=True)
    pdf = os.path.join(out_dir, unique_name(stem, "pdf"))

    send(doc, _plot_program(lay.Name, use_media, cfg.plot_offset, pdf))

    deadline = time.time() + cfg.plot_timeout
    while time.time() < deadline:
        if os.path.exists(pdf) and os.path.getsize(pdf) > 0:
            time.sleep(1.0)  # let the writer finish
            break
        time.sleep(0.5)
    else:
        raise Refused(
            f"-PLOT produced no file within {cfg.plot_timeout:.0f}s. This is a failed plot, "
            "not an empty sheet.", layout=lay.Name, media=use_media)

    size = assert_page_size(pdf, cfg)
    return {"pdf": pdf, "layout": lay.Name, "media": use_media,
            "page_size_in": [round(size[0], 3), round(size[1], 3)], "asserted": True}


def resolve_model_window(doc: Any, model_window: tuple | list,
                         layout: str | None = None, scratch: str | None = None) -> dict:
    """A model-space window as the sheet-inch window to crop, and the viewport it came through.

    This is the harvesting half of `cadkit.viewport`: the geometry a crop needs is not on the
    COM object (PLAYBOOK 5b), so it comes from an AutoLISP `entget` pass over every viewport
    in the drawing. `cadkit.lisp` writes a sentinel, so a harvest cut short is a refusal
    rather than a viewport that looks believable.

    Returns the `paper_window`, the `layout` it is on -- which the caller must plot, because a
    paper window means nothing on the wrong sheet -- and `through`, naming the viewport, so a
    crop that came out wrong can be traced to the view it was taken through.
    """
    from .state import harvest_dxf

    rows = harvest_dxf(doc, scratch=scratch).get("VP", [])
    return map_model_window(rows, model_window, layout)


def map_model_window(rows: list, model_window: tuple | list,
                     layout: str | None = None) -> dict:
    """`resolve_model_window` from harvested viewport rows, whichever backend harvested them."""
    from . import viewport as vp

    if not rows:
        raise Refused(
            "the viewport harvest came back empty, so there is nothing to map model "
            "coordinates through. This is a failed harvest, not a drawing without viewports.",
            model_window=list(model_window))
    view = vp.pick(vp.views(rows), model_window, layout=layout)
    return {"paper_window": view.paper_window(model_window),
            "layout": view.layout,
            "model_window": list(vp.normalise(model_window)),
            "through": {"handle": view.handle, "layout": view.layout,
                        "scale": view.scale, "describes": view.describe(),
                        "model_bounds": [round(b, 4) for b in view.model_bounds]},
            "viewports_harvested": len(rows)}


def render(doc: Any, out_dir: str, layout: str | None = None,
           paper_window: tuple | list | None = None, dpi: int | None = None,
           media: str | None = None, measure_ink: bool = False,
           cfg: Config | None = None, stem: str = "render",
           attach: bool = False, model_window: tuple | list | None = None) -> dict:
    """Plot, assert the paper, rasterize to a unique PNG, optionally measure the ink.

    `attach=True` also writes the send-sized copy described by `attachment`, under
    `out["attach"]`. The ink is measured on the full raster first, never on the copy.

    `model_window` crops by MODEL coordinates, through the viewport that shows them, and
    picks the layout itself -- a paper window derived from one sheet's viewport is meaningless
    on another, so letting a caller name both and disagree would be a bug.
    """
    cfg = cfg or _DEFAULT
    mapped: dict | None = None
    if model_window is not None:
        if paper_window is not None:
            raise Refused(
                "pass model_window or paper_window, not both: they are two different "
                "coordinate systems and nothing can reconcile them for you.",
                model_window=list(model_window), paper_window=list(paper_window))
        mapped = resolve_model_window(doc, model_window, layout=layout, scratch=out_dir)
        paper_window = mapped["paper_window"]
        #: The covering viewport decides the sheet. Plotting any other one would crop the
        #: right inches of the wrong drawing, which is PLAYBOOK 23 with extra steps.
        layout = mapped["layout"]

    out = plot_to_pdf(doc, out_dir, layout=layout, media=media, cfg=cfg, stem=stem)
    return finish(out, out_dir, paper_window=paper_window, mapped=mapped, dpi=dpi,
                  measure_ink=measure_ink, attach=attach, cfg=cfg, stem=stem)


def pdf_fonts(pdf_path: str) -> list[str]:
    """The font names a PDF embeds or references, as its Properties -> Fonts lists them.

    Office Standards section 2, step 2. SHX text is plotted as strokes, not as a font, so an
    SHX substitution does not show here; the console log (`headless.font_problems`) is what
    catches that.
    """
    import pymupdf
    names: set = set()
    with pymupdf.open(pdf_path) as doc:
        for page in doc:
            for f in page.get_fonts(full=False):
                if f[3]:
                    names.add(f[3].split("+", 1)[-1])
    return sorted(names)


def finish(out: dict, out_dir: str, *, paper_window=None, mapped: dict | None = None,
           dpi: int | None = None, measure_ink: bool = False, attach: bool = False,
           cfg: Config | None = None, stem: str = "render") -> dict:
    """Everything after a page-size-asserted PDF: rasterize, crop, ink, the send-sized copy."""
    cfg = cfg or _DEFAULT
    use_dpi = int(dpi or (cfg.dpi_crop if paper_window else cfg.dpi_full))
    png = os.path.join(out_dir, unique_name(stem, "png"))
    rasterize(out["pdf"], png, dpi=use_dpi, crop=paper_window)
    out.update({"png": png, "dpi": use_dpi,
                "paper_window": list(paper_window) if paper_window else None})
    if mapped is not None:
        out["model_window"] = mapped["model_window"]
        out["through"] = mapped["through"]
        out["viewports_harvested"] = mapped["viewports_harvested"]
    try:
        out["pdf_fonts"] = pdf_fonts(out["pdf"])
    except Exception as ex:  # pragma: no cover - a PDF pymupdf just rasterized
        out["pdf_fonts_error"] = str(ex)[:120]
    if measure_ink:
        out.update(is_clear(png))
    if attach:
        out["attach"] = attachment(
            png, os.path.join(out_dir, unique_name(f"{stem}_attach", "png")),
            max_px=cfg.attach_max_px, max_bytes=cfg.attach_max_bytes)
    return out
