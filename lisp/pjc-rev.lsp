;;; ==================================================================
;;;  pjc-rev.lsp  --  PJC revision clouds, deltas and title-block row
;;;
;;;  One file, used two ways (docs/headless/REVISIONS.md in autoCADMCP):
;;;    GUI:      APPLOAD it, then run PJCREV on the sheet's layout.
;;;    Headless: cad_plan(backend="headless", lisp=["pjc-rev.lsp"], code=...)
;;;              and call (pjcrev:run n desc date layout mode boxes).
;;;
;;;  (pjcrev:run n desc date layout mode boxes)
;;;    n       revision number, an integer >= 1
;;;    desc    description; written in caps
;;;    date    "M/D/YYYY"
;;;    layout  the layout's name
;;;    mode    "clouds" or "whole"
;;;    boxes   for "clouds": a list of (x0 y0 x1 y1) in sheet inches,
;;;            measured from the sheet's lower-left corner, already
;;;            grouped and padded.  Ignored for "whole".
;;;
;;;  Layers: each cloud and the delta beside it go on REV CLOUD n, so
;;;  they turn off together when revision n+1 is drawn.  REV n holds
;;;  only the title-block row (delta, description, date) and stays on.
;;;  Returns T when it drew, nil when it refused.  Every record goes to
;;;  cklog when that is defined (headless), else to the command line,
;;;  as PJCREV|<kind>|...  A refusal is PJCREV|REFUSED|<reason>.
;;;
;;;  Everything is checked before anything is drawn, so a refusal leaves
;;;  the drawing untouched.  Running twice refuses: the row for n exists.
;;;
;;;  The title-block table is located, not assumed: the "Revision/Issue",
;;;  "No." and "Date" header texts in the layout's title block (a block
;;;  or an xref), then the block's own grid lines give the row pitch, the
;;;  number of rows and the three cells.  That covers both PJC layouts:
;;;    current (headers rotated 90, rows step +x, 7 rows) and
;;;    older   (headers at 0, rows step -y, 2 rows on Crist).
;;;  The drawing area is the title block's inner border, left of the
;;;  title-block column.
;;;
;;;  No ActiveX and no interactive commands on the pjcrev:run path, so
;;;  accoreconsole can run it.  Lines stay under 134 characters, and
;;;  there are no comments after code on a line.
;;; ==================================================================
;;
;; ---- settings ----------------------------------------------------
;; REVCLOUD's Normal-style bulge (110.9 degree arcs).
(setq pjcrev:*bulge* 0.520567)
;; Cloud arc chord, its allowed range, and the whole-sheet chord.
(setq pjcrev:*chord* 0.5 pjcrev:*chord-lo* 0.375 pjcrev:*chord-hi* 0.625)
(setq pjcrev:*whole-chord* 0.25)
;; How far the whole-sheet cloud sits inside the drawing border.
(setq pjcrev:*whole-inset* 0.3)
;; Row text: style and height (paper inches, before title-block scale).
(setq pjcrev:*style* "Arial Baltic" pjcrev:*text-h* 0.125)
;;
;; ---- small helpers -----------------------------------------------
(defun pjcrev:log (s)
  (if cklog (cklog (strcat "PJCREV|" s)) (princ (strcat "\nPJCREV|" s)))
  s)
(defun pjcrev:refuse (s) (pjcrev:log (strcat "REFUSED|" s)) nil)
(defun pjcrev:r (x) (rtos x 2 4))
(defun pjcrev:pt (p) (strcat (pjcrev:r (car p)) "," (pjcrev:r (cadr p))))
(defun pjcrev:box-str (b)
  (strcat (pjcrev:r (nth 0 b)) "," (pjcrev:r (nth 1 b)) " " (pjcrev:r (nth 2 b)) "," (pjcrev:r (nth 3 b))))
