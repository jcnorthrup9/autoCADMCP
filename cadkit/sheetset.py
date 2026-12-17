"""Plot a "stacked" sheet set, one sheet per PDF page, from a scratch copy.

Some offices don't make one layout per sheet. Herve Daridan's sets (Earlham / Sultan, 2026-12)
put every sheet in ONE layout, stacked top to bottom, each one marked by a 36x24 rectangle on a
non-plotting layer (`viewport`). Plotting means picking a window by hand for every sheet, and
the layout's saved window points at none of them. This module does the picking:

1. **Probe** (one console run): the layouts, the frame rectangles on the frame layer, the short
   texts (to name each sheet by its sheet number), the viewports, and every raster image with
   its placement.
2. **Plot** (one console run): `-PLOT` each frame as a window, 1:1, on full-bleed paper, to its
   own PDF. The drawing is never saved and the page setup is never changed ("save changes to
   page setup? No").
3. **Compose**: the pages are merged in sheet order with a bookmark per sheet, and each page's
   paper size is asserted.

**Raster images.** accoreconsole does not plot raster images at all (measured 2026-12-07: an
A-0.0 with nine images, staged so every path resolved, came out with none). It also reports
every IMAGEDEF's path as empty. So the images are laid into the PDF here, under the linework,
from the placements the probe logged. A paper-space image is placed directly. A model-space one
is mapped through each viewport that shows it and cropped to that viewport. Image files are
found by name (the IMAGEDEF's dictionary key) under the job folder, and a duplicate name is
settled by the pixel size the drawing records.

**Never the Dropbox.** The source, the output, the scratch folder and every image search root
are refused if any folder on the path is named like a Dropbox (`forbidden_parts`). John works on
downloaded copies of Herve's files, and nothing may read from or write into the shared Dropbox.
"""
from __future__ import annotations

import dataclasses
import os
import re
import shutil
import time
from dataclasses import dataclass, field

from . import headless
from .config import Config
from .headless_render import LAYOUTS_LISP, parse_layouts
from .results import Refused
from .text import norm

#: Folder-name fragments that mark a path we must not touch, casefolded.
FORBIDDEN_PARTS = ("dropbox",)

#: Sheet numbers like A-0.0, A1.1, S-1, A-10.2. Matched against the normalised text.
SHEET_NO = re.compile(r"^[a-z]{1,2}-?\d{1,2}(\.\d{1,2})?$")

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif")

#: Folders skipped when searching for an image by name: our own scratch and archives.
SEARCH_SKIP = frozenset({"_claude", "_working", ".git", "__pycache__", "johnexport"})

#: Full-bleed media per sheet size, as DWG To PDF names them at the -PLOT prompt.
MEDIA = {(36.0, 24.0): "ARCH full bleed D (36.00 x 24.00 Inches)",
         (24.0, 18.0): "ARCH full bleed C (24.00 x 18.00 Inches)",
         (42.0, 30.0): "ARCH full bleed E1 (42.00 x 30.00 Inches)",
         (48.0, 36.0): "ARCH full bleed E (48.00 x 36.00 Inches)"}


# ------------------------------------------------------------------ the Dropbox fence
def forbidden(path: str, parts: tuple = FORBIDDEN_PARTS) -> bool:
    """True if any folder on `path` (or its name) looks like a Dropbox."""
    for piece in re.split(r"[\\/]+", os.path.abspath(str(path))):
        if any(p in piece.casefold() for p in parts):
            return True
    return False


def guard(label: str, path: str, parts: tuple = FORBIDDEN_PARTS) -> None:
    if forbidden(path, parts):
        raise Refused(f"{label} is inside a Dropbox folder ({path}). This plotter never reads "
                      "from or writes to the Dropbox: work on a downloaded copy.", path=path)


