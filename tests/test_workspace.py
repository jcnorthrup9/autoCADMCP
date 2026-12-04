"""cadkit.workspace without AutoCAD: the xref listing is faked, the file logic is real.

The job tree reproduces Awad (20-3383): the sheet's xref paths are `.\\<name>.dwg`, but the
files live in `xref\\`, and an archived copy of the same files sits in a `_working` folder and in
JohnExport, where a name search must not pick them up.
"""
from __future__ import annotations

import os

import pytest

from cadkit import paths, workspace
from cadkit.results import Refused
from cadkit.workspace import Workspace, Xref

CAD = "03 - CAD Files"
PLAN = "20-X- Floor Plans.dwg"
ELEV = "20-X- Elevations.dwg"
SHEET = "20-3383 A3.1 - Proposed Floor Plan.dwg"


@pytest.fixture
def job(tmp_path):
    j = tmp_path / "job"
    for rel, body in [
        (f"{CAD}/{SHEET}", b"sheet"),
        (f"{CAD}/xref/{PLAN}", b"plan"),
        (f"{CAD}/xref/{ELEV}", b"elev"),
        (f"{CAD}/xref/title.dwg", b"tb"),
        (f"JohnExport/CAD-FILES/xref/{PLAN}", b"exported copy"),
        (f"JohnExport/_working/s/{CAD}/xref/{PLAN}", b"archived copy"),
    ]:
        (j / rel).parent.mkdir(parents=True, exist_ok=True)
        (j / rel).write_bytes(body)
    return j


#: What each drawing xrefs, keyed by filename. The sheet's paths are the Awad ones.
GRAPH = {
    SHEET: [Xref("20-X- Floor Plans", f".\\{PLAN}", False),
            Xref("20-X- Title Block", "xref\\title.dwg", False)],
    PLAN: [Xref("20-X- Elevations", ELEV, False)],     # nested, beside the plan
    ELEV: [Xref("ghost", "nowhere.dwg", True)],         # an overlay two levels down: ignored
    "title.dwg": [],
}


def lister(path):
    return GRAPH[os.path.basename(path)]


@pytest.fixture
def ws(job):
    p = paths.Paths(job=job, env={paths.STATE_ENV: "JohnExport/_claude"})
    return Workspace.create(p, "awad a3.1")


def test_the_awad_layout_stages_one_canonical_copy_and_an_alias(ws, job):
    ws.stage(str(job / CAD / SHEET), lister=lister)
    by = {e.staged.replace(os.sep, "/"): e for e in ws.entries}
    assert by[f"{CAD}/{SHEET}"].role == "target"
    assert by[f"{CAD}/xref/{PLAN}"].role == "resolution"
    alias = by[f"{CAD}/{PLAN}"]                 # where `.\\` points from the sheet
    assert alias.role == "alias" and alias.alias_of.replace(os.sep, "/") == f"{CAD}/xref/{PLAN}"
    assert by[f"{CAD}/xref/{ELEV}"].role == "resolution"   # nested, found beside the plan
    assert f"{CAD}/xref/title.dwg" in by                      # resolved as saved, no alias
    assert not any("ghost" in e.note for e in ws.entries)
    # the search never reached the archived or exported copies
    assert all(b"copy" not in open(ws.path(e), "rb").read() for e in ws.entries)
    assert ws.root.replace(os.sep, "/").startswith(str(job).replace(os.sep, "/") + "/JohnExport/")


def test_the_manifest_round_trips(ws, job):
    ws.stage(str(job / CAD / SHEET), lister=lister)
    again = Workspace.load(ws.root)
    assert [e.staged for e in again.entries] == [e.staged for e in ws.entries]


def test_an_edit_to_the_canonical_xref_reaches_the_alias_on_refresh(ws, job):
    ws.stage(str(job / CAD / SHEET), lister=lister)
    canon = ws.path(os.path.join(CAD, "xref", PLAN))
    with open(canon, "ab") as fh:
        fh.write(b" edited")
    assert ws.status()["files"][[e.role for e in ws.entries].index("alias")]["stale"]
    assert ws.refresh_aliases() == [os.path.join(CAD, PLAN)]
    assert open(ws.path(os.path.join(CAD, PLAN)), "rb").read() == b"plan edited"


