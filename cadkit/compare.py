"""Compare two sheet PDFs: red = removed, blue = added, gray = unchanged, changes numbered.

Ported from `docs/headless/seed/overlay.py`, the tool that reviewed the Awad A3.1 revisions
(11 regions, every one a real edit; CS and A2.1, which xref the same plan, at 0).

**A 0 here is a claim, so it has to be earned** (the invariant-6 analogue). "No regions"
is also what two blank pages give, and what a file compared with itself gives, and what a
threshold set too high gives. So every result carries the numbers a 0 rests on: the ink on
each page, the changed pixels in total and how many of them were discarded as specks, and a
flag when the comparison could not have found anything (a blank page, the same file twice,
byte-identical files).

Coordinates follow `cad_render`: sheet inches from the BOTTOM-LEFT, and each region's
`paper_window` can be handed straight back as `paper_window=` to look closer.

Nothing here touches a drawing; it reads two PDFs and writes into `out_dir`.
"""
from __future__ import annotations

import base64
import io
import json
import math
import os
from collections import deque

from .config import Config
from .render import SIZE_TOL, attachment, page_size_in, unique_name
from .results import Refused

#: Region grid cell, in sheet inches. Changed pixels are counted per cell.
CELL_IN = 0.08
#: Cells of dilation used to merge nearby changes into one region.
GROW = 3
#: Grey-level difference that counts as a changed pixel.
DIFF = 60
#: A region with fewer changed pixels than this is rendering noise, and is discarded --
#: and counted, so a 0 says what it threw away.
MIN_PX = 12
#: Below this percentage of dark pixels a page is called blank.
BLANK_INK_PCT = 0.05
#: Default resolution: the seed's. Regions, overlay and viewer all use it.
DPI = 200

REMOVED = (215, 25, 25)
ADDED = (0, 95, 235)
BOX = (240, 140, 0)
#: Package data, read through importlib.resources: a path built from __file__ is invariant
#: 7's bug (tests/test_paths.py).
TEMPLATE = "compare_template.html"
#: pdf.js, vendored and inlined into every viewer so its in-browser compare works offline.
PDFJS_DIR = "vendor/pdfjs"
PDFJS_VERSION = "4.10.38"


# ------------------------------------------------------------------ rasters
def gray(pdf: str, dpi: int, paper_window=None):
    """Page 1 as a uint8 greyscale array, optionally clipped to a sheet-inch window."""
    import numpy as np
    import pymupdf

    with pymupdf.open(pdf) as doc:
        page = doc[0]
        clip = None
        if paper_window:
            x0, y0, x1, y1 = (float(v) for v in paper_window)
            h = page.rect.height
            clip = pymupdf.Rect(x0 * 72, h - y1 * 72, x1 * 72, h - y0 * 72)
        pix = page.get_pixmap(dpi=int(dpi), colorspace=pymupdf.csGRAY, alpha=False, clip=clip)
        return (np.frombuffer(pix.samples, np.uint8)
                .reshape(pix.height, pix.stride)[:, :pix.width].copy())


def ink_pct(a) -> float:
    return round(100.0 * float((a < 128).mean()), 4)


def _dilate(mask, n: int):
    d = mask.copy()
    for _ in range(n):
        e = d.copy()
        e[1:] |= d[:-1]
        e[:-1] |= d[1:]
        e[:, 1:] |= d[:, :-1]
        e[:, :-1] |= d[:, 1:]
        d = e
    return d


