"""Dump every entity (any layer) whose geometry touches a box in the 45deg sheet frame.
usage: python local.py dxf sx1 sy1 sx2 sy2   (sheet-frame box)"""
import sys, math, ezdxf
R = math.radians(45)
def rot(p): return (round(p[0]*math.cos(R) - p[1]*math.sin(R), 2), round(p[0]*math.sin(R) + p[1]*math.cos(R), 2))
f = sys.argv[1]; bx1, by1, bx2, by2 = map(float, sys.argv[2:6])
def inb(p): return bx1 <= p[0] <= bx2 and by1 <= p[1] <= by2
msp = ezdxf.readfile(f).modelspace()
for e in msp:
    t = e.dxftype(); pts = []
    try:
        if t == "LINE": pts = [e.dxf.start, e.dxf.end]
        elif t == "LWPOLYLINE": pts = [p for p in e.get_points("xy")]
        elif t == "POLYLINE": pts = [v.dxf.location for v in e.vertices]
        elif t in ("SOLID", "TRACE", "3DFACE"): pts = [e.dxf.vtx0, e.dxf.vtx1, e.dxf.vtx2, e.dxf.vtx3]
        elif t == "HATCH":
            for path in e.paths:
                if hasattr(path, "vertices"): pts += [v for v in path.vertices]
                else:
                    for ed in path.edges:
                        if hasattr(ed, "start"): pts += [ed.start, ed.end]
        elif t in ("ARC", "CIRCLE"): pts = [e.dxf.center]
        elif t in ("INSERT", "TEXT", "MTEXT"): pts = [e.dxf.insert]
    except Exception as ex:
        continue
    P = [rot(p) for p in pts]
    if any(inb(p) for p in P):
        extra = e.dxf.name if t == "INSERT" else ""
        print(f"{e.dxf.handle:>6} {t:<10} {e.dxf.layer:<22} {extra} {P if len(P) <= 8 else P[:8] + ['...%d pts' % len(P)]}")