(defun pjcrev:p3 (p) (list (car p) (cadr p) 0.0))
(defun pjcrev:near (a b tol) (< (abs (- a b)) tol))
(defun pjcrev:same-angle (a b) (and (< (abs (sin (- a b))) 1e-3) (> (cos (- a b)) 0.0)))
;; Unique ascending reals, merged within 1e-3.
(defun pjcrev:uniq (lst / out)
  (foreach a (vl-sort lst '<)
    (if (or (null out) (not (pjcrev:near a (car out) 1e-3))) (setq out (cons a out))))
  (reverse out))
;; The [lo hi] pair of a sorted list that brackets x.
(defun pjcrev:bracket (x lst / lo hi)
  (foreach a lst
    (if (<= a x) (setq lo a))
    (if (and (> a x) (null hi)) (setq hi a)))
  (if (and lo hi) (list lo hi)))
;; Plain upper-case text of a TEXT or MTEXT value: MTEXT codes stripped crudely.
(defun pjcrev:plain (s / i)
  (setq s (vl-string-trim " {}" s))
  (if (setq i (vl-string-position (ascii ";") s nil T)) (setq s (substr s (+ i 2))))
  (strcase (vl-string-trim " {}" s)))
(defun pjcrev:layout-p (lay / d)
  (and (setq d (dictsearch (namedobjdict) "ACAD_LAYOUT")) (dictsearch (cdr (assoc -1 d)) lay)))
(defun pjcrev:cur-layer-p (name) (= (strcase name) (strcase (getvar "CLAYER"))))
;;
;; ---- table frame: u runs along the header text, v steps across rows
;; th is the header rotation: v = u rotated -90 degrees.
(defun pjcrev:uv (p th)
  (list (+ (* (car p) (cos th)) (* (cadr p) (sin th)))
        (- (* (car p) (sin th)) (* (cadr p) (cos th)))))
(defun pjcrev:xy (u v th)
  (list (+ (* u (cos th)) (* v (sin th))) (- (* u (sin th)) (* v (cos th)))))
;;
;; ---- title-block insert transform: block-local <-> paper ---------
(defun pjcrev:xform (ins / d bd)
  (setq d (entget ins) bd (entget (tblobjname "BLOCK" (cdr (assoc 2 d)))))
  (list (cdr (assoc 10 d)) (cdr (assoc 41 d)) (cdr (assoc 42 d)) (cdr (assoc 50 d)) (cdr (assoc 10 bd))))
(defun pjcrev:to-ps (p xf / b x y r)
  (setq b (nth 4 xf) r (nth 3 xf)
        x (* (nth 1 xf) (- (car p) (car b))) y (* (nth 2 xf) (- (cadr p) (cadr b))))
  (list (+ (car (car xf)) (- (* x (cos r)) (* y (sin r))))
        (+ (cadr (car xf)) (* x (sin r)) (* y (cos r)))))
(defun pjcrev:to-loc (p xf / b x y r)
  (setq b (nth 4 xf) r (- (nth 3 xf))
        x (- (car p) (car (car xf))) y (- (cadr p) (cadr (car xf))))
  (list (+ (car b) (/ (- (* x (cos r)) (* y (sin r))) (nth 1 xf)))
        (+ (cadr b) (/ (+ (* x (sin r)) (* y (cos r))) (nth 2 xf)))))
;;
;; ---- reading a block definition ----------------------------------
;; Straight segments of a block's LINEs and LWPOLYLINEs, block-local.
(defun pjcrev:segs (bn / e d out pts)
  (setq e (entnext (tblobjname "BLOCK" bn)))
  (while e
    (setq d (entget e))
    (cond
      ((= (cdr (assoc 0 d)) "LINE")
       (setq out (cons (list (cdr (assoc 10 d)) (cdr (assoc 11 d))) out)))
      ((= (cdr (assoc 0 d)) "LWPOLYLINE")
       (setq pts (mapcar 'cdr (vl-remove-if-not '(lambda (g) (= 10 (car g))) d)))
       (if (= 1 (logand 1 (cdr (assoc 70 d)))) (setq pts (append pts (list (car pts)))))
       (while (cdr pts)
         (setq out (cons (list (car pts) (cadr pts)) out) pts (cdr pts)))))
    (setq e (entnext e)))
  out)
