"""Add the west-elevation windows to the floor plan (plan xref + A3.1 labels), and re-center the
two small elevation windows on their closets. Sheet frame = plan rotated +45deg."""
import math, ezdxf
from shapely.geometry import Polygon, box
from shapely.ops import unary_union
R = math.radians(45); T = (6616.34, -749.90)
OUT = "C:/Users/bletch/AppData/Local/Temp/claude/s/434151044925/scratchpad/awad_tools/out/"
def rot(p): return (p[0]*math.cos(R) - p[1]*math.sin(R), p[0]*math.sin(R) + p[1]*math.cos(R))
def inv(p): return (p[0]*math.cos(R) + p[1]*math.sin(R), -p[0]*math.sin(R) + p[1]*math.cos(R))
def P(p): q = inv(p); return f"{q[0]:.6f} {q[1]:.6f}"

COMMON = r'''
(defun log (s) (write-line s *LOG*) (princ (strcat "\n" s)))
(defun strip (d) (vl-remove-if '(lambda (g) (member (car g) '(-1 5 330 102 360))) d))
(defun setend (h which x y / e d g)
  (setq e (handent h) d (entget e) g (assoc which d))
  (entmod (subst (list which x y (if (cadddr g) (cadddr g) 0.0)) g d)) (entupd e)
  (log (strcat "SETEND " h " " (itoa which))))
(defun mkline (tmpl x1 y1 x2 y2 / d)
  (setq d (strip (entget (handent tmpl))))
  (setq d (subst (list 10 x1 y1 0.0) (assoc 10 d) d))
  (setq d (subst (list 11 x2 y2 0.0) (assoc 11 d) d))
  (if (entmake d) (setq *NL* (1+ *NL*)) (log (strcat "MKLINEFAIL from " tmpl))))
(defun mkwin (x y rotdeg xs)
  (if (entmake (list '(0 . "INSERT") '(2 . "AT3660H") '(8 . "A-ADDITION") (list 10 x y 0.0)
                     (cons 41 xs) '(42 . 1.0) '(43 . 1.0) (cons 50 (* pi (/ rotdeg 180.0)))))
      (setq *NW* (1+ *NW*)) (log "MKWINFAIL")))
(defun mvpt (h ox oy nx ny / e d n new)
  (setq e (handent h) d (entget e) n 0)
  (setq new (mapcar '(lambda (g)
      (if (and (member (car g) '(10 11 13 14)) (numberp (cadr g)) (< (distance (list (cadr g) (caddr g)) (list ox oy)) 0.05))
        (progn (setq n (1+ n)) (if (cdddr g) (list (car g) nx ny (cadddr g)) (list (car g) nx ny))) g)) d))
  (if (> n 0) (progn (entmod new) (entupd e)))
  (log (strcat "MVPT " h " moved=" (itoa n))))
(defun replace-path (h idx newpaths / e d head paths cur tail new)
  (setq e (handent h) d (entget e) head nil paths nil cur nil tail nil)
  (foreach g d
    (cond ((and (null paths) (null cur) (/= (car g) 92) (null tail)) (setq head (cons g head)))
          ((and (= (car g) 92) (null tail)) (if cur (setq paths (cons (reverse cur) paths))) (setq cur (list g)))
          ((and (= (car g) 75) (null tail)) (setq paths (cons (reverse cur) paths) cur nil tail (list g)))
          (tail (setq tail (cons g tail)))
          (T (setq cur (cons g cur)))))
  (setq paths (reverse paths) head (reverse head) tail (reverse tail))
  (setq paths (append (vl-remove (nth idx paths) paths)
    (mapcar '(lambda (pts) (append (list '(92 . 3) '(72 . 0) '(73 . 1) (cons 93 (length pts)))
                                   (mapcar '(lambda (p) (list 10 (car p) (cadr p))) pts) (list '(97 . 0)))) newpaths)))
  (setq head (subst (cons 91 (length paths)) (assoc 91 head) head))
  (setq new (append head (apply 'append paths) tail))
  (if (entmod new) (progn (entupd e) (log (strcat "HATCH " h " paths now " (itoa (length paths))))) (log (strcat "HATCHFAIL " h))))
(setq *NL* 0 *NW* 0)
'''