# ------------------------------------------------------------------ the probe
def probe_lisp(frame_layer: str) -> list[str]:
    """Script lines that log frames, short texts, viewports and images, one record a line.

    FRAME|layout|xmin|ymin|xmax|ymax         closed LWPOLYLINE on the frame layer
    TXT|layout|x|y|height|string             TEXT/MTEXT of 60 characters or fewer
    VPT|layout|cx|cy|w|h|vcx|vcy|vh|tx|ty|twist|id
    IMG|layout|layer|x|y|ux|uy|vx|vy|px|py|clip|name
    CLIP|i|x|y                               the clip boundary of the IMG just before, pixels
    LAY|name|off|frozen|plot                 every layer's state
    """
    return headless.set_string("ckp:fl", frame_layer) + [
        '(defun ckp:r (v) (rtos v 2 6))',
        '(defun ckp:s (v) (if (= (type v) (quote STR)) v ""))',
        '(defun ckp:lay (e) (ckp:s (cdr (assoc 410 e))))',
        # layer states
        '(setq ckp:l (tblnext "LAYER" T))',
        '(while ckp:l',
        '  (cklog (strcat "LAY|" (cdr (assoc 2 ckp:l)) "|" (if (minusp (cdr (assoc 62 ckp:l))) "1" "0")',
        '    "|" (itoa (logand 1 (cdr (assoc 70 ckp:l))))',
        '    "|" (if (= 0 (cond ((cdr (assoc 290 ckp:l))) (1))) "0" "1")))',
        '  (setq ckp:l (tblnext "LAYER")))',
        # frames
        '(setq ckp:ss (ssget "_X" (list (cons 0 "LWPOLYLINE") (cons 8 ckp:fl))) ckp:i 0)',
        '(if ckp:ss (while (< ckp:i (sslength ckp:ss))',
        '  (setq ckp:e (entget (ssname ckp:ss ckp:i)) ckp:xs nil ckp:ys nil)',
        '  (foreach g ckp:e (if (= (car g) 10) (setq ckp:xs (cons (cadr g) ckp:xs) ckp:ys (cons (caddr g) ckp:ys))))',
        '  (if (>= (length ckp:xs) 4)',
        '    (cklog (strcat "FRAME|" (ckp:lay ckp:e) "|" (ckp:r (apply (quote min) ckp:xs))',
        '      "|" (ckp:r (apply (quote min) ckp:ys)) "|" (ckp:r (apply (quote max) ckp:xs))',
        '      "|" (ckp:r (apply (quote max) ckp:ys)))))',
        '  (setq ckp:i (1+ ckp:i))))',
        # short texts
        '(setq ckp:ss (ssget "_X" (quote ((0 . "TEXT,MTEXT")))) ckp:i 0)',
        '(if ckp:ss (while (< ckp:i (sslength ckp:ss))',
        '  (setq ckp:e (entget (ssname ckp:ss ckp:i)) ckp:t (ckp:s (cdr (assoc 1 ckp:e))))',
        '  (if (and (<= (strlen ckp:t) 60) (not (assoc 3 ckp:e)) (/= (ckp:lay ckp:e) "Model"))',
        '    (cklog (strcat "TXT|" (ckp:lay ckp:e) "|" (ckp:r (cadr (assoc 10 ckp:e)))',
        '      "|" (ckp:r (caddr (assoc 10 ckp:e))) "|" (ckp:r (cdr (assoc 40 ckp:e))) "|" ckp:t)))',
        '  (setq ckp:i (1+ ckp:i))))',
        # viewports
        '(setq ckp:ss (ssget "_X" (quote ((0 . "VIEWPORT")))) ckp:i 0)',
        '(if ckp:ss (while (< ckp:i (sslength ckp:ss))',
        '  (setq ckp:e (entget (ssname ckp:ss ckp:i)))',
        '  (cklog (strcat "VPT|" (ckp:lay ckp:e) "|" (ckp:r (cadr (assoc 10 ckp:e))) "|" (ckp:r (caddr (assoc 10 ckp:e)))',
        '    "|" (ckp:r (cdr (assoc 40 ckp:e))) "|" (ckp:r (cdr (assoc 41 ckp:e)))',
        '    "|" (ckp:r (cadr (assoc 12 ckp:e))) "|" (ckp:r (caddr (assoc 12 ckp:e))) "|" (ckp:r (cdr (assoc 45 ckp:e)))',
        '    "|" (ckp:r (cadr (assoc 17 ckp:e))) "|" (ckp:r (caddr (assoc 17 ckp:e)))',
        '    "|" (ckp:r (cond ((cdr (assoc 51 ckp:e))) (0.0))) "|" (itoa (cdr (assoc 69 ckp:e)))))',
        '  (setq ckp:i (1+ ckp:i))))',
        # image names, by IMAGEDEF entity
        '(setq ckp:defs nil ckp:k nil)',
        '(foreach p (dictsearch (namedobjdict) "ACAD_IMAGE_DICT")',
        '  (cond ((= (car p) 3) (setq ckp:k (cdr p)))',
        '        ((= (car p) 350) (setq ckp:defs (cons (cons (cdr p) ckp:k) ckp:defs)))))',
        # images
        '(setq ckp:ss (ssget "_X" (quote ((0 . "IMAGE")))) ckp:i 0)',
        '(if ckp:ss (while (< ckp:i (sslength ckp:ss))',
        '  (setq ckp:e (entget (ssname ckp:ss ckp:i)))',
        '  (cklog (strcat "IMG|" (ckp:lay ckp:e) "|" (cdr (assoc 8 ckp:e))',
        '    "|" (ckp:r (cadr (assoc 10 ckp:e))) "|" (ckp:r (caddr (assoc 10 ckp:e)))',
        '    "|" (ckp:r (cadr (assoc 11 ckp:e))) "|" (ckp:r (caddr (assoc 11 ckp:e)))',
        '    "|" (ckp:r (cadr (assoc 12 ckp:e))) "|" (ckp:r (caddr (assoc 12 ckp:e)))',
        '    "|" (ckp:r (cadr (assoc 13 ckp:e))) "|" (ckp:r (caddr (assoc 13 ckp:e)))',
        '    "|" (itoa (cond ((cdr (assoc 280 ckp:e))) (0)))',
        '    "|" (ckp:s (cdr (assoc (cdr (assoc 340 ckp:e)) ckp:defs)))))',
        '  (setq ckp:n 0)',
        '  (foreach g ckp:e (if (= (car g) 14) (progn',
        '    (cklog (strcat "CLIP|" (itoa ckp:n) "|" (ckp:r (cadr g)) "|" (ckp:r (caddr g))))',
        '    (setq ckp:n (1+ ckp:n)))))',
        '  (setq ckp:i (1+ ckp:i))))',
    ]