(defun pjcrev:trot (d) (if (assoc 50 d) (cdr (assoc 50 d)) 0.0))
;; (key point rotation) for each table header text in a block.
(defun pjcrev:heads (bn / e d k out)
  (setq e (entnext (tblobjname "BLOCK" bn)))
  (while e
    (setq d (entget e))
    (if (member (cdr (assoc 0 d)) '("TEXT" "MTEXT"))
      (progn
        (setq k (pjcrev:plain (cdr (assoc 1 d))))
        (if (member k '("REVISION/ISSUE" "NO." "DATE"))
          (setq out (cons (list k (cdr (assoc 10 d)) (pjcrev:trot d)) out)))))
    (setq e (entnext e)))
  out)
;; Non-blank TEXT/MTEXT insertion points in a block, block-local.
(defun pjcrev:block-texts (bn / e d out)
  (setq e (entnext (tblobjname "BLOCK" bn)))
  (while e
    (setq d (entget e))
    (if (and (member (cdr (assoc 0 d)) '("TEXT" "MTEXT")) (/= "" (pjcrev:plain (cdr (assoc 1 d)))))
      (setq out (cons (cdr (assoc 10 d)) out)))
    (setq e (entnext e)))
  out)
;; The header of kind k with rotation th nearest to point p.
(defun pjcrev:nearest-head (k th p heads / best bd dd)
  (foreach h heads
    (if (and (= k (car h)) (pjcrev:same-angle th (caddr h)))
      (progn
        (setq dd (distance (pjcrev:p3 p) (pjcrev:p3 (cadr h))))
        (if (or (null bd) (< dd bd)) (setq bd dd best h)))))
  best)
;;
;; ---- paper-space entities of one layout --------------------------
(defun pjcrev:ps-ents (lay typ / ss i e out)
  (setq ss (ssget "_X" (list (cons 0 typ) '(67 . 1))) i 0)
  (while (and ss (< i (sslength ss)))
    (setq e (ssname ss i) i (1+ i))
    (if (= lay (cdr (assoc 410 (entget e)))) (setq out (cons e out))))
  out)
(defun pjcrev:attval (ins tag / a d v)
  (setq a (entnext ins))
  (while (and a (= "ATTRIB" (cdr (assoc 0 (setq d (entget a))))))
    (if (= (strcase tag) (strcase (cdr (assoc 2 d)))) (setq v (cdr (assoc 1 d))))
    (setq a (entnext a)))
  v)
;;
;; ---- locating the title block and its table ----------------------
;; The first paper-space INSERT on the layout whose definition holds a
;; "Revision/Issue" header.  Returns (insert-ename block-name heads).
(defun pjcrev:find-tb (lay / bn seen heads res)
  (foreach e (pjcrev:ps-ents lay "INSERT")
    (setq bn (cdr (assoc 2 (entget e))))
    (if (and (null res) (not (member bn seen)) (tblobjname "BLOCK" bn))
      (progn
        (setq seen (cons bn seen) heads (pjcrev:heads bn))
        (if (assoc "REVISION/ISSUE" heads) (setq res (list e bn heads))))))
  res)
;; The table, in block-local (u v) terms, or a string saying why not:
;; (th bounds pitch no-cell rev-cell date-cell)
;; bounds are the row boundaries in v; row k is [bound k-1, bound k].
(defun pjcrev:table (bn heads / rev no dt th segs vno uno vs b pitch out vc us a b2 c1 c2 c3)
  (setq rev (assoc "REVISION/ISSUE" heads) th (caddr rev)
        no (pjcrev:nearest-head "NO." th (cadr rev) heads)
        dt (pjcrev:nearest-head "DATE" th (cadr rev) heads))
  (cond
    ((null no) "no \"No.\" header beside \"Revision/Issue\" in the title block")
    ((null dt) "no \"Date\" header beside \"Revision/Issue\" in the title block")
    (T
     (setq segs (mapcar '(lambda (s) (list (pjcrev:uv (car s) th) (pjcrev:uv (cadr s) th))) (pjcrev:segs bn))
           uno (car (pjcrev:uv (cadr no) th)) vno (cadr (pjcrev:uv (cadr no) th)))
     (foreach s segs
       (if (and (pjcrev:near (cadr (car s)) (cadr (cadr s)) 1e-4)
                (<= (- (min (car (car s)) (car (cadr s))) 1e-4) uno (+ (max (car (car s)) (car (cadr s))) 1e-4))
                (> (cadr (car s)) (+ vno 1e-3)))
         (setq vs (cons (cadr (car s)) vs))))
     (setq vs (pjcrev:uniq vs))
     (if (>= (length vs) 2) (setq pitch (- (cadr vs) (car vs))))
     (cond
       ((< (length vs) 2) "found the table headers but no row lines after them")
       ((> (- (car vs) vno) 0.6) "the first row line is not next to the \"No.\" header")
       ((or (< pitch 0.2) (> pitch 0.6)) (strcat "row pitch " (pjcrev:r pitch) " is not a title-block row"))
       (T
        (setq out (list (car vs)) vs (cdr vs))
        (while (and vs (pjcrev:near (- (car vs) (car out)) pitch 0.02))
          (setq out (cons (car vs) out) vs (cdr vs)))
        (setq out (reverse out) vc (/ (+ (car out) (cadr out)) 2.0))
        (foreach s segs
          (if (and (pjcrev:near (car (car s)) (car (cadr s)) 1e-4)
                   (<= (- (min (cadr (car s)) (cadr (cadr s))) 1e-4) vc (+ (max (cadr (car s)) (cadr (cadr s))) 1e-4)))
            (setq us (cons (car (car s)) us))))
        (setq us (pjcrev:uniq us)
              c1 (pjcrev:bracket uno us)
              c2 (pjcrev:bracket (car (pjcrev:uv (cadr rev) th)) us)
              c3 (pjcrev:bracket (car (pjcrev:uv (cadr dt) th)) us))
        (if (and c1 c2 c3)
          (list th out pitch c1 c2 c3)
          "could not find the No./Revision/Date cell lines of the table"))))))
;; Row number (1-based) holding block-local point p, or nil.
(defun pjcrev:row-of (p tbl / uv b k res)
  (setq uv (pjcrev:uv p (nth 0 tbl)) b (nth 1 tbl) k 1)
  (if (and (<= (- (car (nth 3 tbl)) 0.05) (car uv) (+ (cadr (nth 5 tbl)) 0.05))
           (< (car b) (cadr uv) (last b)))
    (while (cdr b)
      (if (< (car b) (cadr uv) (cadr b)) (setq res k))
      (setq b (cdr b) k (1+ k))))
  res)
;;
;; ---- the drawing area --------------------------------------------
;; The inner border left of the title-block column, block-local:
;; (x0 y0 x1 y1), or nil.
(defun pjcrev:frame (bn / segs xs ys x0 x1 y0 y1 w h l r bt tp mx p q)
  (setq segs (pjcrev:segs bn))
  (foreach s segs
    (setq xs (cons (car (car s)) (cons (car (cadr s)) xs)) ys (cons (cadr (car s)) (cons (cadr (cadr s)) ys))))
  (if xs
    (progn
      (setq x0 (apply 'min xs) x1 (apply 'max xs) y0 (apply 'min ys) y1 (apply 'max ys)
            w (- x1 x0) h (- y1 y0) mx (/ (+ x0 x1) 2.0))
      (foreach s segs
        (setq p (car s) q (cadr s))
        (if (and (pjcrev:near (car p) (car q) 1e-4) (> (abs (- (cadr p) (cadr q))) (* 0.8 h)))
          (progn
            (if (and (> (car p) (+ x0 0.01)) (or (null l) (< (car p) l))) (setq l (car p)))
            (if (and (> (car p) mx) (or (null r) (< (car p) r))) (setq r (car p)))))
        (if (and (pjcrev:near (cadr p) (cadr q) 1e-4) (> (abs (- (car p) (car q))) (* 0.8 w)))
          (progn
            (if (and (> (cadr p) (+ y0 0.01)) (or (null bt) (< (cadr p) bt))) (setq bt (cadr p)))
            (if (and (< (cadr p) (- y1 0.01)) (or (null tp) (> (cadr p) tp))) (setq tp (cadr p))))))
      (if (and l r bt tp (< l r) (< bt tp)) (list l bt r tp)))))
;; The sheet's lower-left corner, block-local: where sheet inches start.
(defun pjcrev:origin (bn / xs ys)
  (foreach s (pjcrev:segs bn)
    (setq xs (cons (car (car s)) (cons (car (cadr s)) xs)) ys (cons (cadr (car s)) (cons (cadr (cadr s)) ys))))
  (if xs (list (apply 'min xs) (apply 'min ys)) '(0.0 0.0)))
;; A block-local rectangle to paper space, as (x0 y0 x1 y1).
(defun pjcrev:rect-ps (x0 y0 x1 y1 xf / pts xs ys)
  (setq pts (mapcar '(lambda (p) (pjcrev:to-ps p xf)) (list (list x0 y0) (list x1 y0) (list x1 y1) (list x0 y1)))
        xs (mapcar 'car pts) ys (mapcar 'cadr pts))
  (list (apply 'min xs) (apply 'min ys) (apply 'max xs) (apply 'max ys)))
;;
;; ---- state: everything checked before drawing --------------------
;; Returns an association list, or a string saying why not.
(defun pjcrev:state (lay / tb xf tbl fr rows k v e)
  (cond
    ((= (strcase lay) "MODEL") "the revision goes in a layout, not Model")
    ((not (pjcrev:layout-p lay)) (strcat "no layout named \"" lay "\""))
    ((null (setq tb (pjcrev:find-tb lay)))
     (strcat "no title block with a \"Revision/Issue\" table on layout \"" lay "\" (xref unloaded?)"))
    ((= 'STR (type (setq tbl (pjcrev:table (cadr tb) (caddr tb))))) tbl)
    (T
     (setq xf (pjcrev:xform (car tb)) fr (pjcrev:frame (cadr tb)))
     (foreach e (pjcrev:ps-ents lay "INSERT")
       (if (= "DELTA" (strcase (cdr (assoc 2 (entget e)))))
         (if (setq k (pjcrev:row-of (pjcrev:to-loc (cdr (assoc 10 (entget e))) xf) tbl))
           (setq rows (cons (list k (pjcrev:attval e "1")) rows)))))
     (foreach typ '("TEXT" "MTEXT")
       (foreach e (pjcrev:ps-ents lay typ)
         (if (/= "" (pjcrev:plain (cdr (assoc 1 (entget e)))))
           (if (setq k (pjcrev:row-of (pjcrev:to-loc (cdr (assoc 10 (entget e))) xf) tbl))
             (setq rows (cons (list k nil) rows))))))
     (foreach p (pjcrev:block-texts (cadr tb))
       (if (setq k (pjcrev:row-of p tbl)) (setq rows (cons (list k nil) rows))))
     (list (cons 'tb tb) (cons 'xf xf) (cons 'tbl tbl) (cons 'frame fr) (cons 'rows rows)
           (cons 'origin (pjcrev:origin (cadr tb)))))))
(defun pjcrev:nrows (st) (1- (length (nth 1 (cdr (assoc 'tbl st))))))
(defun pjcrev:free-row (st / k used)
  (setq used (mapcar 'car (cdr (assoc 'rows st))) k 1)
  (while (and (<= k (pjcrev:nrows st)) (member k used)) (setq k (1+ k)))
  (if (<= k (pjcrev:nrows st)) k))
(defun pjcrev:row-with (st n / res)
  (foreach r (cdr (assoc 'rows st))
    (if (and (cadr r) (= (atoi (cadr r)) n)) (setq res (car r))))
  res)
(defun pjcrev:next-n (st / m)
  (setq m 0)
  (foreach r (cdr (assoc 'rows st)) (if (cadr r) (setq m (max m (atoi (cadr r))))))
  (1+ m))
;;
;; ---- drawing: layers, style, Delta block --------------------------
(defun pjcrev:layer (name / e d)
  (if (setq e (tblobjname "LAYER" name))
    (if (not (pjcrev:cur-layer-p name))
      (progn
        (setq d (entget e))
        (if (< (cdr (assoc 62 d)) 0)
          (progn (setq d (subst (cons 62 (abs (cdr (assoc 62 d)))) (assoc 62 d) d)) (pjcrev:log (strcat "LAYER|on|" name))))
        (if (= 1 (logand 1 (cdr (assoc 70 d))))
          (progn (setq d (subst (cons 70 (- (cdr (assoc 70 d)) 1)) (assoc 70 d) d)) (pjcrev:log (strcat "LAYER|thawed|" name))))
        (if (and (assoc 290 d) (= 0 (cdr (assoc 290 d))))
          (progn (setq d (subst '(290 . 1) (assoc 290 d) d)) (pjcrev:log (strcat "LAYER|plot|" name))))
        (entmod d)))
    (progn
      (entmake (list '(0 . "LAYER") '(100 . "AcDbSymbolTableRecord") '(100 . "AcDbLayerTableRecord")
                     (cons 2 name) '(70 . 0) '(62 . 7) '(6 . "Continuous") '(290 . 1)))
      (pjcrev:log (strcat "LAYER|made|" name)))))
(defun pjcrev:layer-off (name / e d)
  (if (setq e (tblobjname "LAYER" name))
    (progn
      (setq d (entget e))
      (cond
        ((pjcrev:cur-layer-p name) (pjcrev:log (strcat "LAYER|left on, it is current|" name)))
        ((> (cdr (assoc 62 d)) 0)
         (entmod (subst (cons 62 (- (cdr (assoc 62 d)))) (assoc 62 d) d))
         (pjcrev:log (strcat "LAYER|off|" name)))))))
(defun pjcrev:style ()
  (if (not (tblsearch "STYLE" pjcrev:*style*))
    (progn
      (entmake (list '(0 . "STYLE") '(100 . "AcDbSymbolTableRecord") '(100 . "AcDbTextStyleTableRecord")
                     (cons 2 pjcrev:*style*) '(70 . 0) '(40 . 0.0) '(41 . 1.0) '(50 . 0.0) '(71 . 0)
                     '(42 . 0.2) '(3 . "arial.ttf") '(4 . "")))
      (pjcrev:log (strcat "STYLE|made|" pjcrev:*style*)))))
;; Ajit's Delta, with its entities on layer 0 so each insert takes the
;; layer of its revision.  (The sheet template has no Delta block.)
(defun pjcrev:delta-block ()
  (if (not (tblsearch "BLOCK" "Delta"))
    (progn
      (entmake '((0 . "BLOCK") (2 . "Delta") (70 . 2) (10 0.0 0.0 0.0)))
      (entmake '((0 . "LINE") (8 . "0") (10 0.0 0.0 0.0) (11 0.5 0.0 0.0)))
      (entmake '((0 . "LINE") (8 . "0") (10 0.0 0.0 0.0) (11 0.25 0.433013 0.0)))
      (entmake '((0 . "LINE") (8 . "0") (10 0.25 0.433013 0.0) (11 0.5 0.0 0.0)))
      (entmake (list '(0 . "ATTDEF") '(8 . "0") '(10 0.142833 0.0411895 0.0) '(40 . 0.25) '(1 . "1")
                     '(50 . 0.0) '(41 . 1.0) (cons 7 pjcrev:*style*) '(72 . 1) '(11 0.239951 0.0411895 0.0)
                     '(3 . "XX") '(2 . "1") '(70 . 0) '(74 . 0)))
      (if (entmake '((0 . "ENDBLK")))
        (pjcrev:log "BLOCK|made|Delta")
        (pjcrev:log "BLOCK|FAILED|Delta")))))
;; Layers that Delta's own entities draw on (not 0) and that are off or
;; frozen.  On Awad the block's lines are on REV 1, which was off, so every
;; delta showed only its number.  pjcrev:draw turns REV 1..n on (the
;; title-block rows are permanent), so this should only fire when a REV
;; layer is the current layer.  The block itself is never edited.
(defun pjcrev:delta-hidden (/ e d ln ld out)
  (setq e (entnext (tblobjname "BLOCK" "Delta")))
  (while e
    (setq d (entget e) ln (cdr (assoc 8 d)))
    (if (and (/= ln "0") (not (member ln out)) (setq ld (tblsearch "LAYER" ln))
             (or (< (cdr (assoc 62 ld)) 0) (= 1 (logand 1 (cdr (assoc 70 ld))))))
      (setq out (cons ln out)))
    (setq e (entnext e)))
  out)
;;
;; ---- drawing: entities --------------------------------------------
;; A point of a block definition, placed by an insert at pt/sc/rot.
(defun pjcrev:place (q pt sc rot)
  (list (+ (car pt) (* sc (- (* (car q) (cos rot)) (* (cadr q) (sin rot)))))
        (+ (cadr pt) (* sc (+ (* (car q) (sin rot)) (* (cadr q) (cos rot)))))
        0.0))
;; INSERT Delta with its attributes; tag "1" gets n.  Returns the insert.
(defun pjcrev:delta (pt sc rot n lay layer / e d atts ins)
  (setq e (entnext (tblobjname "BLOCK" "Delta")))
  (while e
    (if (= "ATTDEF" (cdr (assoc 0 (setq d (entget e))))) (setq atts (cons d atts)))
    (setq e (entnext e)))
  (entmake (append (list '(0 . "INSERT") '(100 . "AcDbEntity") '(67 . 1) (cons 410 lay) (cons 8 layer)
                         '(100 . "AcDbBlockReference"))
                   (if atts '((66 . 1)))
                   (list '(2 . "Delta") (cons 10 (pjcrev:p3 pt)) (cons 41 sc) (cons 42 sc) (cons 43 sc) (cons 50 rot))))
  (foreach a (reverse atts)
    (entmake (list '(0 . "ATTRIB") '(67 . 1) (cons 8 layer)
                   (cons 10 (pjcrev:place (cdr (assoc 10 a)) pt sc rot)) (cons 40 (* sc (cdr (assoc 40 a))))
                   (cons 1 (if (= "1" (cdr (assoc 2 a))) (itoa n) (cdr (assoc 1 a))))
                   (cons 2 (cdr (assoc 2 a))) '(70 . 0) (cons 50 (+ rot (pjcrev:trot a)))
                   (cons 41 (cdr (assoc 41 a))) (cons 7 (cdr (assoc 7 a))) (cons 72 (cdr (assoc 72 a)))
                   (cons 11 (pjcrev:place (cdr (assoc 11 a)) pt sc rot)) (cons 74 (cdr (assoc 74 a))))))
  (if atts (entmake (list '(0 . "SEQEND") (cons 8 layer))))
  (setq ins (entlast))
  (if (and ins (= "INSERT" (cdr (assoc 0 (entget ins)))) (= lay (cdr (assoc 410 (entget ins)))))
    ins
    (progn (pjcrev:log (strcat "ERROR|Delta insert did not land on " lay)) nil)))
;; Single-line TEXT; squeezed (width factor) to fit maxw when given.
(defun pjcrev:text (p h s rot hj vj lay layer maxw / el bx w)
  (setq el (list '(0 . "TEXT") '(100 . "AcDbEntity") '(67 . 1) (cons 410 lay) (cons 8 layer)
                 '(100 . "AcDbText") (cons 10 (pjcrev:p3 p)) (cons 40 h) (cons 1 s) (cons 50 rot)
                 '(41 . 1.0) (cons 7 pjcrev:*style*) (cons 72 hj) (cons 11 (pjcrev:p3 p))
                 '(100 . "AcDbText") (cons 73 vj)))
  (if (and maxw (setq bx (textbox (list (cons 1 s) (cons 40 h) (cons 7 pjcrev:*style*) '(41 . 1.0)))))
    (progn
      (setq w (- (car (cadr bx)) (car (car bx))))
      (if (> w maxw)
        (progn
          (setq el (subst (cons 41 (max 0.5 (/ maxw w))) '(41 . 1.0) el))
          (pjcrev:log (strcat "TEXT|squeezed|" s "|width " (pjcrev:r (max 0.5 (/ maxw w)))))))))
  (entmake el))
;; Arcs per side: about chord long, kept within [lo hi] where possible.
(defun pjcrev:nseg (len chord lo hi / n)
  (setq n (max 1 (fix (+ 0.5 (/ len chord)))))
  (if (> (/ len n) hi) (setq n (1+ n)))
  (if (and (> n 1) (< (/ len n) lo)) (setq n (1- n)))
  n)
;; A closed revision cloud: counter-clockwise with positive bulges, so
;; every arc bulges outward, as REVCLOUD's Normal style draws it.
(defun pjcrev:cloud (x0 y0 x1 y1 chord lo hi lay layer / cs a b n j pts el)
  (setq cs (list (list x0 y0) (list x1 y0) (list x1 y1) (list x0 y1)))
  (setq cs (append cs (list (car cs))))
  (while (cdr cs)
    (setq a (car cs) b (cadr cs) n (pjcrev:nseg (distance a b) chord lo hi) j 0)
    (while (< j n)
      (setq pts (cons (list (+ (car a) (* (/ j (float n)) (- (car b) (car a))))
                            (+ (cadr a) (* (/ j (float n)) (- (cadr b) (cadr a))))) pts)
            j (1+ j)))
    (setq cs (cdr cs)))
  (setq el nil)
  (foreach p pts (setq el (cons (cons 10 p) (cons (cons 42 pjcrev:*bulge*) el))))
  (entmake (append (list '(0 . "LWPOLYLINE") '(100 . "AcDbEntity") '(67 . 1) (cons 410 lay) (cons 8 layer)
                         '(100 . "AcDbPolyline") (cons 90 (length pts)) '(70 . 1))
                   el)))
;; Where a cloud's delta goes: outside the top-left corner, else the
;; other corners, inside the drawing area fr (x0 y0 x1 y1).
(defun pjcrev:delta-spot (b fr / g w h m cands res)
  (setq g 0.1 w 0.5 h 0.433013 m 0.05
        cands (list (list (- (nth 0 b) g w) (+ (nth 3 b) g)) (list (+ (nth 2 b) g) (+ (nth 3 b) g))
                    (list (- (nth 0 b) g w) (- (nth 1 b) g h)) (list (+ (nth 2 b) g) (- (nth 1 b) g h))))
  (foreach c cands
    (if (and (null res) (>= (car c) (+ (nth 0 fr) m)) (<= (+ (car c) w) (- (nth 2 fr) m))
             (>= (cadr c) (+ (nth 1 fr) m)) (<= (+ (cadr c) h) (- (nth 3 fr) m)))
      (setq res c)))
  (if (null res)
    (setq res (list (max (+ (nth 0 fr) m) (min (car (car cands)) (- (nth 2 fr) m w)))
                    (max (+ (nth 1 fr) m) (min (cadr (car cands)) (- (nth 3 fr) m h))))))
  res)
;;
;; ---- the entry point ----------------------------------------------
(defun pjcrev:run (n desc date lay mode boxes / st row fr r)
  (setq mode (if (= 'STR (type mode)) (strcase mode) ""))
  (pjcrev:log (strcat "START|n=" (if (= 'INT (type n)) (itoa n) "?") "|layout=" (if (= 'STR (type lay)) lay "?")
                      "|mode=" mode "|boxes=" (itoa (if (listp boxes) (length boxes) 0))))
  (cond
    ((not (and (= 'INT (type n)) (> n 0))) (pjcrev:refuse "n must be a whole number from 1"))
    ((not (and (= 'STR (type desc)) (/= "" (vl-string-trim " " desc)))) (pjcrev:refuse "no description"))
    ((not (and (= 'STR (type date)) (wcmatch date "#*/#*/####"))) (pjcrev:refuse "date must be M/D/YYYY"))
    ((not (= 'STR (type lay))) (pjcrev:refuse "layout must be a name"))
    ((not (member mode '("CLOUDS" "WHOLE"))) (pjcrev:refuse "mode must be \"clouds\" or \"whole\""))
    ((and (= mode "CLOUDS") (not (vl-every '(lambda (b) (and (listp b) (= 4 (length b)) (vl-every 'numberp b)))
                                            (if (listp boxes) boxes '(nil)))))
     (pjcrev:refuse "boxes must be a list of (x0 y0 x1 y1)"))
    ((= 'STR (type (setq st (pjcrev:state lay)))) (pjcrev:refuse st))
    ((setq r (pjcrev:row-with st n))
     (pjcrev:refuse (strcat "revision " (itoa n) " already has row " (itoa r) " in the title block")))
    ((null (setq row (pjcrev:free-row st)))
     (pjcrev:refuse (strcat "the title-block table is full (" (itoa (pjcrev:nrows st)) " rows)")))
    ((and (= mode "WHOLE") (null (cdr (assoc 'frame st))))
     (pjcrev:refuse "could not measure the drawing border for a whole-sheet cloud"))
    (T
     (setq r (vl-catch-all-apply 'pjcrev:draw (list st row n (strcase desc) date lay mode boxes)))
     (if (vl-catch-all-error-p r)
       (progn (pjcrev:log (strcat "ERROR|" (vl-catch-all-error-message r))) nil)
       r))))
;; The writing half of pjcrev:run.  st has been checked.
(defun pjcrev:draw (st row n desc date lay mode boxes / tb xf tbl fr th b vc u v k ctab lr lc sc
                    rot p cnt fx bx m o bb)
  (setq tb (cdr (assoc 'tb st)) xf (cdr (assoc 'xf st)) tbl (cdr (assoc 'tbl st)) fx (cdr (assoc 'frame st))
        th (nth 0 tbl) b (nth 1 tbl) lr (strcat "REV " (itoa n)) lc (strcat "REV CLOUD " (itoa n))
        sc (nth 1 xf) rot (+ th (nth 3 xf)) ctab (getvar "CTAB") o (cdr (assoc 'origin st)))
  (pjcrev:log (strcat "TABLE|block=" (cadr tb) "|rot=" (pjcrev:r (* 180.0 (/ th pi))) "|rows="
                      (itoa (pjcrev:nrows st)) "|pitch=" (pjcrev:r (nth 2 tbl)) "|row=" (itoa row)))
  (if fx
    (setq fr (pjcrev:rect-ps (nth 0 fx) (nth 1 fx) (nth 2 fx) (nth 3 fx) xf))
    (progn
      (setq fr (pjcrev:rect-ps 0.5 0.5 32.0 23.5 xf))
      (pjcrev:log "FRAME|not measured; using 0.5,0.5 to 32,23.5")))
  (pjcrev:log (strcat "FRAME|" (pjcrev:box-str fr)))
  (if (/= ctab lay) (setvar "CTAB" lay))
  (pjcrev:style)
  (pjcrev:delta-block)
  (setq k 1)
  (while (< k n)
    (if (tblsearch "LAYER" (strcat "REV " (itoa k))) (pjcrev:layer (strcat "REV " (itoa k))))
    (setq k (1+ k)))
  (pjcrev:layer lr)
  (pjcrev:layer lc)
  (setq k 1)
  (while (< k n) (pjcrev:layer-off (strcat "REV CLOUD " (itoa k))) (setq k (1+ k)))
  (foreach ln (pjcrev:delta-hidden)
    (pjcrev:log (strcat "WARN|the Delta block draws on layer " ln ", which is still off or frozen: the deltas"
                        " will show their number but not the triangle")))
  (setq cnt 0)
  (if (= mode "WHOLE")
    (progn
      (setq m pjcrev:*whole-inset*
            bx (list (+ (nth 0 fr) m) (+ (nth 1 fr) m) (- (nth 2 fr) m) (- (nth 3 fr) m)))
      (if (pjcrev:cloud (nth 0 bx) (nth 1 bx) (nth 2 bx) (nth 3 bx) pjcrev:*whole-chord*
                        (* 0.75 pjcrev:*whole-chord*) (* 1.25 pjcrev:*whole-chord*) lay lc)
        (progn (setq cnt 1) (pjcrev:log (strcat "CLOUD|whole|" (pjcrev:box-str bx))))
        (pjcrev:log "ERROR|whole-sheet cloud not made")))
    (foreach bb boxes
      (setq p (pjcrev:to-ps (list (+ (car o) (nth 0 bb)) (+ (cadr o) (nth 1 bb))) xf)
            bx (pjcrev:to-ps (list (+ (car o) (nth 2 bb)) (+ (cadr o) (nth 3 bb))) xf)
            bx (list (min (car p) (car bx)) (min (cadr p) (cadr bx)) (max (car p) (car bx)) (max (cadr p) (cadr bx)))
            m 0.15
            p (list (max (nth 0 bx) (+ (nth 0 fr) m)) (max (nth 1 bx) (+ (nth 1 fr) m))
                    (min (nth 2 bx) (- (nth 2 fr) m)) (min (nth 3 bx) (- (nth 3 fr) m))))
      (if (not (equal p bx 1e-6)) (pjcrev:log (strcat "CLOUD|clipped to the drawing area|" (pjcrev:box-str bx))))
      (if (or (< (- (nth 2 p) (nth 0 p)) 0.1) (< (- (nth 3 p) (nth 1 p)) 0.1))
        (pjcrev:log (strcat "CLOUD|skipped, outside the drawing area|" (pjcrev:box-str bx)))
        (if (pjcrev:cloud (nth 0 p) (nth 1 p) (nth 2 p) (nth 3 p) pjcrev:*chord* pjcrev:*chord-lo* pjcrev:*chord-hi*
                          lay lc)
          (progn
            (setq cnt (1+ cnt) v (pjcrev:delta-spot p fr))
            (pjcrev:log (strcat "CLOUD|" (itoa cnt) "|" (pjcrev:box-str p)))
            (if (pjcrev:delta v 1.0 0.0 n lay lc) (pjcrev:log (strcat "DELTA|" (itoa cnt) "|" (pjcrev:pt v)))))
          (pjcrev:log (strcat "ERROR|cloud not made|" (pjcrev:box-str p)))))))
  (setq vc (/ (+ (nth (1- row) b) (nth row b)) 2.0)
        u (+ (car (nth 3 tbl)) (/ (- (cadr (nth 3 tbl)) (car (nth 3 tbl))) 2.0) -0.125)
        p (pjcrev:to-ps (pjcrev:xy u (+ vc 0.108253) th) xf))
  (if (pjcrev:delta p (* 0.5 sc) rot n lay lr) (pjcrev:log (strcat "ROW|" (itoa row) "|delta|" (pjcrev:pt p))))
  (setq u (+ (car (nth 4 tbl)) 0.0625)
        p (pjcrev:to-ps (pjcrev:xy u vc th) xf))
  (pjcrev:text p (* sc pjcrev:*text-h*) desc rot 0 2 lay lr
               (* sc (- (cadr (nth 4 tbl)) (car (nth 4 tbl)) 0.125)))
  (pjcrev:log (strcat "ROW|" (itoa row) "|text|" (pjcrev:pt p) "|" desc))
  (setq u (/ (+ (car (nth 5 tbl)) (cadr (nth 5 tbl))) 2.0)
        p (pjcrev:to-ps (pjcrev:xy u vc th) xf))
  (pjcrev:text p (* sc pjcrev:*text-h*) date rot 1 2 lay lr
               (* sc (- (cadr (nth 5 tbl)) (car (nth 5 tbl)) 0.125)))
  (pjcrev:log (strcat "ROW|" (itoa row) "|date|" (pjcrev:pt p) "|" date))
  (if (/= ctab (getvar "CTAB")) (setvar "CTAB" ctab))
  (pjcrev:log (strcat "DONE|n=" (itoa n) "|layout=" lay "|clouds=" (itoa cnt) "|row=" (itoa row)))
  T)
;;
;; ---- GUI command ---------------------------------------------------
(defun pjcrev:today (/ s)
  (setq s (rtos (getvar "CDATE") 2 0))
  (strcat (itoa (atoi (substr s 5 2))) "/" (itoa (atoi (substr s 7 2))) "/" (substr s 1 4)))
(defun c:PJCREV (/ lay st n dn desc date mode boxes p1 p2 o xf a b *error*)
  (defun *error* (msg)
    (if (/= 0 (logand 8 (getvar "UNDOCTL"))) (command-s "_.UNDO" "_END"))
    (if (not (member msg '("Function cancelled" "quit / exit abort"))) (princ (strcat "\nPJCREV: " msg)))
    (princ))
  (setq lay (getvar "CTAB"))
  (if (= 'STR (type (setq st (pjcrev:state lay))))
    (princ (strcat "\nPJCREV: " st))
    (progn
      (if (/= 1 (getvar "CVPORT")) (command "_.PSPACE"))
      (setq dn (pjcrev:next-n st))
      (initget 6)
      (setq n (getint (strcat "\nRevision number <" (itoa dn) ">: ")))
      (if (null n) (setq n dn))
      (setq desc (getstring T "\nDescription: "))
      (setq date (getstring (strcat "\nDate <" (pjcrev:today) ">: ")))
      (if (= "" date) (setq date (pjcrev:today)))
      (initget "Clouds Whole")
      (setq mode (getkword "\nCloud the changes or the [Clouds/Whole sheet] <Clouds>: "))
      (if (null mode) (setq mode "Clouds"))
      (if (= mode "Clouds")
        (progn
          (setq o (cdr (assoc 'origin st)) xf (cdr (assoc 'xf st)))
          (while (setq p1 (getpoint "\nFirst corner of a cloud box <done>: "))
            (if (setq p2 (getcorner p1 "\nOther corner: "))
              (progn
                (grdraw p1 (list (car p2) (cadr p1)) 1 1) (grdraw (list (car p2) (cadr p1)) p2 1 1)
                (grdraw p2 (list (car p1) (cadr p2)) 1 1) (grdraw (list (car p1) (cadr p2)) p1 1 1)
                (setq a (pjcrev:to-loc p1 xf) b (pjcrev:to-loc p2 xf))
                (setq boxes (cons (list (- (car a) (car o)) (- (cadr a) (cadr o))
                                        (- (car b) (car o)) (- (cadr b) (cadr o)))
                                  boxes)))))))
      (command "_.UNDO" "_BEGIN")
      (pjcrev:run n desc date lay (if (= mode "Whole") "whole" "clouds") (reverse boxes))
      (command "_.UNDO" "_END")
      (redraw)))
  (princ))
(princ "\npjc-rev.lsp loaded: PJCREV, or (pjcrev:run n desc date layout mode boxes).")
(princ)
