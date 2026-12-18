;;; ==================================================================
;;;  dimclear.lsp  --  dimension clearance check (playbook section 7b)
;;;
;;;  RULE: no dimension may overlap linework or cross into the drawn
;;;  objects. A dimension LINE may not run along or through an object
;;;  line, and its TEXT may not sit on any line. Extension lines are
;;;  exempt: they are meant to touch what they measure.
;;;
;;;  Usage (live, through autocad-legacy load_lisp_file / eval_lisp):
;;;    (dimclear:run "SD-CAB*,SD-WALL,SD-FLOOR,SD-SUBFLOOR" "SD-DIMS")
;;;      arg 1: wcmatch pattern of the OBJECT layers to test against
;;;      arg 2: wcmatch pattern of the dimension layers to check ("*" = all)
;;;    Returns a list of (dim-handle measurement ((kind hit-handle hit-layer) ...))
;;;    kind "DL" = the dimension line hits it, "TX" = the text hits it.
;;;    nil means every dimension is clear.
;;;
;;;  Model space only. Lines and lightweight polylines only (arcs and
;;;  circles are not tested; look at a check plot for those).
;;;  The dimension line is shortened 1.6 units at each end, so the
;;;  arrows and ticks landing on their own extension lines don't count.
;;;  Two lines closer than 0.06 and overlapping by more than 0.1 count
;;;  as running along each other.
;;;
;;;  A finding is a shortlist, not a verdict: look at a quiet check plot
;;;  before moving anything. Typical fixes, in order of preference:
;;;    1. a floor/finish line running under a kick dim: trim the line
;;;       1" short of the dimension;
;;;    2. a chain inside a wall or object: move the chain clear (3"
;;;       past the face at 3/4" scale);
;;;    3. text across an edge: slide the text along its own line (DIMTMOVE
;;;       flag 128), or move the dimension line into the open area;
;;;    4. a hidden adjustable-shelf line under a dim: break the shelf
;;;       line 1" clear of the dimension.
;;;  Never mask dimension text to make the finding go away.
;;;  Dimensions stay on the OUTSIDE of the run: a plan chain that crosses a
;;;  wall to reach its points is correct. Leave walls out of objpat on plans.
;;; ==================================================================

(vl-load-com)

(defun dimclear:pts (o / c r i)
 (setq c (vlax-get o 'Coordinates) r nil i 0)
 (while (< i (length c)) (setq r (cons (list (nth i c) (nth (1+ i) c)) r) i (+ i 2)))
 (reverse r))

(defun dimclear:segs (pat / ss i o p q r)
 (setq ss (ssget "_X" (list '(410 . "Model") '(0 . "LINE,LWPOLYLINE") (cons 8 pat))) i 0 r nil)
 (if ss
  (repeat (sslength ss)
   (setq o (vlax-ename->vla-object (ssname ss i)) i (1+ i))
   (if (= (vla-get-ObjectName o) "AcDbLine")
    (setq r (cons (list (car (vlax-get o 'StartPoint)) (cadr (vlax-get o 'StartPoint))
                        (car (vlax-get o 'EndPoint)) (cadr (vlax-get o 'EndPoint)) o) r))
    (progn
     (setq p (dimclear:pts o) q (car p))
     (foreach pt (cdr p) (setq r (cons (list (car q) (cadr q) (car pt) (cadr pt) o) r) q pt))
     (if (= (vla-get-Closed o) :vlax-true)
      (setq r (cons (list (car q) (cadr q) (car (car p)) (cadr (car p)) o) r)))))))
 r)

;; Liang-Barsky: does segment s cross the rectangle?
(defun dimclear:hitbox (s x0 y0 x1 y1 / dx dy t0 t1 ok pp qq k)
 (setq dx (- (caddr s) (car s)) dy (- (cadddr s) (cadr s)) t0 0.0 t1 1.0 ok T)
 (foreach pq (list (list (- dx) (- (car s) x0)) (list dx (- x1 (car s)))
                   (list (- dy) (- (cadr s) y0)) (list dy (- y1 (cadr s))))
  (setq pp (car pq) qq (cadr pq))
  (if ok
   (if (equal pp 0.0 1e-9)
    (if (< qq 0) (setq ok nil))
    (progn (setq k (/ qq pp))
     (if (< pp 0)
      (if (> k t1) (setq ok nil) (if (> k t0) (setq t0 k)))
      (if (< k t0) (setq ok nil) (if (< k t1) (setq t1 k))))))))
 ok)

(defun dimclear:or (ax ay bx by cx cy) (- (* (- bx ax) (- cy ay)) (* (- by ay) (- cx ax))))

(defun dimclear:cross (a b)
 (and (< (* (dimclear:or (car b) (cadr b) (caddr b) (cadddr b) (car a) (cadr a))
            (dimclear:or (car b) (cadr b) (caddr b) (cadddr b) (caddr a) (cadddr a))) -1e-6)
      (< (* (dimclear:or (car a) (cadr a) (caddr a) (cadddr a) (car b) (cadr b))
            (dimclear:or (car a) (cadr a) (caddr a) (cadddr a) (caddr b) (cadddr b))) -1e-6)))

(defun dimclear:along (a b)
 (cond
  ((and (equal (cadr a) (cadddr a) 0.01) (equal (cadr b) (cadddr b) 0.01) (equal (cadr a) (cadr b) 0.06))
   (> (- (min (max (car a) (caddr a)) (max (car b) (caddr b)))
         (max (min (car a) (caddr a)) (min (car b) (caddr b)))) 0.1))
  ((and (equal (car a) (caddr a) 0.01) (equal (car b) (caddr b) 0.01) (equal (car a) (car b) 0.06))
   (> (- (min (max (cadr a) (cadddr a)) (max (cadr b) (cadddr b)))
         (max (min (cadr a) (cadddr a)) (min (cadr b) (cadddr b)))) 0.1))))

(defun dimclear:near (s x0 y0 x1 y1)
 (and (< (min (car s) (caddr s)) x1) (> (max (car s) (caddr s)) x0)
      (< (min (cadr s) (cadddr s)) y1) (> (max (cadr s) (cadddr s)) y0)))

(defun dimclear:shrink (sg d / L ux uy)
 (setq L (distance (list (car sg) (cadr sg)) (list (caddr sg) (cadddr sg))))
 (if (> L (* 2.2 d))
  (progn (setq ux (/ (- (caddr sg) (car sg)) L) uy (/ (- (cadddr sg) (cadr sg)) L))
   (list (+ (car sg) (* d ux)) (+ (cadr sg) (* d uy)) (- (caddr sg) (* d ux)) (- (cadddr sg) (* d uy))))))

;; the dimension's own block: dimension-line segments (parallel to the
;; measurement) and the text box
(defun dimclear:parts (e / ed ang r a b sh)
 (setq ed (entget e) ang (cdr (assoc 50 ed)) r nil)
 (if (null ang) (setq ang 0.0))
 (vlax-for o (vla-Item (vla-get-Blocks (vla-get-ActiveDocument (vlax-get-acad-object))) (cdr (assoc 2 ed)))
  (cond
   ((= (vla-get-ObjectName o) "AcDbLine")
    (setq a (vlax-get o 'StartPoint) b (vlax-get o 'EndPoint))
    (if (and (< (abs (sin (- (angle a b) ang))) 0.05)
             (setq sh (dimclear:shrink (list (car a) (cadr a) (car b) (cadr b)) 1.6)))
     (setq r (cons (cons "DL" sh) r))))
   ((= (vla-get-ObjectName o) "AcDbMText")
    (vla-GetBoundingBox o 'a 'b)
    (setq a (vlax-safearray->list a) b (vlax-safearray->list b))
    (setq r (cons (list "TX" (+ (car a) 0.1) (+ (cadr a) 0.1) (- (car b) 0.1) (- (cadr b) 0.1)) r)))))
 r)

(defun dimclear:check (e segs / out sg)
 (setq out nil)
 (foreach p (dimclear:parts e)
  (setq sg (cdr p))
  (foreach s segs
   (if (if (= (car p) "DL")
        (and (dimclear:near s (- (min (car sg) (caddr sg)) 0.1) (- (min (cadr sg) (cadddr sg)) 0.1)
                              (+ (max (car sg) (caddr sg)) 0.1) (+ (max (cadr sg) (cadddr sg)) 0.1))
             (or (dimclear:cross sg s) (dimclear:along sg s)))
        (and (dimclear:near s (car sg) (cadr sg) (caddr sg) (cadddr sg))
             (dimclear:hitbox s (car sg) (cadr sg) (caddr sg) (cadddr sg))))
    (if (not (member (list (car p) (vla-get-Handle (nth 4 s)) (vla-get-Layer (nth 4 s))) out))
     (setq out (cons (list (car p) (vla-get-Handle (nth 4 s)) (vla-get-Layer (nth 4 s))) out))))))
 out)

(defun dimclear:run (objpat dimpat / segs ss i e c r)
 (setq segs (dimclear:segs objpat) r nil
       ss (ssget "_X" (list '(410 . "Model") '(0 . "DIMENSION") (cons 8 dimpat))) i 0)
 (if ss
  (repeat (sslength ss)
   (setq e (ssname ss i) i (1+ i) c (vl-catch-all-apply 'dimclear:check (list e segs)))
   (if (and c (not (vl-catch-all-error-p c)))
    (setq r (cons (list (cdr (assoc 5 (entget e))) (vla-get-Measurement (vlax-ename->vla-object e)) c) r)))))
 r)
