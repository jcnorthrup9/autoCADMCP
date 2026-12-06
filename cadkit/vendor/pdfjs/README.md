# pdf.js (vendored)

`pdfjs-dist` **4.10.38**, from the npm registry tarball
(`https://registry.npmjs.org/pdfjs-dist/-/pdfjs-dist-4.10.38.tgz`, checked against the registry's
sha512 integrity before extraction). Only these two files are kept, unmodified:

| file | from the package | sha256 |
|---|---|---|
| `pdf.min.mjs` | `build/pdf.min.mjs` | 27fc2a057a00f92a4334ad06e17dbd7259912954e9fb7f76400bcca5fd190a9c |
| `pdf.worker.min.mjs` | `build/pdf.worker.min.mjs` | 1baa1844c89c80a5b2797c916e75ab29254be46d8e9cb53cb6364d7aad84be36 |

Licensed Apache-2.0 (`LICENSE`, copied from the package).

`cadkit/compare.py` inlines both into every compare viewer, so the viewer's **Open PDFs…**
compare works offline. To upgrade: replace both files from the same release, update the
version here and `PDFJS_VERSION` in `compare.py`, and run `pytest tests/test_compare.py`.