@dataclass
class Frame:
    layout: str
    x0: float
    y0: float
    x1: float
    y1: float
    sheet: str = ""

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    @property
    def h(self) -> float:
        return self.y1 - self.y0

    def contains(self, x: float, y: float, slack: float = 0.0) -> bool:
        return (self.x0 - slack <= x <= self.x1 + slack) and (self.y0 - slack <= y <= self.y1 + slack)

    def window(self, sheet_w: float, sheet_h: float) -> tuple[float, float, float, float]:
        """The sheet-size window centred on the frame: a frame drawn 36.03 wide still plots
        exactly 36 wide, at 1:1."""
        cx, cy = (self.x0 + self.x1) / 2, (self.y0 + self.y1) / 2
        return (cx - sheet_w / 2, cy - sheet_h / 2, cx + sheet_w / 2, cy + sheet_h / 2)


@dataclass
class Viewport:
    layout: str
    cx: float
    cy: float
    w: float
    h: float
    vcx: float
    vcy: float
    vh: float
    tx: float
    ty: float
    twist: float
    vid: int

    @property
    def scale(self) -> float:
        """Paper inches per model unit."""
        return self.h / self.vh if self.vh else 0.0

    def to_paper(self, x: float, y: float) -> tuple[float, float]:
        s = self.scale
        return (self.cx + (x - self.tx - self.vcx) * s, self.cy + (y - self.ty - self.vcy) * s)

    def rect(self) -> tuple[float, float, float, float]:
        return (self.cx - self.w / 2, self.cy - self.h / 2, self.cx + self.w / 2, self.cy + self.h / 2)


@dataclass
class Image:
    layout: str
    layer: str
    x: float
    y: float
    ux: float
    uy: float
    vx: float
    vy: float
    px: float
    py: float
    clip: int
    name: str
    boundary: list = field(default_factory=list)

    @property
    def axis_aligned(self) -> bool:
        return abs(self.uy) < 1e-9 and abs(self.vx) < 1e-9 and self.ux > 0 and self.vy > 0

    def pixel_box(self) -> tuple[float, float, float, float]:
        """The shown part, in pixels from the image's bottom-left: (u0, v0, u1, v1).

        AutoCAD's clip vertices are pixel coordinates measured from the corner of the first
        pixel (-0.5, -0.5) with v running DOWN the image, like the file's rows.
        """
        if self.clip and len(self.boundary) >= 2:
            us = [p[0] + 0.5 for p in self.boundary]
            vs = [p[1] + 0.5 for p in self.boundary]
            u0, u1 = max(0.0, min(us)), min(self.px, max(us))
            r0, r1 = max(0.0, min(vs)), min(self.py, max(vs))      # rows from the top
            return (u0, self.py - r1, u1, self.py - r0)
        return (0.0, 0.0, self.px, self.py)

    def world_box(self) -> tuple[float, float, float, float]:
        u0, v0, u1, v1 = self.pixel_box()
        return (self.x + u0 * self.ux, self.y + v0 * self.vy,
                self.x + u1 * self.ux, self.y + v1 * self.vy)