# ---------- geometry (sheet frame) ----------
GYM = [(3402.025, 3444.025), (3447.955, 3489.955), (3493.595, 3535.595)]   # from elevation x 5767.835.. via y = 3344.31 + (x - 5710.12)
SMALL = [(3605.31, 3623.31), (3667.81, 3685.81)]                           # centered in each closet (was ~sketch-symmetric)
XO, XI = 4369.73, 4364.23          # gym wall outer / inner face
MO, MI = 4321.73, 4316.23          # middle plane outer / inner face

L = [f'(setq *LOG* (open "{OUT}edit_planwin.log" "w"))', COMMON]
# gym wall: outer 1131D (3344.31->3595.31), inner 1131C (3349.81->3589.81)
L.append(f'(setend "1131D" 11 {P((XO, GYM[0][0]))})'); L.append(f'(setend "1131C" 11 {P((XI, GYM[0][0]))})')
segs = [(GYM[0][1], GYM[1][0]), (GYM[1][1], GYM[2][0])]
for a, b in segs + [(GYM[2][1], 3595.31)]: L.append(f'(mkline "1131D" {P((XO, a))} {P((XO, b))})')
for a, b in segs + [(GYM[2][1], 3589.81)]: L.append(f'(mkline "1131C" {P((XI, a))} {P((XI, b))})')
for a, b in GYM:
    for y in (a, b): L.append(f'(mkline "1131C" {P((XI, y))} {P((XO, y))})')
    L.append(f'(mkwin {P(((XO+XI)/2, (a+b)/2))} 45.0 1.0)')
# middle plane: outer 1133A (3595.31->3718.31); inner 11339 (3593.31->3635.31) and 13B1B (3640.81->3712.81)
L.append(f'(setend "1133A" 11 {P((MO, SMALL[0][0]))})')
L.append(f'(mkline "1133A" {P((MO, SMALL[0][1]))} {P((MO, SMALL[1][0]))})')
L.append(f'(mkline "1133A" {P((MO, SMALL[1][1]))} {P((MO, 3718.31))})')
L.append(f'(setend "11339" 11 {P((MI, SMALL[0][0]))})'); L.append(f'(mkline "11339" {P((MI, SMALL[0][1]))} {P((MI, 3635.31))})')
L.append(f'(setend "13B1B" 11 {P((MI, SMALL[1][0]))})'); L.append(f'(mkline "13B1B" {P((MI, SMALL[1][1]))} {P((MI, 3712.81))})')
for a, b in SMALL:
    for y in (a, b): L.append(f'(mkline "11339" {P((MI, y))} {P((MO, y))})')
    L.append(f'(mkwin {P(((MO+MI)/2, (a+b)/2))} 45.0 {18/42:.6f})')
L.append('(log (strcat "NEWLINES " (itoa *NL*) " WINDOWS " (itoa *NW*)))')

# hatch 13BED path 4: cut the openings out with shapely
doc = ezdxf.readfile("dxf/plan_v3.dxf"); h = doc.entitydb["13BED"]
ring = [rot(v) for v in h.paths[4].vertices]
assert any(abs(x - XO) < 0.01 for x, _ in ring), "path4 is not the gym wall ring"
poly = Polygon(ring)
cut = unary_union([box(XI - 0.6, a, XO + 0.6, b) for a, b in GYM] + [box(MI - 0.6, a, MO + 0.6, b) for a, b in SMALL])
res = poly.difference(cut)
geoms = list(res.geoms) if res.geom_type == "MultiPolygon" else [res]
newpaths = []
for g in geoms:
    pts = list(g.exterior.coords)[:-1]
    newpaths.append("(list\n" + "\n".join(f"(list {P(p)})" for p in pts) + ")")
