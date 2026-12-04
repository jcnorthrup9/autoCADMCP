"""Comment 3: west elevation windows in 20-X- Elevations.dwg."""
OUT = "C:/Users/bletch/AppData/Local/Temp/claude/s/434151044925/scratchpad/awad_tools/out/"
NORTH = ["1D20C"] + [f"1D{i:03X}" for i in range(0x20D, 0x21D)] + ["1D221"] + [f"1D{i:03X}" for i in range(0x222, 0x232)] \
        + ["1D232"] + [f"1D{i:03X}" for i in range(0x233, 0x243)]
DX = 5835.62 - (5012.10 + 5147.67) / 2          # center of west wall's left plane - center of north 3-gang
SLAB = 2226.05
HEAD_SMALL = SLAB + 108.0                        # 9'-0" header
S = 18.0                                         # 1'-6" x 1'-6"
SMALL_CX = [6022.62 - 31.0, 6022.62 + 31.0]      # symmetric in middle plane (5961.12-6084.12), per client sketch

L = [f'(setq *LOG* (open "{OUT}edit_windows.log" "w"))', r'''
(defun log (s) (write-line s *LOG*) (princ (strcat "\n" s)))
(defun shift (d dx / )
  (mapcar '(lambda (g) (if (and (member (car g) '(10 11)) (numberp (cadr g)))
                          (if (cdddr g) (list (car g) (+ (cadr g) dx) (caddr g) (cadddr g)) (list (car g) (+ (cadr g) dx) (caddr g)))
                          g)) d))
(defun copyh (h dx / e d)
  (setq e (handent h))
  (if (null e) (log (strcat "MISSING " h))
    (progn
      (setq d (vl-remove-if '(lambda (g) (member (car g) '(-1 5 330 102 360))) (entget e)))
      (if (entmake (shift d dx)) (setq *NCOPY* (1+ *NCOPY*)) (log (strcat "COPYFAIL " h))))))
(defun rect (lay col x1 y1 x2 y2)
  (entmake (list '(0 . "LWPOLYLINE") '(100 . "AcDbEntity") (cons 8 lay) (cons 62 col) '(100 . "AcDbPolyline")
                 '(90 . 4) '(70 . 1) (list 10 x1 y1) (list 10 x2 y1) (list 10 x2 y2) (list 10 x1 y2))))
(defun add-islands (h rects / e d head paths cur tail new np)
  (setq e (handent h) d (entget e) head nil paths nil cur nil tail nil)
  (foreach g d
    (cond ((and (null paths) (null cur) (/= (car g) 92) (null tail)) (setq head (cons g head)))
          ((and (= (car g) 92) (null tail)) (if cur (setq paths (cons (reverse cur) paths))) (setq cur (list g)))
          ((and (= (car g) 75) (null tail)) (setq paths (cons (reverse cur) paths) cur nil tail (list g)))
          (tail (setq tail (cons g tail)))
          (T (setq cur (cons g cur)))))
  (setq paths (reverse paths) head (reverse head) tail (reverse tail))
  (foreach r rects
    (setq paths (append paths (list (list '(92 . 2) '(72 . 0) '(73 . 1) '(93 . 4)
          (list 10 (nth 0 r) (nth 1 r)) (list 10 (nth 2 r) (nth 1 r)) (list 10 (nth 2 r) (nth 3 r)) (list 10 (nth 0 r) (nth 3 r)) '(97 . 0))))))
  (setq head (subst (cons 91 (length paths)) (assoc 91 head) head))
  (setq new (append head (apply 'append paths) tail))
  (if (entmod new) (progn (entupd e) (log (strcat "ISLANDS " h " paths now " (itoa (length paths)))))
    (log (strcat "ISLANDFAIL " h))))
(setq *NCOPY* 0)
''']
L.append('(log "== copy north 3-gang to west")')
for h in NORTH:
    L.append(f'(copyh "{h}" {DX:.4f})')
L.append(f'(log (strcat "COPIED " (itoa *NCOPY*) " of {len(NORTH)}"))')
# small windows: outer frame 18x18 + two inner frames (1.5" and 2.5" in), same layer/color as north window lines
L.append('(setq LAY (cdr (assoc 8 (entget (handent "1D20C")))) COL 7)')
islands = []
for cx in SMALL_CX:
    x1, x2, y2 = cx - S / 2, cx + S / 2, HEAD_SMALL
    y1 = y2 - S
    for off in (0.0, 1.5, 2.5):
        L.append(f'(rect LAY COL {x1+off:.4f} {y1+off:.4f} {x2-off:.4f} {y2-off:.4f})')
    islands.append((x1, y1, x2, y2))
L.append('(log "SMALL windows drawn: 2")')
for x0 in (5012.10, 5058.03, 5105.67):
    islands.append((x0 + DX, 2250.05, x0 + 42.0 + DX, 2322.05))
L.append('(add-islands "1D36B" (list ' + " ".join(f"(list {a:.4f} {b:.4f} {c:.4f} {d:.4f})" for a, b, c, d in islands) + '))')
L += ['(close *LOG*)', '(setvar "FILEDIA" 1)', '_.QSAVE',
      f'(command "_.DXFOUT" "{OUT[:-4]}dxf/elev_v1.dxf" "_V" "2018" "16")', 'QUIT', 'Y']
open("edit_windows.scr", "w").write("\n".join(l for l in "\n".join(L).splitlines() if not l.strip().startswith(";")) + "\n")
print("DX=%.4f  west 3-gang x %.2f-%.2f; small windows" % (DX, 5012.10 + DX, 5147.67 + DX), [(round(a, 2), round(c, 2), round(b, 2), round(d, 2)) for a, b, c, d in islands[:2]])