@dataclass
class Probe:
    layouts: list
    frames: list
    texts: list
    viewports: list
    images: list
    layers: dict


def _f(s: str) -> float:
    return float(s)


def parse_probe(log_text: str | None) -> Probe:
    frames, texts, vps, imgs, layers = [], [], [], [], {}
    for ln in (log_text or "").splitlines():
        tag = ln.split("|", 1)[0]
        if tag == "FRAME":
            _, lay, *nums = ln.split("|")
            frames.append(Frame(lay, *map(_f, nums[:4])))
        elif tag == "TXT":
            _, lay, x, y, h, s = ln.split("|", 5)
            texts.append((lay, _f(x), _f(y), _f(h), s))
        elif tag == "VPT":
            p = ln.split("|")
            vps.append(Viewport(p[1], *map(_f, p[2:12]), int(p[12])))
        elif tag == "IMG":
            p = ln.split("|", 13)
            imgs.append(Image(p[1], p[2], *map(_f, p[3:11]), int(p[11]), p[12]))
        elif tag == "CLIP" and imgs:
            _, _, x, y = ln.split("|")
            imgs[-1].boundary.append((_f(x), _f(y)))
        elif tag == "LAY":
            _, name, off, frozen, plot = ln.split("|")
            layers[name.casefold()] = {"off": off == "1", "frozen": frozen == "1", "plot": plot == "1"}
    return Probe(parse_layouts(log_text), frames, texts, vps, imgs, layers)


def pick_frames(probe: Probe, layout: str, sheet_w: float, sheet_h: float,
                tol: float = 0.25) -> tuple[list[Frame], list[str]]:
    """The layout's sheet frames, top to bottom then left to right, each named by the largest
    sheet-number text inside it. Rectangles that aren't sheet-sized are ignored, and listed."""
    flags = []
    out = []
    for f in probe.frames:
        if f.layout != layout:
            continue
        if abs(f.w - sheet_w) <= tol and abs(f.h - sheet_h) <= tol:
            out.append(f)
        elif abs(f.w - sheet_h) <= tol and abs(f.h - sheet_w) <= tol:
            flags.append(f"a portrait frame at ({f.x0:.1f}, {f.y0:.1f}) was skipped")
    # the same frame drawn twice is one sheet
    uniq: list[Frame] = []
    for f in out:
        if not any(abs(f.x0 - g.x0) < 0.5 and abs(f.y0 - g.y0) < 0.5 for g in uniq):
            uniq.append(f)
    uniq.sort(key=lambda f: (-round(f.y1, 0), round(f.x0, 0)))
    for i, f in enumerate(uniq, 1):
        best = None
        for lay, x, y, h, s in probe.texts:
            if lay != layout or not f.contains(x, y):
                continue
            t = norm(s)
            if SHEET_NO.match(t) and (best is None or h > best[0]):
                best = (h, t.upper())
        f.sheet = best[1] if best else f"SHEET {i:02d}"
        if not best:
            flags.append(f"frame {i} has no sheet number; called it {f.sheet!r}")
    seen: dict[str, int] = {}
    for f in uniq:
        seen[f.sheet] = seen.get(f.sheet, 0) + 1
    for k, n in seen.items():
        if n > 1:
            flags.append(f"sheet number {k} appears on {n} frames")
    return uniq, flags