print(f"path4 area {poly.area:.1f} -> {res.area:.1f} in {len(geoms)} pieces (removed {poly.area-res.area:.1f} sq in)")
L.append('(replace-path "13BED" 4 (list\n' + "\n".join(newpaths) + '))')
L += ['(close *LOG*)', '(setvar "FILEDIA" 1)', '_.QSAVE', f'(command "_.DXFOUT" "{OUT[:-4]}dxf/plan_v4.dxf" "_V" "2018" "16")', 'QUIT', 'Y']
open("edit_planwin.scr", "w").write("\n".join(l for l in "\n".join(L).splitlines() if not l.strip().startswith(";")) + "\n")

# ---------- A3.1 labels ----------
A = [f'(setq *LOG* (open "{OUT}edit_planwin_a31.log" "w"))', COMMON, r'''
(defun mklabel (tmpl x y attach txt / d)
  (setq d (strip (entget (handent tmpl))))
  (setq d (subst (list 10 x y 0.0) (assoc 10 d) d))
  (setq d (subst (cons 71 attach) (assoc 71 d) d))
  (setq d (subst (cons 1 txt) (assoc 1 d) d))
  (if (entmake d) (log (strcat "LABEL " txt)) (log "LABELFAIL")))''']
for a, b in GYM:
    A.append(f'(mklabel "CD8B" {4358.0+T[0]:.4f} {(a+b)/2+T[1]:.4f} 6 "(N) 3660 SH")')
for a, b in SMALL:
    A.append(f'(mklabel "CD8B" {4326.0+T[0]:.4f} {(a+b)/2+T[1]:.4f} 4 "(N) 1616")')
A += ['(close *LOG*)', '(setvar "FILEDIA" 1)', '_.QSAVE', '(setvar "CTAB" "A3.1 Ex Floor Plan")', '-EXPORT', 'P', 'C', 'N', OUT + 'A31_v7.pdf', 'QUIT', 'Y']
open("edit_planwin_a31.scr", "w").write("\n".join(l for l in "\n".join(A).splitlines() if not l.strip().startswith(";")) + "\n")

# ---------- elevation: re-center the small windows to match the plan ----------
E = [f'(setq *LOG* (open "{OUT}edit_elevwin.log" "w"))', COMMON, r'''
(defun shiftx (h dx / e d)
  (setq e (handent h) d (entget e))
  (entmod (mapcar '(lambda (g) (if (= (car g) 10) (list 10 (+ (cadr g) dx) (caddr g)) g)) d)) (entupd e)
  (log (strcat "SHIFT " h)))''']
for hs, old_x1, new_y1 in [(["1DB78", "1DB79", "1DB7A"], 5982.62, SMALL[0][0]), (["1DB7B", "1DB7C", "1DB7D"], 6044.62, SMALL[1][0])]:
    new_x1 = 5710.12 + (new_y1 - 3344.31); dx = new_x1 - old_x1
    for hh in hs: E.append(f'(shiftx "{hh}" {dx:.4f})')
    for y in (2316.05, 2334.05):
        for x in (old_x1, old_x1 + 18.0):
            E.append(f'(mvpt "1D36B" {x:.4f} {y:.4f} {x+dx:.4f} {y:.4f})')
    print(f"elevation small window {old_x1:.2f} -> {new_x1:.2f} (dx {dx:+.2f})")
E += ['(command "_.-HATCHEDIT" (handent "1D36B") "_P" "AR-SAND" "7" "0")',
      '(close *LOG*)', '(setvar "FILEDIA" 1)', '_.QSAVE', 'QUIT', 'Y']
open("edit_elevwin.scr", "w").write("\n".join(l for l in "\n".join(E).splitlines() if not l.strip().startswith(";")) + "\n")
print("scripts written")
