"""Office drawing standards: read them from a TOML file, and check a drawing against them.

The standards are the office's, not this repo's. The prose lives beside the office's other CAD
standards (for PJC, `00 - PJC Office Standards.md`), and a machine-readable copy sits next to it
as `pjc_standards.toml`. `Config.standards` points at that file. Nothing here hard-codes a font
or a height: a second office writes its own TOML.

What is checked, on a drawing as it is saved on disk, in one console run:

* **fonts**: every text style that printed text uses must be one of `[text].fonts` (a TrueType
  file name) or, for a style with no file name, a family in `[text].families`. MTEXT with an
  inline `\\f` / `\\F` font override is checked too: restyling the style does not reach it.
* **text height as printed**: paper-space text at its own height; model-space text (the
  drawing's own, inside blocks, inside xrefs, and the text of dimensions) at its height
  divided by the scale of each viewport that shows it. Under `[text].min_plotted` is a finding.
* **plot style and media**: every plotted layout's plot style table and paper.

How the model side is measured. Text is collected with its position and height in the
drawing's model coordinates, through every INSERT that places it (xref inserts included, with
their scale and rotation), so a 6" note in a plan xref inserted at 1:1 under a 1/8" viewport
counts as 1/16". A text item is checked in each viewport whose view contains its insertion
point, unless its layer -- or the layer of any insert above it -- is frozen in that viewport.
Hidden text is skipped: layers off, frozen or set not to plot, invisible entities, invisible
attributes. Dimension text is the MTEXT inside the dimension's own block, so it is the height
the dimension really draws at, overrides included.

**Why sections, not owner handles** (measured on Awad A3.1, 2026-12-05): an xref's entities
come back from `entget` with the xref database's own handles -- every xref's model space is
`#1F` -- so handles collide across xrefs and with the host. The dump therefore writes a marker
before each block's contents and the parser groups by position. Attributes follow their INSERT
up to its SEQEND, which holds in a block definition as it does in a space.

Known limits, reported with every result: inline `\\H` height changes in MTEXT are not applied;
a clipped (non-rectangular) viewport is treated as its rectangle; a twisted viewport is not
checked; text inside an ACAD_TABLE is not reached. Model text outside every viewport does not
print, so it is counted and not checked.
"""
from __future__ import annotations

import math
import os
import re
import tomllib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from fractions import Fraction

from . import entdump, headless
from .config import Config
from .entdump import Obj
from .headless import lisp_path, set_string
from .log import get_logger
from .results import Refused
from .viewport import from_dxf

log = get_logger(__name__)

TOL = 0.01          #: relative: 3/32" text drawn at 4.5" under 1:48 is on the line, not under it


# ====================================================================== the standards file
@dataclass(frozen=True)
class Standards:
    path: str
    name: str
    status: str
    style: str
    fonts: frozenset
    families: tuple
    min_plotted: float
    ctb: str | None
    media_hint: str | None
    pdf_fonts: tuple
    heights: dict = field(default_factory=dict)
    raw: dict = field(default_factory=dict)

    def font_ok(self, file: str | None, family: str | None = None) -> bool:
        """Is a style's font one of ours? The file decides; a style with no file, its family."""
        f = os.path.basename(file or "").strip().casefold()
        if f:
            if not os.path.splitext(f)[1]:
                f += ".shx"                       # STYLE records drop the .shx: "txt", "romans"
            return f in self.fonts
        fam = (family or "").strip().casefold()
        return bool(fam) and any(fam.startswith(a) for a in self.families)

    def pdf_font_ok(self, name: str) -> bool:
        base = name.split("+", 1)[-1].casefold()     # subset prefix: ABCDEF+ArialMT
        return any(base.startswith(p) for p in self.pdf_fonts)


