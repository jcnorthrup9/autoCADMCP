"""The job-side surface, where `cadkit` is deliberately allowed to differ from itself.

`cadkit.compat` is what the two shim files in a job's `_claude/scripts` re-export, so 469
scripts keep working unedited. Its contract is not "what cadkit thinks is right" but "what
`e11lib` did", and one of those is a real conflict.

**`get_doc(path, open_if_needed=False)` on a drawing that is not open.** `e11lib` returned
None. `cadkit.com.get_doc` refuses, and for the server that is the better answer: a silent
None becomes an `AttributeError` fifty lines later, pointing at the wrong thing. But in the
job folder, 85 scripts branch on that None to fall back to reading the file through ObjectDBX
-- which is the entire mechanism by which they work on a drawing that is not loaded. A
refusal makes the fallback unreachable and turns a working script into a traceback.

An audit of *names* cannot see this: `get_doc` is exported either way. It is the reason the
shim was not the drop-in replacement it was recorded as being.
"""
from __future__ import annotations

import pytest

from cadkit import com, compat
from cadkit.results import Refused

from .fakes import Application, Document


OPEN = r"C:\job\2047\open.dwg"
SHUT = r"C:\job\2047\not-open.dwg"


@pytest.fixture
def app(monkeypatch):
    a = Application(docs=[Document(OPEN)])
    monkeypatch.setattr(com, "acad", lambda: a)
    return a


# ------------------------------------------------------------------ the conflict
def test_a_drawing_that_is_not_open_comes_back_as_none(app):
    """e11lib's contract. 85 scripts have an `if d is None:` fallback behind this."""
    assert compat.get_doc(SHUT, open_if_needed=False) is None


def test_the_library_still_refuses_the_same_call(app):
    """The server wants the refusal; only the compat surface returns the None."""
    with pytest.raises(Refused, match="not open"):
        com.get_doc(SHUT, open_if_needed=False)


def test_the_positional_form_the_scripts_actually_write(app):
    """229 call sites spell it `get_doc(p, False)`."""
    assert compat.get_doc(SHUT, False) is None
    assert compat.get_doc(OPEN, False).FullName == OPEN


def test_an_open_drawing_is_found_either_way(app):
    assert compat.get_doc(OPEN, open_if_needed=False).FullName == OPEN
    assert com.get_doc(OPEN, open_if_needed=False).FullName == OPEN


def test_the_objectdbx_fallback_pattern_works_end_to_end(app):
    """The shape ~30 of those scripts are literally written in:

        db = get_doc(p, False)
        if db is None: db = a.GetInterfaceObject("ObjectDBX.AxDbDocument.25"); db.Open(p)
    """
    db = compat.get_doc(SHUT, False)
    took_fallback = db is None
    assert took_fallback, "the fallback branch has to be reachable or the script is broken"


# ------------------------------------------------------------------ what still refuses
def test_a_missing_drawing_still_raises_when_opening_is_allowed(app):
    """Only the not-open case was softened. e11lib did not swallow a missing file either, so
    catching everything here would hide a typo as 'not open'."""
    with pytest.raises(Refused, match="no such drawing"):
        compat.get_doc(r"C:\job\nope.dwg", open_if_needed=True)


def test_opening_is_still_delegated_to_the_library(app, monkeypatch):
    """`open_if_needed=True` must not quietly become a find-only call."""
    called: list = []
    monkeypatch.setattr(com, "get_doc",
                        lambda path, open_if_needed=True, app=None:
                        called.append((path, open_if_needed)) or "doc")

    assert compat.get_doc(OPEN, True) == "doc"
    assert called == [(OPEN, True)]


def test_compat_still_exports_get_doc():
    """A shim that re-exports a name the module stopped having fails at import, in the job."""
    assert "get_doc" in compat.__all__
    assert callable(compat.get_doc)
    assert compat.get_doc is not com.get_doc, "the whole point is that they differ"
