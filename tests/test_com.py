"""The two retry tiers, and the entity swallow made visible.

These are the tests that justify reframing the charter's invariant 5. Its stated evidence --
"196 of 469 files reinvent a retry loop" -- does not hold: only 2 files define `retry`, and the
196 call the kernel's. What was genuinely missing is tier 2's reach and the invisible swallow,
so that is what is tested here.
"""
from __future__ import annotations

import pytest

from cadkit import com
from cadkit.results import Refused
from tests import fakes


# ------------------------------------------------------------------ tier 1
def test_retry_survives_transient_rejections():
    f = fakes.Flaky(value=42, times=3)
    assert com.retry(f, n=5, wait=0) == 42
    assert f.calls == 4


def test_retry_reraises_a_real_error_immediately():
    """A genuine error must not be retried twenty times into a timeout."""
    f = fakes.Flaky(exc=fakes.real_error(), times=99)
    with pytest.raises(Exception) as ex:
        com.retry(f, n=5, wait=0)
    assert "Invalid argument" in str(ex.value)
    assert f.calls == 1, "a non-busy error was retried"


def test_retry_gives_up_and_raises_the_last_error():
    f = fakes.Flaky(times=99)
    with pytest.raises(Exception):
        com.retry(f, n=3, wait=0)
    assert f.calls == 3


def test_retry_recognises_the_bare_hresult():
    """Some rejections surface only as -2147418111 with no words."""
    f = fakes.Flaky(value="ok", times=1,
                    exc=fakes.busy_error(str(fakes.RPC_E_CALL_REJECTED)))
    assert com.retry(f, n=3, wait=0) == "ok"


# ------------------------------------------------------------------ tier 2
def test_robust_restarts_a_whole_scan_on_a_poisoned_enumerator():
    """Tier 1 cannot help: once the collection stops enumerating, there is no single call
    to retry. The only recovery is to start the walk over."""
    docs = fakes.Documents([fakes.Document("a.dwg")], poison_after=2)

    def scan():
        return [d.FullName for d in docs]

    assert com.robust(scan, n=5, wait=0) == ["a.dwg"]
    assert docs.iterations == 3


def test_robust_refuses_after_exhausting_its_attempts():
    docs = fakes.Documents([fakes.Document("a.dwg")], poison_after=99)
    with pytest.raises(Refused):
        com.robust(lambda: list(docs), n=2, wait=0)


def test_robust_reraises_an_unrelated_error():
    def boom():
        raise ValueError("a bug, not a busy signal")

    with pytest.raises(ValueError):
        com.robust(boom, n=3, wait=0)


def test_robust_also_handles_a_plain_busy_error():
    f = fakes.Flaky(value=1, times=1)
    assert com.robust(f, n=3, wait=0) == 1


# ------------------------------------------------------------------ the swallow
def test_walk_block_counts_what_it_drops():
    """PLAYBOOK 43's failure mode: a short list that reads as a clean answer."""
    ents = [fakes.Entity(handle=str(i)) for i in range(5)]
    blk = fakes.Block(ents, fail_on_item={1, 3})
    walk = com.walk_block(blk)
    assert len(walk) == 3
    assert walk.skipped == 2
    assert walk.total == 5
    assert not walk.complete


def test_walk_block_is_complete_when_nothing_raises():
    blk = fakes.Block([fakes.Entity(handle="1")])
    walk = com.walk_block(blk)
    assert walk.complete and walk.skipped == 0


# ------------------------------------------------------------------ viewports
def _layout_with_viewports(n_real: int, locked: bool = True):
    #: The first AcDbViewport is the layout's own pseudo-viewport (PLAYBOOK 22).
    ents = [fakes.Viewport("PSEUDO", locked=False)]
    ents += [fakes.Viewport(f"VP{i}", locked=locked) for i in range(n_real)]
    ents += [fakes.Entity("AcDbBlockReference", handle="TB")]
    return fakes.Layout("S3.1", ents)


def test_real_viewports_skips_the_layouts_own_pseudo_viewport():
    lay = _layout_with_viewports(2)
    vps = com.real_viewports(lay)
    assert [v.Handle for v in vps] == ["VP0", "VP1"]


def test_the_pseudo_viewport_being_unlocked_is_not_a_finding():
    """It never plots, so its state is noise. Only the real ones matter."""
    lay = _layout_with_viewports(1, locked=True)
    assert all(v.DisplayLocked for v in com.real_viewports(lay))


def test_real_viewports_propagates_the_skip_count():
    """If an entity was swallowed mid-walk, ordinal position is no longer trustworthy --
    and 'the first viewport is fake' is a purely positional rule."""
    ents = [fakes.Viewport("PSEUDO"), fakes.Viewport("VP0"), fakes.Viewport("VP1")]
    lay = fakes.Layout("S3.1", ents)
    lay.Block = fakes.Block(ents, fail_on_item={1})
    walk = com.real_viewports(lay)
    assert walk.skipped == 1
    assert not walk.complete


def test_plotted_layouts_applies_the_scratch_fence():
    """The SKIP regex was duplicated verbatim in two source files; now it is config."""
    doc = fakes.Document("x.dwg", layouts=[
        fakes.Layout("Model", model=True),
        fakes.Layout("S3.1", tab_order=1),
        fakes.Layout("LIBRARY", tab_order=2),
        fakes.Layout("Layout1", tab_order=3),
        fakes.Layout("REVIEW-setup", tab_order=4),
    ])
    assert [l.Name for l in com.plotted_layouts(doc)] == ["S3.1"]


def test_layout_viewports_pairs_name_with_viewport():
    doc = fakes.Document("x.dwg", layouts=[
        fakes.Layout("Model", model=True),
        _layout_with_viewports(2),
    ])
    pairs = com.layout_viewports(doc)
    assert [(n, v.Handle) for n, v in pairs] == [("S3.1", "VP0"), ("S3.1", "VP1")]


# ------------------------------------------------------------------ documents
def test_find_doc_matches_case_insensitively():
    app = fakes.Application([fakes.Document(r"C:\Job\2047\A.dwg")])
    assert com.find_doc(r"c:\job\2047\a.dwg", app=app) is not None


def test_find_doc_returns_none_when_not_open():
    app = fakes.Application([fakes.Document(r"C:\Job\A.dwg")])
    assert com.find_doc(r"C:\Job\B.dwg", app=app) is None


def test_get_doc_refuses_instead_of_returning_none(tmp_path):
    """The source returns None and 42 call sites then assert on it."""
    app = fakes.Application([])
    with pytest.raises(Refused) as ex:
        com.get_doc(str(tmp_path / "B.dwg"), open_if_needed=False, app=app)
    assert "not open" in str(ex.value)


def test_get_doc_refuses_a_path_that_does_not_exist(tmp_path):
    app = fakes.Application([])
    with pytest.raises(Refused) as ex:
        com.get_doc(str(tmp_path / "ghost.dwg"), open_if_needed=True, app=app)
    assert "no such drawing" in str(ex.value)


def test_quiescent_never_raises():
    """`cad_context` must be able to report a wedged AutoCAD, not die with it."""
    app = fakes.Application([], poison_documents=99)
    st = com.quiescent(app)
    assert st["error"]
    assert st["documents"] is None


def test_quiescent_reports_a_healthy_session():
    app = fakes.Application([fakes.Document("a.dwg")])
    st = com.quiescent(app)
    assert st["reachable"] and st["quiescent"] and st["documents"] == 1


def test_regen_goes_through_retry():
    doc = fakes.Document("a.dwg")
    com.regen(doc)
    assert doc.regens == 1