# ------------------------------------------------------------------ the plot
def plot_lines(layout: str, frames: list[Frame], pdfs: list[str], *, device: str, media: str,
               ctb: str, sheet_w: float, sheet_h: float) -> list[str]:
    """One -PLOT per frame. Answers measured on AutoCAD 2025's console, 2026-12-07:
    Detailed=Y, layout, device, paper, Inches, Landscape, upside-down N, Window, two corners,
    1:1, offset 0,0, plot styles Y, table, lineweights Y, scale lineweights N, paper space
    first N, hide N, file name, save page setup N, proceed Y."""
    lines = ['(setvar "BACKGROUNDPLOT" 0)'] + headless.set_string("cks:lay", layout) + [
        '(setvar "CTAB" cks:lay)',
        '(if (/= (strcase (getvar "CTAB")) (strcase cks:lay)) (cklog (strcat "PLOT|wrong-tab|" (getvar "CTAB"))))',
    ]
    for f, pdf in zip(frames, pdfs):
        x0, y0, x1, y1 = f.window(sheet_w, sheet_h)
        lines += headless.set_string("cks:pdf", headless.lisp_path(pdf))
        lines += [
            '(if (= (strcase (getvar "CTAB")) (strcase cks:lay)) (progn',
            f'  (command "_.-PLOT" "_Y" "" "{device}" "{media}" "_I" "_L" "_N" "_W"',
            f'    "{x0:.6f},{y0:.6f}" "{x1:.6f},{y1:.6f}" "1:1" "0,0" "_Y" "{ctb}"',
            '    "_Y" "_N" "_N" "_N" cks:pdf "_N" "_Y")',
            '  (setq cks:n 0)',
            '  (while (and (> (logand 3 (getvar "CMDACTIVE")) 0) (< cks:n 5)) (command "") (setq cks:n (1+ cks:n)))',
            '  (cklog (strcat "PLOT|" (if (findfile cks:pdf) "done" "missing") "|" cks:pdf))))',
        ]
    return lines


# ------------------------------------------------------------------ images
def find_image(name: str, roots: list[str], px: float = 0, py: float = 0) -> tuple[str | None, list[str]]:
    """The file for an image named `name`: its stem, any image extension, under `roots`.

    Several candidates are settled by pixel size, then by newest. Returns (path, candidates)."""
    want = name.casefold()
    hits = []
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.casefold() not in SEARCH_SKIP and not forbidden(d)]
            for fn in filenames:
                stem, ext = os.path.splitext(fn)
                if stem.casefold() == want and ext.casefold() in IMAGE_EXTS:
                    hits.append(os.path.join(dirpath, fn))
    hits = sorted(set(hits))
    if len(hits) <= 1:
        return (hits[0] if hits else None), hits
    if px and py:
        from PIL import Image as PImage
        sized = []
        for h in hits:
            try:
                with PImage.open(h) as im:
                    if im.size == (int(round(px)), int(round(py))):
                        sized.append(h)
            except OSError:
                pass
        if len(sized) == 1:
            return sized[0], hits
        if sized:
            hits_ = sized
        else:
            hits_ = hits
    else:
        hits_ = hits
    return max(hits_, key=os.path.getmtime), hits


def placements(probe: Probe, layout: str, frame: Frame) -> list[dict]:
    """Where each visible image lands on this sheet, in paper inches, and which part of it.

    Returns dicts: image, paper box (x0, y0, x1, y1), and the pixel box to crop to."""
    out = []
    vps = [v for v in probe.viewports if v.layout == layout and v.vid != 1
           and frame.contains(v.cx, v.cy)]

    def shown(img: Image) -> bool:
        st = probe.layers.get(img.layer.casefold(), {})
        return not (st.get("off") or st.get("frozen") or st.get("plot") is False)

    for img in probe.images:
        if not shown(img) or not img.axis_aligned or not img.name:
            continue
        u0, v0, u1, v1 = img.pixel_box()
        wx0, wy0, wx1, wy1 = img.world_box()
        if img.layout == layout:
            cx, cy = (wx0 + wx1) / 2, (wy0 + wy1) / 2
            if frame.contains(cx, cy):
                out.append({"image": img, "paper": (wx0, wy0, wx1, wy1), "pixels": (u0, v0, u1, v1)})
        elif img.layout == "Model":
            for vp in vps:
                if abs(vp.twist) > 1e-9 or vp.scale <= 0:
                    continue
                px0, py0 = vp.to_paper(wx0, wy0)
                px1, py1 = vp.to_paper(wx1, wy1)
                rx0, ry0, rx1, ry1 = vp.rect()
                cx0, cy0, cx1, cy1 = max(px0, rx0), max(py0, ry0), min(px1, rx1), min(py1, ry1)
                if cx1 - cx0 <= 1e-6 or cy1 - cy0 <= 1e-6:
                    continue
                # the same crop, in pixels
                fx = (u1 - u0) / (px1 - px0)
                fy = (v1 - v0) / (py1 - py0)
                out.append({"image": img, "paper": (cx0, cy0, cx1, cy1),
                            "pixels": (u0 + (cx0 - px0) * fx, v0 + (cy0 - py0) * fy,
                                       u0 + (cx1 - px0) * fx, v0 + (cy1 - py0) * fy)})
    return out