def load(path: str | os.PathLike) -> Standards:
    path = os.path.abspath(str(path))
    if not os.path.isfile(path):
        raise Refused(f"the standards file is not there: {path}. Set `standards` in cadkit.toml "
                      "or CADKIT_STANDARDS to the office's pjc_standards.toml.", path=path)
    with open(path, "rb") as fh:
        raw = tomllib.load(fh)
    meta, text, plot, pdf = (raw.get(k, {}) for k in ("standards", "text", "plot", "pdf"))
    try:
        return Standards(
            path=path, name=str(meta.get("name", os.path.basename(path))),
            status=str(meta.get("status", "")),
            style=str(text["style"]),
            fonts=frozenset(str(f).casefold() for f in text["fonts"]),
            families=tuple(str(f).casefold() for f in text.get("families", [])),
            min_plotted=_inches(text["min_plotted"]),
            ctb=str(plot["ctb"]) if plot.get("ctb") else None,
            media_hint=str(plot["media_hint"]) if plot.get("media_hint") else None,
            pdf_fonts=tuple(str(f).casefold() for f in pdf.get("fonts", [])),
            heights={k: _inches(v) for k, v in raw.get("heights", {}).items()},
            raw=raw)
    except (KeyError, TypeError, ValueError) as ex:
        raise Refused(f"{path} is missing or misreads a required key ({ex}). It needs "
                      "[text] style, fonts, min_plotted.", path=path) from None


def _inches(v) -> float:
    """3/32, "3/32", 0.09375 -> 0.09375."""
    if isinstance(v, str):
        return float(Fraction(v.strip().rstrip('"')))
    return float(v)


def frac(v: float) -> str:
    """0.0625 -> '1/16"'. To the nearest 1/128; anything else as a decimal."""
    f = Fraction(round(v * 128), 128)          # drafting fractions: powers of two only
    if abs(float(f) - v) > 1e-4:
        return f'{v:.4f}"'
    if f.denominator == 1:
        return f'{f.numerator}"'
    whole, rest = divmod(f.numerator, f.denominator)
    return (f"{whole}-" if whole else "") + f'{rest}/{f.denominator}"'


# ====================================================================== the dump
#: The entity types the check needs. Everything else (lines, hatches) is skipped in LISP, so a
#: dump of a sheet with its xrefs is thousands of records, not tens of thousands.
WANT = ("TEXT", "MTEXT", "ATTRIB", "INSERT", "DIMENSION", "VIEWPORT", "SEQEND", "BLOCK")

#: Uses entdump's serialiser (`ckd:x`, part files) and adds section markers:
#: `@@S` the spaces, `@@B|<name>` each block definition, `@@T` the tables and layouts.
DUMP_LISP = entdump.DUMP_LISP + [
    "(setq cks:k '(" + " ".join(f'"{w}"' for w in WANT) + "))",
    "(defun cks:w (e) (if (member (cdr (assoc 0 (entget e))) cks:k) (ckd:x e)))",
    "(defun cks:m (s) (write-line s ckd:f))",
    "(defun cks:dump (path / e b nm n ss i tn)",
    "  (setq ckd:p path ckd:k 0 ckd:f nil) (ckd:o) (cks:m \"@@S\")",
    "  (setq e (entnext)) (while e (cks:w e) (setq e (entnext e)))",
    "  (if (setq ss (ssget \"_X\" '((67 . 1))))",
    "    (repeat (setq i (sslength ss)) (setq e (ssname ss (setq i (1- i)))) (cks:w e)",
    "      (if (= 1 (cdr (assoc 66 (entget e))))",
    "        (while (and (setq e (entnext e))",
    "                    (progn (cks:w e) (/= \"SEQEND\" (cdr (assoc 0 (entget e))))))))))",
    "  (setq b (tblnext \"BLOCK\" T))",
    "  (while b (setq nm (cdr (assoc 2 b)))",
    "    (if (not (wcmatch (strcase nm) \"`*MODEL_SPACE,`*PAPER_SPACE*\"))",
    "      (progn (cks:m (strcat \"@@B|\" nm)) (setq n (tblobjname \"BLOCK\" nm))",
    "             (while n (cks:w n) (setq n (entnext n)))))",
    "    (setq b (tblnext \"BLOCK\")))",
    "  (cks:m \"@@T\")",
    "  (foreach tn '(\"LAYER\" \"STYLE\") (setq b (tblnext tn T))",
    "    (while b (if (setq n (tblobjname tn (cdr (assoc 2 b)))) (ckd:x n))",
    "      (setq b (tblnext tn))))",
    "  (foreach p (dictsearch (namedobjdict) \"ACAD_LAYOUT\") (if (= 350 (car p)) (ckd:x (cdr p))))",
    "  (write-line \"END\" ckd:f) (close ckd:f) (setq ckd:f nil) (princ))",
]