def test_editing_a_resolution_file_is_flagged_and_listed_for_promotion(ws, job):
    ws.stage(str(job / CAD / SHEET), lister=lister)
    with open(ws.path(os.path.join(CAD, "xref", PLAN)), "ab") as fh:
        fh.write(b"!")
    st = ws.status()
    assert any("RESOLUTION FILE EDITED" in f for f in st["flags"])
    (p,) = ws.promotions()
    assert p["to"] == str(job / CAD / "xref" / PLAN) and not p["conflict"]


def test_staging_the_xref_as_a_target_too_upgrades_its_role(ws, job):
    ws.stage(str(job / CAD / SHEET), lister=lister)
    ws.stage(str(job / CAD / "xref" / PLAN), lister=lister)
    e = ws.entry_for_origin(str(job / CAD / "xref" / PLAN))
    assert e.role == "target"
    assert sum(1 for x in ws.entries if x.origin == e.origin) == 1


def test_an_original_changed_since_staging_is_a_conflict(ws, job):
    ws.stage(str(job / CAD / SHEET), lister=lister)
    with open(ws.path(os.path.join(CAD, SHEET)), "ab") as fh:
        fh.write(b"mine")
    (job / CAD / SHEET).write_bytes(b"someone else's save")
    st = ws.status()
    assert any(f.startswith("CONFLICT") for f in st["flags"])
    assert ws.promotions()[0]["conflict"]


def test_nothing_is_ever_written_into_the_job_outside_the_state_root(ws, job):
    before = {str(p): p.read_bytes() for p in job.rglob("*")
              if p.is_file() and "_claude" not in p.parts}
    ws.stage(str(job / CAD / SHEET), lister=lister)
    with open(ws.path(os.path.join(CAD, SHEET)), "ab") as fh:
        fh.write(b"x")
    ws.promotions()
    after = {str(p): p.read_bytes() for p in job.rglob("*")
             if p.is_file() and "_claude" not in p.parts}
    assert after == before


def test_an_absolute_path_into_the_job_is_flagged(ws, job):
    g = {SHEET: [Xref("p", str(job / CAD / "xref" / PLAN), False)], PLAN: []}
    ws.stage(str(job / CAD / SHEET), lister=lambda p: g[os.path.basename(p)])
    assert any("ORIGINAL" in f for f in ws.flags)


def test_an_ambiguous_name_is_refused_with_candidates(ws, job):
    """Two matches both inside the host's folder tree: no preference settles it."""
    (job / CAD / "old" / PLAN).parent.mkdir()
    (job / CAD / "old" / PLAN).write_bytes(b"x")
    g = {SHEET: [Xref("p", "gone\\" + PLAN, False)]}
    with pytest.raises(Refused, match="ambiguous") as ei:
        ws.stage(str(job / CAD / SHEET), lister=lambda p: g[os.path.basename(p)])
    assert len(ei.value.detail["candidates"]) == 3   # both near ones, and the JohnExport copy


def test_a_hint_settles_an_ambiguous_name(ws, job):
    (job / "other" / PLAN).parent.mkdir()
    (job / "other" / PLAN).write_bytes(b"x")
    g = {SHEET: [Xref("p", "gone\\" + PLAN, False)], PLAN: []}
    ws.stage(str(job / CAD / SHEET), lister=lambda p: g[os.path.basename(p)],
             hints={PLAN: str(job / "other" / PLAN)})
    assert ws.entry_for_origin(str(job / "other" / PLAN))


def test_parse_xrefs_reads_the_console_log():
    xs = workspace.parse_xrefs("noise\nXREF|A|36|.\\a.dwg\nXREF|B|44|C:/x/b.dwg\n")
    assert [(x.name, x.path, x.overlay) for x in xs] == [
        ("A", ".\\a.dwg", False), ("B", "C:/x/b.dwg", True)]


def test_xref_lisp_respects_the_console_line_limit():
    from cadkit.headless import MAX_LINE
    assert all(len(ln) <= MAX_LINE for ln in workspace.XREF_LISP)
