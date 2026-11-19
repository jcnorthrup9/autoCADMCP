"""The playbook, and the gate that makes reading it mandatory.

MCP_DESIGN §5 calls `cad_get_skill` the highest-value tool in the list. These tests run against
the real corpus shipped in the repo, not a fixture, because the thing most likely to break is
the corpus drifting out of the parser's shape.
"""
from __future__ import annotations

import json
import os

import pytest

from cadkit.results import Refused
from cadmcp import skill

SKILLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "cadmcp", "skills")


@pytest.fixture(scope="module")
def book():
    return skill.load(SKILLS)


# ------------------------------------------------------------------ the real corpus
def test_the_shipped_corpus_parses(book):
    assert len(book.order) > 40


def test_lettered_sections_are_ids_too(book):
    """`## 4b.` and `## 5b.` are real in the file; an int-only parser loses them."""
    for sub in ("4b", "4c", "4d", "5b"):
        assert sub in book.sections, f"section {sub} was dropped"


def test_section_ids_are_unique_and_ordered(book):
    assert len(book.order) == len(set(book.order))
    assert book.order[0] == "1"


def test_sections_about_the_source_job_s_own_scripts_are_not_served(book):
    """§9 is a hand-maintained index of 469 scripts that the server makes obsolete, and §46
    is about this migration. Serving either as drafting guidance would be wrong."""
    assert "9" not in book.sections
    assert "46" not in book.sections


def test_every_section_is_scoped(book):
    assert {e["scope"] for e in book.index()} == {"universal", "job"}


def test_the_job_specific_sections_are_the_measured_ones(book):
    """These carry numbers true of one drawing set -- a bearing wall 15in inside the roof
    edge, a beam tag bbox 110in wide. Served, but labelled, because a model applying them
    elsewhere would be inventing."""
    job = {e["id"] for e in book.index("job")}
    assert {"21", "25", "29", "45"} <= job
    assert "20" not in job, "counting ink instead of bounding boxes is universal"
    assert "41" not in job, "a fixed filename passing on a stale file is universal"


def test_slugs_resolve_as_well_as_numbers(book):
    by_num = book.get(["41"])[0]
    assert book.get([by_num["slug"]])[0]["title"] == by_num["title"]


def test_the_index_is_far_smaller_than_the_corpus(book):
    """A mandatory first call must not spend the budget it exists to protect."""
    index_size = len(json.dumps(book.index()))
    assert index_size < book.total_chars() / 5


def test_the_frozen_index_matches_the_corpus(book):
    """index.json is committed so slugs are stable and diffable; it must not go stale."""
    path = os.path.join(SKILLS, "index.json")
    assert os.path.exists(path), "run skill.write_index to freeze the index"
    frozen = json.loads(open(path, encoding="utf-8").read())
    assert frozen["sha256"] == book.sha256, "index.json is stale; re-freeze it"
    assert [s["id"] for s in frozen["sections"]] == book.order


def test_section_1_no_longer_claims_pillow_is_missing(book):
    """It said ezdxf, shapely and PIL were missing. All three are installed, and that claim
    was about to be served as guidance."""
    body = book.get(["1"])[0]["markdown"]
    assert "Pillow 13.0.0 OK" in body
    assert "shapely and PIL are MISSING" not in body


# ------------------------------------------------------------------ searching
def test_search_finds_the_ink_section(book):
    assert "20" in [e["id"] for e in book.search("count ink blank space")]


def test_search_returns_nothing_for_nonsense(book):
    assert book.search("xyzzy plugh frotz") == []


def test_search_ignores_tiny_words(book):
    assert book.search("a an of") == []


# ------------------------------------------------------------------ refusals
def test_an_unknown_section_is_refused_with_the_known_ids(book):
    with pytest.raises(Refused) as ex:
        book.get(["999"])
    assert "no such section" in str(ex.value)


def test_a_corpus_with_no_sections_is_refused():
    with pytest.raises(Refused):
        skill.Playbook("just prose, no headings", source="x.md")


def test_a_missing_corpus_is_refused(tmp_path):
    with pytest.raises(Refused) as ex:
        skill.load(str(tmp_path))
    assert "worse pywin32" in str(ex.value)


def test_a_job_local_playbook_is_honoured(tmp_path):
    """So an un-migrated job keeps working."""
    job = tmp_path / "job"
    (job / "_claude").mkdir(parents=True)
    (job / "_claude" / "PLAYBOOK.md").write_text(
        "# P\n\n## 1. Local rule\nbody\n", encoding="utf-8")
    b = skill.load(str(tmp_path / "empty-skills"), job=str(job))
    assert b.get(["1"])[0]["title"] == "Local rule"


# ------------------------------------------------------------------ the gate
def test_writers_refuse_until_the_skill_is_read():
    gate = skill.SkillGate(required=True)
    with pytest.raises(Refused) as ex:
        gate.require("cad_modify")
    assert "cad_get_skill" in str(ex.value)
    assert "stamped and built" in str(ex.value)


def test_reading_the_skill_opens_the_gate():
    gate = skill.SkillGate(required=True)
    gate.mark(skill.CORE_NAME, "abc123")
    gate.require("cad_modify")
    assert gate.sha == "abc123"


def test_the_gate_can_be_disabled_for_tests():
    skill.SkillGate(required=False).require("cad_modify")


def test_marking_some_other_skill_does_not_open_the_gate():
    gate = skill.SkillGate(required=True)
    gate.mark("something-else", "abc")
    with pytest.raises(Refused):
        gate.require("cad_plan")


def test_slugify_is_stable_and_bounded():
    """Six words, lowercase, punctuation dropped -- short enough to type."""
    assert skill.slugify("A guard that writes to a FIXED filename!") == \
        "a-guard-that-writes-to-a"
    assert skill.slugify("Xref frames") == "xref-frames"