# ------------------------------------------------------------------ regions
def regions(diff, removed, dpi: int) -> tuple[list[dict], dict]:
    """Changed pixels grouped into regions, in reading order (3-inch bands, then left to right).

    Returns the regions (pixel boxes, top-left origin) and the noise discarded: how many
    candidate groups fell under `MIN_PX`, and how many pixels they held.
    """
    import numpy as np

    c = max(1, int(round(CELL_IN * dpi)))
    H, W = diff.shape
    h, w = -(-H // c), -(-W // c)

    def cells(m):
        pad = np.zeros((h * c, w * c), bool)
        pad[:H, :W] = m
        return pad.reshape(h, c, w, c).sum(axis=(1, 3))

    cnt, rcnt = cells(diff), cells(removed)
    g = cnt > 0
    d = _dilate(g, GROW)
    lab = np.zeros((h, w), np.int32)
    out: list[dict] = []
    noise = {"groups": 0, "px": 0}
    n = 0
    for y0, x0 in zip(*np.nonzero(d)):
        if lab[y0, x0]:
            continue
        n += 1
        lab[y0, x0] = n
        q = deque([(y0, x0)])
        real = []
        while q:
            y, x = q.popleft()
            if g[y, x]:
                real.append((y, x))
            for yy, xx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= yy < h and 0 <= xx < w and d[yy, xx] and not lab[yy, xx]:
                    lab[yy, xx] = n
                    q.append((yy, xx))
        px = int(sum(int(cnt[y, x]) for y, x in real))
        if not real or px < MIN_PX:
            noise["groups"] += 1
            noise["px"] += px
            continue
        rem = int(sum(int(rcnt[y, x]) for y, x in real))
        ry, rx = zip(*real)
        out.append({"x0": min(rx) * c, "y0": min(ry) * c,
                    "x1": min((max(rx) + 1) * c, W), "y1": min((max(ry) + 1) * c, H),
                    "px": px, "removed_px": rem, "added_px": px - rem})
    out.sort(key=lambda r: (r["y0"] // int(3 * dpi), r["x0"]))
    return out, noise


def sheet_region(r: dict, i: int, dpi: int, H: int, origin=(0.0, 0.0)) -> dict:
    """A pixel region as the caller sees it: sheet inches from the bottom-left."""
    ox, oy = origin
    win = [ox + r["x0"] / dpi, oy + (H - r["y1"]) / dpi,
           ox + r["x1"] / dpi, oy + (H - r["y0"]) / dpi]
    kind = ("added" if r["removed_px"] == 0 else
            "removed" if r["added_px"] == 0 else "changed")
    return {"n": i, "paper_window": [round(float(v), 2) for v in win], "kind": kind, "px": r["px"],
            "removed_px": r["removed_px"], "added_px": r["added_px"]}


# ------------------------------------------------------------------ pictures
def compose(a, b, rem, add):
    """Unchanged ink faded to grey, removed in red, added in blue."""
    import numpy as np
    from PIL import Image

    ink = np.minimum(a, b)
    base = (255 - (255 - ink.astype(np.int32)) * 0.35).astype(np.uint8)
    rgb = np.stack([base] * 3, -1)
    rgb[rem] = REMOVED
    rgb[add] = ADDED
    return Image.fromarray(rgb, "RGB")


def _font(px: int):
    from PIL import ImageFont

    try:
        return ImageFont.truetype("arialbd.ttf", px)
    except OSError:
        return ImageFont.load_default()


def annotate(img, boxes: list[tuple]):
    """Number each region on `img`, over a legend in the top-left corner.

    Sizes follow the image, not the dpi: a whole sheet at 200 dpi, its 1400 px preview and a
    300 dpi crop of one region all get labels that are legible and do not bury the drawing.
    The numbers go on after the legend, so a region in that corner keeps its number.
    """
    from PIL import ImageDraw

    dr = ImageDraw.Draw(img)
    fs = max(14, min(32, max(img.size) // 90))
    font = _font(fs)
    m, lw = max(3, fs // 4), max(2, fs // 12)
    x = y = fs
    s = fs
    step = int(fs * 1.5)
    keys = (("removed (before only)", REMOVED), ("added (after only)", ADDED),
            ("unchanged", (160, 160, 160)))
    width = max(dr.textlength(t, font=font) for t, _ in keys)
    dr.rectangle((x - s // 2, y - s // 2, x + s * 2 + width + s // 2, y + 2 * step + s + s // 2),
                 fill="white", outline=(160, 160, 160))
    for t, col in keys:
        dr.rectangle((x, y, x + s, y + s), fill=col)
        dr.text((x + s * 2, y - s // 8), t, fill="black", font=font)
        y += step
    for i, (x0, y0, x1, y1) in enumerate(boxes, 1):
        box = (x0 - m, y0 - m, x1 + m, y1 + m)
        dr.rectangle(box, outline=BOX, width=lw)
        t = str(i)
        tw = dr.textlength(t, font=font)
        th = int(fs * 1.25)
        top = box[1] - th if box[1] - th >= 0 else box[1]
        dr.rectangle((box[0], top, box[0] + tw + lw * 4, top + th), fill=BOX)
        dr.text((box[0] + lw * 2, top), t, fill="white", font=font)
    return img


def _png_b64(img) -> str:
    buf = io.BytesIO()
    #: Not optimize=True: on an ARCH D sheet at 200 dpi that was 4.4 s of an 8 s compare,
    #: for a viewer a few percent smaller.
    img.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _js(value) -> str:
    """`value` as a JavaScript literal that is safe inside an inline <script>.

    JSON with every non-ASCII character escaped, plus "</" and "<!--" escaped, so neither a
    title nor pdf.js's own source can close the script or switch the HTML parser's state.
    """
    #: "<!--" becomes backslash-u003C "!--": the same string to JavaScript, inert to HTML.
    return json.dumps(value).replace("</", r"<\/").replace("<!--", chr(92) + "u003C!--")


def pdfjs_source() -> dict:
    """The vendored pdf.js (cadkit/vendor/pdfjs) as {version, lib, worker} source text."""
    from importlib.resources import files

    d = files("cadkit").joinpath(PDFJS_DIR)
    return {"version": PDFJS_VERSION,
            "lib": d.joinpath("pdf.min.mjs").read_text(encoding="utf-8"),
            "worker": d.joinpath("pdf.worker.min.mjs").read_text(encoding="utf-8")}


def _page(data) -> str:
    """The template with `data` (None: start at the PDF picker) and pdf.js filled in."""
    from importlib.resources import files

    html = files("cadkit").joinpath(TEMPLATE).read_text(encoding="utf-8")
    for mark, value in (("/*DATA*/null", data), ("/*PDFJS*/null", pdfjs_source())):
        if html.count(mark) != 1:
            raise RuntimeError(f"{TEMPLATE} must hold {mark} exactly once")
        html = html.replace(mark, _js(value), 1)
    return html


def viewer(path: str, title: str, dpi: int, a, b, overlay, boxes: list[tuple], *,
           verdict: str = "", flags=(), names=None, kinds=None) -> str:
    """The self-contained HTML viewer: overlay / swipe / blink / side by side.

    The page can also open two other PDFs itself (Open PDFs...) and run the same compare in
    the browser with the pdf.js inlined here; the template holds that port of `regions` and
    its thresholds. No network is needed for either.
    """
    from PIL import Image

    data = {"title": title, "dpi": dpi, "w": int(a.shape[1]), "h": int(a.shape[0]),
            "regions": [[int(v) for v in bx] for bx in boxes],
            "verdict": verdict, "flags": list(flags), "names": list(names) if names else None,
            #: added / removed / changed, one per region: the review panel lists them.
            "kinds": list(kinds) if kinds else None,
            "before": _png_b64(Image.fromarray(a, "L")),
            "after": _png_b64(Image.fromarray(b, "L")), "overlay": _png_b64(overlay)}
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(_page(data))
    return path


def standalone(path: str) -> str:
    """The viewer with no sheets in it: it opens at the PDF picker. One file, works offline."""
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(_page(None))
    return path


# ------------------------------------------------------------------ the compare
def rasters(before: str, after: str, dpi: int, paper_window=None):
    """Both pages rasterized and diffed: (a, b, diff, removed, added), the masks boolean.

    Shared with `cadkit.revision`, which measures spread at its own dpi. The caller has
    checked that the two PDFs are on the same paper.
    """
    import numpy as np

    a = gray(before, dpi, paper_window)
    b = gray(after, dpi, paper_window)
    if a.shape != b.shape:
        #: Same paper to within SIZE_TOL can still round to a pixel apart.
        if max(abs(a.shape[0] - b.shape[0]), abs(a.shape[1] - b.shape[1])) > 1:
            raise Refused(f"rasters differ in size: {a.shape} vs {b.shape}")
        hh, ww = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
        a, b = a[:hh, :ww], b[:hh, :ww]
    diff = np.abs(a.astype(np.int16) - b.astype(np.int16)) > DIFF
    return a, b, diff, diff & (a < b), diff & (b < a)


def _same_file(p: str, q: str) -> bool:
    return os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(q))


def _bytes_equal(p: str, q: str) -> bool:
    if os.path.getsize(p) != os.path.getsize(q):
        return False
    with open(p, "rb") as f, open(q, "rb") as g:
        return f.read() == g.read()


def compare(before: str, after: str, out_dir: str, *, paper_window=None, dpi: int | None = None,
            title: str = "", html: bool = True, overlay_pdf: bool = True, attach: bool = True,
            cfg: Config | None = None, stem: str = "compare") -> dict:
    """Compare page 1 of two PDFs. Refuses different paper; flags a 0 that proves nothing."""
    import numpy as np
    from PIL import Image

    cfg = cfg or Config()
    dpi = int(dpi or DPI)
    for p in (before, after):
        if not os.path.isfile(p):
            raise Refused(f"no such PDF: {p}", pdf=p)
    sa, sb = page_size_in(before), page_size_in(after)
    if abs(sa[0] - sb[0]) > SIZE_TOL or abs(sa[1] - sb[1]) > SIZE_TOL:
        raise Refused("the two PDFs are on different paper, so a pixel compare would call "
                      "everything a change. Compare renders of the same layout.",
                      before_in=[round(v, 3) for v in sa], after_in=[round(v, 3) for v in sb])
    if paper_window is not None:
        x0, y0, x1, y1 = (float(v) for v in paper_window)
        if not (0 <= x0 < x1 <= sa[0] + SIZE_TOL and 0 <= y0 < y1 <= sa[1] + SIZE_TOL):
            raise Refused(f"paper_window {list(paper_window)} is not inside the "
                          f"{sa[0]:.2f}x{sa[1]:.2f} sheet", paper_window=list(paper_window))

    a, b, diff, rem, add = rasters(before, after, dpi, paper_window)
    H = a.shape[0]
    rs, noise = regions(diff, rem, dpi)
    origin = (float(paper_window[0]), float(paper_window[1])) if paper_window else (0.0, 0.0)
    boxes = [(r["x0"], r["y0"], r["x1"], r["y1"]) for r in rs]

    flags: list[str] = []
    ink = {"before": ink_pct(a), "after": ink_pct(b)}
    if _same_file(before, after):
        flags.append("SAME FILE: before and after are one PDF, so 0 regions is guaranteed and "
                     "proves nothing.")
    elif _bytes_equal(before, after):
        flags.append("IDENTICAL BYTES: before and after are byte-for-byte the same PDF. Two "
                     "exports never are; this is one render twice, so 0 proves nothing.")
    for side in ("before", "after"):
        if ink[side] < BLANK_INK_PCT:
            flags.append(f"BLANK {side.upper()}: {ink[side]}% ink. A blank page compares "
                         "clean against anything empty; the result proves nothing about the "
                         "sheet.")
    meaningful = not flags

    out = {"before": before, "after": after, "dpi": dpi,
           "page_size_in": [round(sa[0], 3), round(sa[1], 3)],
           "paper_window": list(paper_window) if paper_window else None,
           "regions": [sheet_region(r, i, dpi, H, origin) for i, r in enumerate(rs, 1)],
           "count": len(rs), "changed_px": int(diff.sum()),
           "noise_discarded": noise, "ink_pct": ink, "zero_is_meaningful": meaningful,
           "thresholds": {"diff_level": DIFF, "min_region_px": MIN_PX, "cell_in": CELL_IN}}
    if rs:
        out["verdict"] = f"{len(rs)} CHANGED REGION(S)"
    elif meaningful:
        out["verdict"] = (f"NO CHANGES: 0 regions ({noise['px']} px of specks discarded in "
                          f"{noise['groups']} group(s))")
    else:
        out["verdict"] = "0 REGIONS, BUT THAT PROVES NOTHING (see flags)"

    os.makedirs(out_dir, exist_ok=True)
    full = compose(a, b, rem, add)
    if overlay_pdf:
        ann = annotate(full.copy(), boxes)
        out["overlay_pdf"] = os.path.join(out_dir, unique_name(f"{stem}_overlay", "pdf"))
        ann.save(out["overlay_pdf"], "PDF", resolution=dpi)
        ann.close()
    if html:
        out["html"] = viewer(os.path.join(out_dir, unique_name(f"{stem}_compare", "html")),
                             title or os.path.basename(after), dpi, a, b, full, boxes,
                             verdict=out["verdict"], flags=flags,
                             names=(os.path.basename(before), os.path.basename(after)),
                             kinds=[r["kind"] for r in out["regions"]])
    if attach:
        #: A whole sheet at 200 dpi goes to the model at ~1400 px: a one-pixel red line would
        #: average away to a faint tint. So the changes are thickened by the downscale factor
        #: first, and the boxes drawn after the resize, at a size that survives it.
        longest = max(a.shape)
        scale = min(1.0, cfg.attach_max_px / float(longest))
        k = max(0, math.ceil(1.0 / scale / 2.0)) if scale < 1 else 0
        prev = compose(a, b, _dilate(rem, k), _dilate(add, k)) if k else full
        if scale < 1:
            prev = prev.resize((max(1, round(a.shape[1] * scale)),
                                max(1, round(a.shape[0] * scale))), Image.LANCZOS)
        prev = annotate(prev, [tuple(v * scale for v in bx) for bx in boxes])
        png = os.path.join(out_dir, unique_name(f"{stem}_preview", "png"))
        prev.save(png, optimize=True)
        out["attach"] = attachment(png, os.path.join(out_dir, unique_name(f"{stem}_attach", "png")),
                                   max_px=cfg.attach_max_px, max_bytes=cfg.attach_max_bytes)
    full.close()
    out["flags"] = flags
    return out


if __name__ == "__main__":
    import sys

    #: python -m cadkit.compare [OUT.html]: write the empty viewer, to double-click and pick PDFs.
    #: stderr, not print: stdout is the MCP transport, and no module here writes to it.
    out = standalone(sys.argv[1] if len(sys.argv) > 1 else "Sheet compare.html")
    sys.stderr.write(out + os.linesep)
