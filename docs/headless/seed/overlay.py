"""Compare two exported sheet PDFs (page 1 of each): red = removed, blue = added, gray = unchanged.
usage: python overlay.py before.pdf after.pdf --out "<dir>/<name>" [--dpi 200] [--pdf-dpi 300] [--no-html]
writes <name> overlay.pdf and <name> compare.html; prints the numbered change regions (sheet inches).
"""
import argparse, base64, io, json, os, sys, warnings
from collections import deque
import numpy as np
from PIL import Image, ImageDraw, ImageFont
warnings.filterwarnings("ignore")
import fitz

Image.MAX_IMAGE_PIXELS = None
CELL_IN = 0.08      # region grid cell (sheet inches)
GROW = 3            # cells of dilation used to merge nearby changes into one region
DIFF = 60           # gray-level difference that counts as a change
MIN_PX = 12         # changed pixels in a region below this = render noise

def gray(pdf, dpi):
    pg = fitz.open(pdf)[0]
    pix = pg.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY, alpha=False)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width].copy(), pg.rect

def regions(diff, dpi):
    c = max(1, int(round(CELL_IN * dpi)))
    H, W = diff.shape; h, w = -(-H // c), -(-W // c)
    pad = np.zeros((h * c, w * c), bool); pad[:H, :W] = diff
    cnt = pad.reshape(h, c, w, c).sum(axis=(1, 3))
    g = cnt > 0
    d = g.copy()
    for _ in range(GROW):
        e = d.copy(); e[1:] |= d[:-1]; e[:-1] |= d[1:]; e[:, 1:] |= d[:, :-1]; e[:, :-1] |= d[:, 1:]; d = e
    lab = np.zeros((h, w), int); out = []
    for y0, x0 in zip(*np.nonzero(d)):
        if lab[y0, x0]: continue
        n = len(out) + 1; lab[y0, x0] = n; q = deque([(y0, x0)]); cells = []
        while q:
            y, x = q.popleft(); cells.append((y, x))
            for yy, xx in ((y-1, x), (y+1, x), (y, x-1), (y, x+1)):
                if 0 <= yy < h and 0 <= xx < w and d[yy, xx] and not lab[yy, xx]:
                    lab[yy, xx] = n; q.append((yy, xx))
        ys, xs = zip(*cells); real = [(y, x) for y, x in cells if g[y, x]]
        px = int(sum(cnt[y, x] for y, x in real))
        if not real or px < MIN_PX: out.append(None); continue
        ry, rx = zip(*real)
        out.append(dict(x0=min(rx) * c, y0=min(ry) * c, x1=min((max(rx) + 1) * c, W), y1=min((max(ry) + 1) * c, H), px=px))
    rs = [r for r in out if r]
    rs.sort(key=lambda r: (r["y0"] // int(3 * dpi), r["x0"]))   # reading order in 3" bands
    return rs

def compose(a, b, diff):
    rem = diff & (a < b); add = diff & (b < a)
    ink = np.minimum(a, b)
    base = (255 - (255 - ink.astype(np.int32)) * 0.35).astype(np.uint8)   # unchanged ink faded to gray
    rgb = np.stack([base] * 3, -1)
    rgb[rem] = (215, 25, 25); rgb[add] = (0, 95, 235)
    return Image.fromarray(rgb, "RGB")

def annotate(img, rs, dpi):
    dr = ImageDraw.Draw(img); m = int(0.06 * dpi); lw = max(2, dpi // 60)
    try: font = ImageFont.truetype("arialbd.ttf", int(0.16 * dpi))
    except OSError: font = ImageFont.load_default()
    for i, r in enumerate(rs, 1):
        box = (r["x0"] - m, r["y0"] - m, r["x1"] + m, r["y1"] + m)
        dr.rectangle(box, outline=(240, 140, 0), width=lw)
        t = str(i); tw = dr.textlength(t, font=font); th = int(0.2 * dpi)
        dr.rectangle((box[0], box[1] - th, box[0] + tw + lw * 4, box[1]), fill=(240, 140, 0))
        dr.text((box[0] + lw * 2, box[1] - th), t, fill="white", font=font)
    leg = [("removed (before only)", (215, 25, 25)), ("added (after only)", (0, 95, 235)), ("unchanged", (160, 160, 160))]
    x, y, s = int(0.3 * dpi), int(0.3 * dpi), int(0.14 * dpi)
    for t, col in leg:
        dr.rectangle((x, y, x + s, y + s), fill=col); dr.text((x + s * 2, y - s // 4), t, fill="black", font=font); y += int(0.25 * dpi)
    return img

def png_b64(img, mode=None):
    buf = io.BytesIO(); (img.convert(mode) if mode else img).save(buf, "PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode()

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("before"); ap.add_argument("after"); ap.add_argument("--out")
    ap.add_argument("--dpi", type=int, default=200); ap.add_argument("--pdf-dpi", type=int, default=300)
    ap.add_argument("--no-html", action="store_true"); ap.add_argument("--title", default="")
    o = ap.parse_args()

    # viewer resolution: regions + html
    a, rect = gray(o.before, o.dpi); b, rect_b = gray(o.after, o.dpi)
    if a.shape != b.shape: sys.exit(f"page sizes differ: {a.shape} vs {b.shape}")
    diff = np.abs(a.astype(np.int16) - b.astype(np.int16)) > DIFF
    rs = regions(diff, o.dpi)
    print(f"{o.before} -> {o.after}: {int(diff.sum())} changed px, {len(rs)} regions")
    for i, r in enumerate(rs, 1):
        print(f"  {i:2d}: x {r['x0']/o.dpi:5.2f}-{r['x1']/o.dpi:5.2f} in, y {r['y0']/o.dpi:5.2f}-{r['y1']/o.dpi:5.2f} in (from top-left), {r['px']} px")
    if not o.out: return

    # print-resolution overlay pdf
    A, _ = gray(o.before, o.pdf_dpi); B, _ = gray(o.after, o.pdf_dpi)
    D = np.abs(A.astype(np.int16) - B.astype(np.int16)) > DIFF
    k = o.pdf_dpi / o.dpi
    rs_hi = [{kk: (int(v * k) if kk != "px" else v) for kk, v in r.items()} for r in rs]
    ov = annotate(compose(A, B, D), rs_hi, o.pdf_dpi)
    ov.save(o.out + " overlay.pdf", "PDF", resolution=o.pdf_dpi)
    print("wrote", o.out + " overlay.pdf")
    del A, B, D, ov
    if o.no_html: return

    data = dict(title=o.title or o.after, dpi=o.dpi, w=int(a.shape[1]), h=int(a.shape[0]),
                regions=[[int(r[k]) for k in ("x0", "y0", "x1", "y1")] for r in rs],
                before=png_b64(Image.fromarray(a, "L")), after=png_b64(Image.fromarray(b, "L")),
                overlay=png_b64(compose(a, b, diff)))
    html = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "compare_template.html"), encoding="utf-8").read()
    open(o.out + " compare.html", "w", encoding="utf-8").write(html.replace("/*DATA*/null", json.dumps(data)))
    print("wrote", o.out + " compare.html")

if __name__ == "__main__":
    main()