def dump_call(path: str | os.PathLike) -> list[str]:
    return set_string("cks:dp", lisp_path(path)) + ["(cks:dump cks:dp)"]


@dataclass
class Dump:
    spaces: list = field(default_factory=list)            # [Obj], host model + every paper space
    blocks: dict = field(default_factory=dict)            # name casefold -> [Obj] in walk order
    block_names: dict = field(default_factory=dict)       # casefold -> as written
    tables: list = field(default_factory=list)            # LAYER, STYLE, LAYOUT records
    errors: list = field(default_factory=list)


def parse(text: str) -> Dump:
    """Read a standards dump. Unlike `entdump.parse`, handles may repeat across sections."""
    d = Dump()
    section: list | None = None
    seen: set = set()
    cur: Obj | None = None
    finished = False
    for ln in text.splitlines():
        if ln == "END":
            finished = True
            break
        if ln.startswith("@@"):
            cur = None
            if ln == "@@S":
                section = d.spaces
            elif ln == "@@T":
                section = d.tables
            elif ln.startswith("@@B|"):
                name = ln[4:]
                section = d.blocks.setdefault(name.casefold(), [])
                d.block_names[name.casefold()] = name
            continue
        if ln.startswith("@"):
            handle, _, kind = ln[1:].partition("|")
            if section is d.spaces and handle in seen:
                cur = None          # a paper-space entity reached by entnext and by ssget
                continue
            if section is d.spaces:
                seen.add(handle)
            cur = Obj(handle, kind, [])
            if section is not None:
                section.append(cur)
        elif ln.startswith("!ERR"):
            d.errors.append(ln[5:])
            cur = None
        elif cur is not None:
            code, eq, value = ln.partition("=")
            if eq:
                cur.tags.append((code, value))
            elif cur.tags:
                c, v = cur.tags[-1]
                cur.tags[-1] = (c, v + "\n" + ln)
    if not finished:
        raise Refused("the standards dump did not finish (no END line); read the run's stdout "
                      "tail. A partial dump would pass text it never saw.")
    return d


def read(path: str | os.PathLike) -> Dump:
    parts: list[str] = []
    k = 0
    while os.path.exists(f"{path}.{k}"):
        with open(f"{path}.{k}", "r", encoding="mbcs" if os.name == "nt" else "cp1252",
                  errors="replace") as fh:
            parts.append(fh.read())
        k += 1
    if not parts:
        raise Refused(f"the standards dump was never written ({path}.0); read the run's stdout "
                      "tail.")
    return parse("".join(parts))


def collect(staged: str, *, work_dir: str, cfg: Config | None = None):
    """One console run on a staged copy. Returns the dump and the run."""
    import uuid
    cfg = cfg or Config()
    os.makedirs(work_dir, exist_ok=True)
    path = os.path.join(work_dir, "standards_" + uuid.uuid4().hex[:8])
    r = headless.run(staged, DUMP_LISP + dump_call(path), save=False, work_dir=work_dir, cfg=cfg)
    try:
        if not r.ok:
            raise Refused("the headless standards run failed: " + "; ".join(r.flags),
                          run={"status": r.status, "stdout_tail": r.stdout_tail})
        return read(path), r
    finally:
        entdump.remove(path)


