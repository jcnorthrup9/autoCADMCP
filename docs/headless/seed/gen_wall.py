"""Comment 2: line up the (N) closet east wall with the (E) bedroom wall (rec-room face x=3905.23).
Closet east wall moves +14.5" (3887.23/3890.73 -> 3901.73/3905.23), chamfer + shelf outline move with it.
Writes edit_wall_plan.scr (xref) and edit_wall_a31.scr (A3.1 dims + labels)."""
import math, re
R = math.radians(45); DX = 14.5
T = (6616.34, -749.90)
def inv(p): x, y = p; return (x*math.cos(R) + y*math.sin(R), -x*math.sin(R) + y*math.cos(R))
OUT = "C:/Users/bletch/AppData/Local/Temp/claude/s/434151044925/scratchpad/awad_tools/out/"
COMMON = r'''
(defun log (s) (write-line s *LOG*) (princ (strcat "\n" s)))
(defun subpt (d ox oy nx ny / n new)
  (setq n 0)
  (setq new (mapcar '(lambda (g)
      (if (and (member (car g) '(10 11 13 14)) (numberp (cadr g))
               (< (distance (list (cadr g) (caddr g)) (list ox oy)) 0.05))
        (progn (setq n (1+ n)) (if (cdddr g) (list (car g) nx ny (cadddr g)) (list (car g) nx ny)))
        g)) d))
  (list n new))
(defun mvpt (h ox oy nx ny / e r)
  (setq e (handent h))
  (if (null e) (log (strcat "MISSING " h))
    (progn (setq r (subpt (entget e) ox oy nx ny))
      (if (> (car r) 0) (progn (entmod (cadr r)) (entupd e)))
      (log (strcat "MVPT " h " " (cdr (assoc 0 (entget e))) " moved=" (itoa (car r)))))))
(defun mvpoly (h ox oy nx ny / e v r tot)
  (setq e (handent h) v (entnext e) tot 0)
  (while (and v (= (cdr (assoc 0 (entget v))) "VERTEX"))
    (setq r (subpt (entget v) ox oy nx ny))
    (if (> (car r) 0) (progn (entmod (cadr r)) (setq tot (+ tot (car r)))))
    (setq v (entnext v)))
  (entupd e) (log (strcat "MVPOLY " h " moved=" (itoa tot))))
'''
def emit_plan():
    L = [f'(setq *LOG* (open "{OUT}edit_wall_plan.log" "w"))', COMMON, '(log "== wall align")']
    def mv(h, a, fn="mvpt"):
        b = (a[0] + DX, a[1]); o, n = inv(a), inv(b)
        L.append(f'({fn} "{h}" {o[0]:.6f} {o[1]:.6f} {n[0]:.6f} {n[1]:.6f})')
    # hatch first (associative; may already follow the lines)
    for p in [(3874.26, 3538.31), (3887.23, 3525.33), (3887.23, 3397.81), (3890.73, 3397.81), (3890.73, 3526.78), (3875.71, 3541.81)]:
        mv("13BED", p)
    for h, pts in [("1127E", [(3890.73, 3526.78), (3890.73, 3397.81)]), ("1127F", [(3887.23, 3525.33), (3887.23, 3397.81)]),
                   ("11281", [(3875.71, 3541.81), (3890.73, 3526.78)]), ("11282", [(3874.26, 3538.31), (3887.23, 3525.33)]),
                   ("112DA", [(3875.71, 3541.81)]), ("112DB", [(3874.26, 3538.31)]),
                   ("11276", [(3890.73, 3397.81)]), ("11278", [(3887.23, 3397.81)])]:
        for p in pts: mv(h, p)
    for p in [(3874.27, 3409.39), (3874.27, 3520.55), (3870.57, 3524.25)]:
        mv("113A1", p, "mvpoly")
    L += ['(close *LOG*)', '(setvar "FILEDIA" 1)', '_.QSAVE', 'QUIT', 'Y']
    return L

def emit_a31():
    L = [f'(setq *LOG* (open "{OUT}edit_wall_a31.log" "w"))', COMMON, '(log "== A3.1 dims/labels")']
    def mv(h, a, d=(DX, 0)):
        o = (a[0] + T[0], a[1] + T[1]); n = (o[0] + d[0], o[1] + d[1])
        L.append(f'(mvpt "{h}" {o[0]:.4f} {o[1]:.4f} {n[0]:.4f} {n[1]:.4f})')
    mv("CA15", (3887.23, 3397.81)); mv("CA2D", (3887.23, 3397.81))
    mv("CABF", (3890.73, 3392.31)); mv("CABF", (3890.73, 3526.78))
    mv("CAD7", (3890.73, 3526.78)); mv("CAD7", (3875.70, 3541.81))
    mv("CAF3", (3875.70, 3541.81))
    mv("CB0B", (3875.70, 3556.60)); mv("CB0B", (3875.70, 3541.81))
    mv("CB23", (3890.73, 3556.60)); mv("CB23", (3875.70, 3541.81)); mv("CB23", (3890.73, 3526.78))
    # labels: lower (N) CLOSET follows half the widening; middle (N) closet moves above the new door swing
    mv("C859", (3849.21, 3471.59), (DX / 2, 0))
    mv("C872", (4001.22, 3727.65), (6.51, 22.35))
    L += ['(close *LOG*)', '(setvar "FILEDIA" 1)', '_.QSAVE',
          '(setvar "CTAB" "A3.1 Ex Floor Plan")', '-EXPORT', 'P', 'C', 'N', OUT + 'A31_v2_wall.pdf', 'QUIT', 'Y']
    return L

for name, L in [("edit_wall_plan.scr", emit_plan()), ("edit_wall_a31.scr", emit_a31())]:
    txt = "\n".join(L) + "\n"
    txt = "\n".join(l for l in txt.splitlines() if not l.strip().startswith(";")) + "\n"
    open(name, "w").write(txt); print("wrote", name)