def lay_images(page, window: tuple, items: list[dict], files: dict, sheet_h: float) -> int:
    """Insert each placement under the page's linework. Returns how many went in."""
    import io

    import pymupdf
    from PIL import Image as PImage

    wx0, wy0 = window[0], window[1]
    n = 0
    for it in items:
        path = files.get(it["image"].name)
        if not path:
            continue
        x0, y0, x1, y1 = it["paper"]
        u0, v0, u1, v1 = it["pixels"]
        with PImage.open(path) as im:
            im = im.convert("RGB")
            W, H = im.size
            # the pixel box counts v up from the bottom; PIL rows count down from the top
            box = (int(round(u0)), int(round(H - v1)), int(round(u1)), int(round(H - v0)))
            box = (max(0, box[0]), max(0, box[1]), min(W, box[2]), min(H, box[3]))
            if box[2] - box[0] < 1 or box[3] - box[1] < 1:
                continue
            crop = im.crop(box)
            buf = io.BytesIO()
            crop.save(buf, "JPEG", quality=88)
        # paper inches -> PDF points, with y flipped (PDF origin is top-left in pymupdf)
        r = pymupdf.Rect((x0 - wx0) * 72, (sheet_h - (y1 - wy0)) * 72,
                         (x1 - wx0) * 72, (sheet_h - (y0 - wy0)) * 72)
        page.insert_image(r, stream=buf.getvalue(), keep_proportion=False, overlay=False)
        n += 1
    return n


