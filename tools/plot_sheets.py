"""Plot every sheet of a stacked layout to one PDF, from a scratch copy.

    python tools/plot_sheets.py "<drawing.dwg>" --out "<folder>" [--png-dpi 40]

See cadkit/sheetset.py. The drawing is copied first; the console never opens or saves the
original, and nothing under a Dropbox folder is read or written.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cadkit import sheetset  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("dwg")
    ap.add_argument("--out", required=True, help="folder for the set PDF")
    ap.add_argument("--work", help="scratch folder (default: <out>/../_working/sheetset)")
    ap.add_argument("--layout", help="default: the layout with the most sheet frames")
    ap.add_argument("--frame-layer", default="viewport")
    ap.add_argument("--ctb", default="monochrome.ctb")
    ap.add_argument("--images", action="append",
                    help="a folder to search for raster images (repeatable; default: the job)")
    ap.add_argument("--name", help="file-name stem for the PDF")
    ap.add_argument("--png-dpi", type=int, default=0, help="also write a PNG per sheet")
    a = ap.parse_args(argv)
    work = a.work or os.path.join(os.path.dirname(os.path.abspath(a.out)), "_working", "sheetset")
    res = sheetset.plot_set(a.dwg, a.out, work_dir=work, layout=a.layout,
                            frame_layer=a.frame_layer, ctb=a.ctb, image_roots=a.images,
                            name=a.name, png_dpi=a.png_dpi)
    print(json.dumps(res, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
