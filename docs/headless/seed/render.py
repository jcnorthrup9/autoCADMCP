"""Render a region of a DXF's modelspace to PNG.
usage: python render.py file.dxf out.png x1 y1 x2 y2 [rot_deg] [label_layers(comma)] [hide_layers(comma)]
Region is in DXF coords; the view is rotated by rot_deg about the region center.
INSERTs on label_layers get their handle + block name drawn.
"""
import sys, math
import ezdxf
from ezdxf.math import Vec2
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

f, out, x1, y1, x2, y2 = sys.argv[1], sys.argv[2], *map(float, sys.argv[3:7])
rot = math.radians(float(sys.argv[7])) if len(sys.argv) > 7 else 0.0
label_layers = set(sys.argv[8].split(",")) if len(sys.argv) > 8 and sys.argv[8] else set()
hide = set(sys.argv[9].split(",")) if len(sys.argv) > 9 and sys.argv[9] else set()
cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
c, s = math.cos(rot), math.sin(rot)

def T(p):
    dx, dy = p[0] - cx, p[1] - cy
    return (c * dx - s * dy, s * dx + c * dy)

def inside(p, pad=0):
    return x1 - pad <= p[0] <= x2 + pad and y1 - pad <= p[1] <= y2 + pad

COL = {"A-ADDITION": "k", "A-WALL-NEW": "k", "WALL": "0.45", "DOOR": "tab:blue", "WINDOW": "tab:cyan",
       "A-ADDITION-HATCH": "0.8", "DIMENSIONS": "tab:green"}
doc = ezdxf.readfile(f)
msp = doc.modelspace()
fig, ax = plt.subplots(figsize=(16, 16))

def draw(e, layer):
    col = COL.get(layer, "0.6")
    t = e.dxftype()
    try:
        if t == "LINE":
            a, b = e.dxf.start, e.dxf.end
            if inside(a) or inside(b):
                A, B = T(a), T(b); ax.plot([A[0], B[0]], [A[1], B[1]], color=col, lw=0.7)
        elif t in ("LWPOLYLINE", "POLYLINE"):
            pts = [tuple(p[:2]) for p in (e.get_points("xy") if t == "LWPOLYLINE" else [v.dxf.location for v in e.vertices])]
            if e.is_closed and pts: pts.append(pts[0])
            if any(inside(p) for p in pts):
                P = [T(p) for p in pts]; ax.plot([p[0] for p in P], [p[1] for p in P], color=col, lw=0.7)
        elif t in ("ARC", "CIRCLE"):
            if inside(e.dxf.center, 60):
                pts = [tuple(p) for p in e.flattening(0.5)]
                P = [T(p) for p in pts]; ax.plot([p[0] for p in P], [p[1] for p in P], color=col, lw=0.6)
        elif t in ("TEXT", "MTEXT"):
            p = e.dxf.insert
            if inside(p):
                txt = e.plain_text() if t == "MTEXT" else e.dxf.text
                P = T(p); ax.text(P[0], P[1], txt, fontsize=6, color="purple")
    except Exception:
        pass

for e in msp:
    layer = e.dxf.layer
    if layer in hide: continue
    if e.dxftype() == "INSERT":
        ins = e.dxf.insert
        if not inside(ins, 80): continue
        for v in e.virtual_entities():
            lay = v.dxf.layer if v.dxf.layer != "0" else layer
            if v.dxftype() == "INSERT":
                for vv in v.virtual_entities(): draw(vv, lay)
            else:
                draw(v, lay)
        if layer in label_layers or "*" in label_layers:
            P = T(ins); ax.plot(*P, "r.", ms=4)
            ax.text(P[0], P[1], f"{e.dxf.handle}\n{e.dxf.name}", fontsize=6, color="red")
    else:
        draw(e, layer)

ax.set_aspect("equal"); ax.axis("off")
plt.tight_layout(); plt.savefig(out, dpi=110)
print("saved", out)