# ====================================================================== geometry
def _f(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _pt(v) -> tuple:
    try:
        xs = [float(x) for x in str(v).split(",")]
    except ValueError:
        return (0.0, 0.0, 0.0)
    return tuple((xs + [0.0, 0.0, 0.0])[:3])


@dataclass(frozen=True)
class Xf:
    """A 2D affine map: world = (a*x + b*y + c, d*x + e*y + f); `h` scales a text height."""
    a: float = 1.0
    b: float = 0.0
    c: float = 0.0
    d: float = 0.0
    e: float = 1.0
    f: float = 0.0
    h: float = 1.0

    def apply(self, p) -> tuple:
        x, y = p[0], p[1]
        return (self.a * x + self.b * y + self.c, self.d * x + self.e * y + self.f)

    def then(self, o: "Xf") -> "Xf":
        """`self` applied first, then `o`."""
        return Xf(o.a * self.a + o.b * self.d, o.a * self.b + o.b * self.e, o.a * self.c + o.b * self.f + o.c,
                  o.d * self.a + o.e * self.d, o.d * self.b + o.e * self.e, o.d * self.c + o.e * self.f + o.f,
                  self.h * o.h)


def insert_xf(ins: dict, base: tuple) -> Xf:
    """The map an INSERT applies: subtract the block base, scale, rotate, move."""
    sx, sy = _f(ins.get("41"), 1.0), _f(ins.get("42"), 1.0)
    r = _f(ins.get("50"))
    px, py, _ = _pt(ins.get("10", "0,0,0"))
    cos, sin = math.cos(r), math.sin(r)
    a, b, d, e = cos * sx, -sin * sy, sin * sx, cos * sy
    bx, by = base[0], base[1]
    return Xf(a, b, px - a * bx - b * by, d, e, py - d * bx - e * by, abs(sy))


# ====================================================================== the walk
@dataclass
class Text:
    handle: str
    kind: str
    space: str                  # "Model" or the layout name
    pos: tuple
    height: float               # in the space's units
    style: str
    layer: str                  # effective (layer 0 inherits)
    chain: tuple                # effective layers of every insert above it, outermost first
    text: str
    via: str                    # the outermost block or xref it came through, "" if none
    inline_fonts: tuple = ()


_INLINE_FONT = re.compile(r"\\([fF])([^|;\\]+)")
_FORMAT = re.compile(r"\\[A-Za-z][^;\\]*;|\\P|[{}]")


def _plain(s: str) -> str:
    return _FORMAT.sub("", s or "").strip()[:40]


class Walker:
    MAX_DEPTH = 8

    def __init__(self, dump: Dump, layers: dict):
        self.d = dump
        self.layers = layers
        self.out: list[Text] = []
        self.missing_blocks: Counter = Counter()

    def hidden(self, layer: str) -> bool:
        l = self.layers.get(layer.casefold())
        return bool(l and (l["off"] or l["frozen"] or l["noplot"]))

    def frozen(self, layer: str) -> bool:
        l = self.layers.get(layer.casefold())
        return bool(l and l["frozen"])

    def block(self, name: str, parent_block: str | None):
        key = name.casefold()
        if key in self.d.blocks:
            return self.d.blocks[key]
        #: Inside an xref, a nested block may be named without its xref prefix.
        if parent_block:
            alt = (parent_block.split("|", 1)[0] + "|" + name).casefold()
            if alt in self.d.blocks:
                return self.d.blocks[alt]
        return None

    def walk(self, objs: list, space: str, xf: Xf, parent_layer: str | None, chain: tuple,
             via: str, depth: int, block_name: str | None, positional: bool) -> None:
        attribs: dict = defaultdict(list)
        if not positional:
            for o in objs:
                if o.kind == "ATTRIB":
                    k = o.keyed()
                    attribs[k.get("330", "").lstrip("#")].append(o)
        owner = None
        for o in objs:
            k = o.keyed()
            kind = o.kind
            if kind in ("BLOCK", "VIEWPORT"):
                continue
            if kind == "SEQEND":
                owner = None
                continue
            if kind == "ATTRIB":
                if positional and owner is not None:
                    self.text(o, k, space, xf, owner[0], owner[1], via)
                continue
            own_layer = k.get("8", "0")
            layer = parent_layer if (own_layer == "0" and parent_layer) else own_layer
            if k.get("60") == "1":
                owner = None
                continue
            if kind in ("TEXT", "MTEXT"):
                if not self.hidden(layer):
                    self.text(o, k, space, xf, layer, chain, via)
                continue
            if kind in ("INSERT", "DIMENSION"):
                if self.frozen(layer):
                    owner = None
                    continue
                if kind == "INSERT":
                    owner = (layer, chain + (layer,))
                    if not positional:
                        for a in attribs.get(o.handle, []):
                            self.text(a, a.keyed(), space, xf, layer, chain + (layer,), via)
                if depth >= self.MAX_DEPTH:
                    continue
                name = k.get("2", "")
                body = self.block(name, block_name)
                if body is None:
                    self.missing_blocks[name] += 1
                    continue
                head = body[0].keyed() if body and body[0].kind == "BLOCK" else {}
                base = _pt(head.get("10", "0,0,0"))
                sub = Xf() if kind == "DIMENSION" else insert_xf(k, base)
                self.walk(body, space, sub.then(xf), layer, chain + (layer,),
                          via or self.d.block_names.get(name.casefold(), name), depth + 1,
                          name, True)

    def text(self, o: Obj, k: dict, space: str, xf: Xf, layer_in: str, chain: tuple,
             via: str) -> None:
        if o.kind == "ATTRIB":
            if int(_f(k.get("70"))) & 1:
                return                                     # invisible attribute
            own = k.get("8", "0")
            layer = layer_in if own == "0" else own
            if self.hidden(layer):
                return
        else:
            layer = layer_in
        h = _f(k.get("40")) * xf.h
        if h <= 0:
            return
        content = k.get("1", "") + "".join(v for c, v in o.tags if c == "3")
        fonts = tuple(f"{'file' if m.group(1) == 'F' else 'family'}:{m.group(2).strip()}"
                      for m in _INLINE_FONT.finditer(content))
        self.out.append(Text(o.handle, o.kind, space, xf.apply(_pt(k.get("10", "0,0,0"))), h,
                             k.get("7", "Standard"), layer, chain, _plain(content), via, fonts))


# ====================================================================== the check
def _layers(dump: Dump) -> tuple[dict, dict]:
    by_name, by_handle = {}, {}
    for o in dump.tables:
        if o.kind != "LAYER":
            continue
        k = o.keyed()
        flags = int(_f(k.get("70")))
        rec = {"name": k.get("2", ""), "frozen": bool(flags & 1),
               "off": _f(k.get("62"), 7) < 0, "noplot": k.get("290") == "0"}
        by_name[rec["name"].casefold()] = rec
        by_handle[o.handle] = rec["name"]
    return by_name, by_handle


def _styles(dump: Dump) -> dict:
    out = {}
    for o in dump.tables:
        if o.kind != "STYLE":
            continue
        k = o.keyed()
        if not k.get("2"):
            continue                                       # shape-file records have no name
        out[k["2"].casefold()] = {"name": k["2"], "file": k.get("3", ""),
                                  "family": k.get("xACAD:1000", ""),
                                  "height": _f(k.get("40"))}
    return out


def _layouts(dump: Dump) -> list[dict]:
    out = []
    for o in dump.tables:
        if o.kind != "LAYOUT":
            continue
        names = [v for c, v in o.tags if c == "1"]
        out.append({"name": names[-1] if names else "?", "device": o.keyed().get("2", ""),
                    "media": o.keyed().get("4", ""), "ctb": o.keyed().get("7", "")})
    return out


def _viewports(dump: Dump, plotted: set, layer_by_handle: dict, notes: list) -> list:
    out = []
    for o in dump.spaces:
        if o.kind != "VIEWPORT":
            continue
        k = o.keyed()
        if k.get("410") not in plotted:
            continue
        if int(_f(k.get("90"))) & 0x20000:
            continue                                       # viewport turned off
        row = {c: k[c] for c in ("5", "410", "40", "41", "45", "51", "69") if c in k}
        row["5"] = o.handle
        for c in ("10", "12", "16", "17"):
            if c in k:
                row[c] = _pt(k[c])
        try:
            v = from_dxf(row)
        except Refused as ex:
            notes.append(f"viewport {o.handle} on {k.get('410')!r} not checked: "
                         + str(ex).removeprefix("REFUSED: ").split(".")[0])
            continue
        if v is None:
            continue
        frozen = {layer_by_handle.get(val.lstrip("#"), "").casefold()
                  for c, val in o.tags if c == "341"}
        frozen.discard("")
        out.append((v, frozen))
    return out


def check(dump: Dump, std: Standards, cfg: Config | None = None) -> dict:
    """The findings for one drawing's dump. Pure: no console, no files."""
    cfg = cfg or Config()
    notes: list[str] = []
    layers, layer_by_handle = _layers(dump)
    styles = _styles(dump)
    layouts = _layouts(dump)
    plotted = {l["name"] for l in layouts
               if l["name"] != "Model" and not cfg.skip_layout.search(l["name"])}

    w = Walker(dump, layers)
    texts = _by_space(dump, w)

    vps = _viewports(dump, plotted, layer_by_handle, notes)
    printed: list[tuple] = []                       # (Text, printed height, layout, vp or None)
    unseen = 0
    for t in texts:
        if t.space == "Model":
            hits = 0
            for v, frozen in vps:
                x0, y0, x1, y1 = v.model_bounds
                if not (x0 <= t.pos[0] <= x1 and y0 <= t.pos[1] <= y1):
                    continue
                if t.layer.casefold() in frozen or any(c.casefold() in frozen for c in t.chain):
                    continue
                hits += 1
                printed.append((t, t.height / v.scale, v.layout, v))
            if not hits:
                unseen += 1
        elif t.space in plotted:
            printed.append((t, t.height, t.space, None))

    findings: list[dict] = []

    # ---- fonts
    used: dict = defaultdict(lambda: {"items": 0, "layouts": set(), "sample": []})
    inline: dict = defaultdict(lambda: {"items": 0, "layouts": set(), "sample": []})
    seen_text: set = set()
    for t, _, lay, _v in printed:
        key = (t.handle, t.via)
        u = used[t.style.casefold()]
        u["layouts"].add(lay)
        if key in seen_text:
            continue
        seen_text.add(key)
        u["items"] += 1
        if len(u["sample"]) < 3 and t.text:
            u["sample"].append(t.text)
        for f in t.inline_fonts:
            kind, _, name = f.partition(":")
            ok = std.font_ok(name if kind == "file" else "", name if kind == "family" else "")
            if not ok:
                i = inline[name]
                i["items"] += 1
                i["layouts"].add(lay)
                if len(i["sample"]) < 3:
                    i["sample"].append(t.text)
    for key, u in sorted(used.items(), key=lambda kv: -kv[1]["items"]):
        s = styles.get(key)
        if s is None:
            notes.append(f"text style {key!r} is used but not in the style table")
            continue
        if not std.font_ok(s["file"], s["family"]):
            findings.append({"rule": "font", "style": s["name"], "font": s["file"] or s["family"],
                             "items": u["items"], "layouts": sorted(u["layouts"]),
                             "sample": u["sample"],
                             "fix": f"use the {std.style!r} style (or redefine this style to "
                                    "Arial, Office Standards 5)"})
        if s["height"] > 0:
            findings.append({"rule": "style_height", "style": s["name"],
                             "height": round(s["height"], 4), "items": u["items"],
                             "fix": "a style's height must be 0 so each text carries its own"})
    for name, i in inline.items():
        findings.append({"rule": "inline_font", "font": name, "items": i["items"],
                         "layouts": sorted(i["layouts"]), "sample": i["sample"],
                         "fix": "clear the MTEXT font override; restyling the style won't"})

    # ---- printed height
    small: dict = defaultdict(lambda: {"items": 0, "layers": Counter(), "styles": Counter(),
                                       "via": Counter(), "sample": [], "handles": []})
    for t, ph, lay, v in printed:
        if ph >= std.min_plotted * (1 - TOL):
            continue
        #: Bucketed to 1/1000", labelled with the smallest real value in the bucket: rounding to
        #: 1/128 put 0.0918" in the 3/32" bucket and printed "3/32 under 3/32".
        key = (lay, v.handle if v else None, round(ph, 3))
        g = small[key]
        g["min"] = min(g.get("min", ph), ph)
        g["items"] += 1
        g["layers"][t.layer] += 1
        g["styles"][t.style] += 1
        if t.via:
            g["via"][t.via] += 1
        if len(g["sample"]) < 3 and t.text and t.text not in g["sample"]:
            g["sample"].append(t.text)
        if len(g["handles"]) < 5:
            g["handles"].append(t.handle)
        g["scale"] = v.scale if v else None
    for (lay, vp, ph), g in sorted(small.items(), key=lambda kv: (kv[0][0], kv[0][2])):
        findings.append({
            "rule": "small_text", "layout": lay,
            "where": f"viewport {vp} at 1:{g['scale']:g}" if vp else "paper space",
            "printed": frac(g["min"]), "printed_in": round(g["min"], 4),
            "minimum": frac(std.min_plotted), "items": g["items"],
            "layers": dict(g["layers"].most_common(4)),
            "styles": dict(g["styles"].most_common(3)),
            **({"via": dict(g["via"].most_common(3))} if g["via"] else {}),
            "sample": g["sample"], "handles": g["handles"]})

    # ---- plot setup
    ctb = std.ctb or cfg.ctb
    media = std.media_hint or cfg.media_hint
    for l in layouts:
        if l["name"] not in plotted:
            continue
        if ctb and l["ctb"].casefold() != ctb.casefold():
            findings.append({"rule": "ctb", "layout": l["name"], "ctb": l["ctb"] or "(none)",
                             "expected": ctb})
        if media and media.casefold() not in l["media"].casefold():
            findings.append({"rule": "media", "layout": l["name"], "media": l["media"],
                             "expected": media})

    if w.missing_blocks:
        notes.append(f"{sum(w.missing_blocks.values())} insert(s) of blocks the dump did not "
                     f"reach, so their text was not checked: {dict(w.missing_blocks.most_common(5))}")
    if unseen:
        notes.append(f"{unseen} model-space text item(s) lie outside every plotted viewport; "
                     "they do not print and were not checked")
    if dump.errors:
        notes.append(f"{len(dump.errors)} object(s) could not be read: {dump.errors[:3]}")
    notes.append("not applied: MTEXT inline \\H height changes; clipped viewports count as "
                 "their rectangle; text inside tables is not reached")
    return {"ok": not findings, "findings": findings,
            "counts": dict(Counter(f["rule"] for f in findings)),
            "checked": {"text_items": len(texts), "printed_instances": len(printed),
                        "viewports": len(vps), "layouts": sorted(plotted)},
            "notes": notes}


def _by_space(dump: Dump, _w: Walker) -> list[Text]:
    """Walk each space separately so every text knows its space (410 on the top entity)."""
    groups: dict = defaultdict(list)
    for o in dump.spaces:
        k = o.keyed()
        groups[k.get("410", "Model")].append(o)
    out: list[Text] = []
    for space, objs in groups.items():
        w = Walker(dump, _w.layers)
        w.walk(objs, space, Xf(), None, (), "", 0, None, False)
        out += w.out
        _w.missing_blocks.update(w.missing_blocks)
    return out


def flags(result: dict, std: Standards) -> list[str]:
    """One line per finding, for a reply's flags."""
    out = []
    for f in result["findings"]:
        r = f["rule"]
        if r == "font":
            out.append(f"STANDARDS: style {f['style']!r} uses {f['font']!r}, not {std.style!r} "
                       f"/ Arial ({f['items']} printed item(s), e.g. {f['sample'][:2]})")
        elif r == "inline_font":
            out.append(f"STANDARDS: {f['items']} MTEXT item(s) override the font to "
                       f"{f['font']!r} inline")
        elif r == "style_height":
            out.append(f"STANDARDS: style {f['style']!r} has a fixed height {f['height']}")
        elif r == "ctb":
            out.append(f"STANDARDS: layout {f['layout']!r} plots with {f['ctb']!r}, not "
                       f"{f['expected']!r}")
        elif r == "media":
            out.append(f"STANDARDS: layout {f['layout']!r} is on {f['media']!r}, not "
                       f"{f['expected']!r}")
    small: dict = defaultdict(list)
    for f in result["findings"]:
        if f["rule"] == "small_text":
            small[f["layout"]].append(f)
    for lay, fs in small.items():
        where = Counter()
        for f in fs:
            where[f["where"]] += f["items"]
        least = min(fs, key=lambda f: f["printed_in"])
        out.append(f"STANDARDS: {sum(f['items'] for f in fs)} text item(s) on {lay!r} print under "
                   f"{fs[0]['minimum']}, the smallest {least['printed']} "
                   f"(e.g. {least['sample'][:2]}); "
                   + ", ".join(f"{w}: {n}" for w, n in where.most_common()))
    return out