# ------------------------------------------------------------------ the whole job
def plot_set(dwg: str, out_dir: str, *, work_dir: str, layout: str | None = None,
             frame_layer: str = "viewport", ctb: str = "monochrome.ctb",
             device: str = "DWG To PDF.pc3", media: str | None = None,
             image_roots: list[str] | None = None, name: str | None = None,
             png_dpi: int = 0, cfg: Config | None = None) -> dict:
    """Plot every frame of a stacked layout to one PDF. See the module docstring.

    `dwg` is copied into `work_dir` first; the console only ever opens the copy, and never
    saves it. `image_roots` are searched for raster images by name (default: the folder above
    the drawing's, i.e. the job). Nothing under a Dropbox is read or written.
    """
    import pymupdf

    cfg = cfg or Config()
    dwg = os.path.abspath(dwg)
    for label, p in (("the drawing", dwg), ("the output folder", out_dir), ("the scratch folder", work_dir)):
        guard(label, p)
    roots = [os.path.abspath(r) for r in (image_roots or [os.path.dirname(os.path.dirname(dwg))])]
    for r in roots:
        guard("an image search folder", r)
    sw, sh = cfg.sheet_w, cfg.sheet_h
    media = media or MEDIA.get((sw, sh))
    if not media:
        raise Refused(f"no full-bleed paper known for {sw} x {sh}; pass media=.")

    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(out_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    copy = os.path.join(work_dir, f"sheetset_{stamp}.dwg")
    source_hash = headless.file_hash(dwg)
    shutil.copy2(dwg, copy)
    flags: list[str] = []

    # 1. probe
    r = headless.run(copy, LAYOUTS_LISP + probe_lisp(frame_layer), work_dir=work_dir, cfg=cfg)
    if not r.ok:
        raise Refused("the probe run failed: " + "; ".join(r.flags), stdout_tail=r.stdout_tail)
    probe = parse_probe(r.log_text)
    if layout is None:
        counts: dict[str, int] = {}
        for f in probe.frames:
            if abs(f.w - sw) <= 0.25 and abs(f.h - sh) <= 0.25:
                counts[f.layout] = counts.get(f.layout, 0) + 1
        if not counts:
            raise Refused(f"no {sw:g}x{sh:g} rectangles on layer {frame_layer!r} in any layout",
                          layouts=[l["name"] for l in probe.layouts])
        layout = max(counts, key=counts.get)
    if layout not in [l["name"] for l in probe.layouts]:
        raise Refused(f"no layout named {layout!r}", layouts=[l["name"] for l in probe.layouts])
    frames, more = pick_frames(probe, layout, sw, sh)
    flags += more
    if not frames:
        raise Refused(f"layout {layout!r} has no {sw:g}x{sh:g} frames on layer {frame_layer!r}")

    # 2. plot
    pages_dir = os.path.join(work_dir, f"pages_{stamp}")
    os.makedirs(pages_dir, exist_ok=True)
    pdfs = [os.path.join(pages_dir, f"{i:02d} {re.sub(r'[^A-Za-z0-9.-]+', '_', f.sheet)}.pdf")
            for i, f in enumerate(frames, 1)]
    cfg_long = dataclasses.replace(cfg, acc_timeout=cfg.acc_timeout + 30.0 * len(frames))
    r2 = headless.run(copy, plot_lines(layout, frames, pdfs, device=device, media=media, ctb=ctb,
                                       sheet_w=sw, sheet_h=sh), work_dir=work_dir, cfg=cfg_long)
    if not r2.ok:
        raise Refused("the plot run failed: " + "; ".join(r2.flags), stdout_tail=r2.stdout_tail)
    if "PLOT|wrong-tab" in (r2.log_text or ""):
        raise Refused(f"could not make {layout!r} current in the console", log=r2.log_text)
    missing = [p for p in pdfs if not os.path.isfile(p) or os.path.getsize(p) == 0]
    if missing:
        raise Refused(f"{len(missing)} of {len(pdfs)} sheets produced no PDF", missing=missing,
                      stdout_tail=r2.stdout_tail)

    # 3. images
    names = sorted({i.name for i in probe.images if i.name})
    files: dict[str, str] = {}
    unresolved = []
    for nm in names:
        img = next(i for i in probe.images if i.name == nm)
        path, cands = find_image(nm, roots, img.px, img.py)
        if path:
            files[nm] = path
            if len(cands) > 1:
                flags.append(f"image {nm!r}: {len(cands)} files share the name; used {path}")
        else:
            unresolved.append(nm)

    # 4. compose
    stem = name or os.path.splitext(os.path.basename(dwg))[0]
    out_pdf = os.path.join(out_dir, f"{stem} - SHEETS {time.strftime('%Y-%m-%d %H%M')}.pdf")
    book = pymupdf.open()
    toc, sheets = [], []
    for i, (f, p) in enumerate(zip(frames, pdfs), 1):
        with pymupdf.open(p) as one:
            book.insert_pdf(one)
        page = book[-1]
        w_in, h_in = page.rect.width / 72, page.rect.height / 72
        if abs(w_in - sw) > 0.02 or abs(h_in - sh) > 0.02:
            raise Refused(f"sheet {f.sheet} came back {w_in:.2f} x {h_in:.2f} in, not {sw:g} x {sh:g}",
                          pdf=p)
        items = placements(probe, layout, f)
        placed = lay_images(page, f.window(sw, sh), items, files, sh)
        lost = sorted({it["image"].name for it in items if it["image"].name not in files})
        toc.append([1, f.sheet, i])
        sheets.append({"page": i, "sheet": f.sheet, "window": [round(v, 3) for v in f.window(sw, sh)],
                       "images": placed, "images_missing": lost})
    book.set_toc(toc)
    book.save(out_pdf, garbage=3, deflate=True)
    book.close()

    pngs = []
    if png_dpi:
        with pymupdf.open(out_pdf) as d:
            for s, page in zip(sheets, d):
                png = os.path.join(out_dir, f"{stem} - {s['sheet']}.png")
                page.get_pixmap(dpi=png_dpi).save(png)
                pngs.append(png)

    # the scratch copy has done its job; a 7 MB drawing per run is not worth syncing
    try:
        os.remove(copy)
    except OSError:
        flags.append(f"could not remove the scratch copy {copy}")

    fonts = sorted({m["missing"] for m in r2.fonts})
    if fonts:
        flags.append("fonts missing on this PC, so AutoCAD substituted them (preview only, not "
                     "for issue): " + ", ".join(fonts))
    if unresolved:
        flags.append("images not found under " + "; ".join(roots) + ": " + ", ".join(unresolved))
    return {"pdf": out_pdf, "layout": layout, "sheets": sheets, "ctb": ctb, "media": media,
            "device": device, "images_found": files, "images_unresolved": unresolved,
            "fonts_missing": fonts, "deliverable": not fonts, "pngs": pngs,
            "console_seconds": [round(r.seconds, 1), round(r2.seconds, 1)],
            "source": dwg, "source_unchanged": headless.file_hash(dwg) == source_hash,
            "flags": flags}
