"""Invariant 2: no write without a dry run, and five separate gates between them."""
from __future__ import annotations

import os
import time

import pytest

from cadkit.results import Refused
from cadkit.sidecar import Op, ops_digest
from cadmcp.planstore import PlanStore, plan_hash

CODE = "ops.modify(e, {'InsertionPoint': (1.0, 2.0, 0.0)})"
OPS = [Op.modify("2C0B3", {"InsertionPoint": [0.0, 0.0, 0.0]},
                 {"InsertionPoint": [1.0, 2.0, 0.0]}, layer="A-ANNO-NOTE")]


@pytest.fixture
def dwg(tmp_path):
    p = tmp_path / "S3.1.dwg"
    p.write_bytes(b"pretend drawing")
    return str(p)


@pytest.fixture
def store(tmp_path):
    return PlanStore(str(tmp_path / "plans"), ttl=900.0)


def test_a_plan_can_be_saved_and_reloaded(store, dwg):
    rec = store.save(CODE, dwg, OPS, intent="place callouts")
    again = store.load(rec["plan_id"])
    assert again["plan_hash"] == rec["plan_hash"]
    assert again["intent"] == "place callouts"
    assert again["ops_digest"] == ops_digest(OPS)


def test_the_plan_records_the_code_verbatim(store, dwg):
    """A sidecar that cannot show what was run is not a record."""
    assert store.save(CODE, dwg, OPS)["code"] == CODE


def test_a_matching_claim_succeeds(store, dwg):
    rec = store.save(CODE, dwg, OPS)
    assert store.claim(rec["plan_id"], CODE, dwg, OPS,
                       given_hash=rec["plan_hash"])["plan_id"] == rec["plan_id"]


# ------------------------------------------------------------------ the five gates
def test_gate_0_no_plan_at_all(store, dwg):
    """The default refusal: a write without a dry run."""
    with pytest.raises(Refused) as ex:
        store.claim("deadbeefdeadbeef", CODE, dwg, OPS)
    assert "Run cad_plan first" in str(ex.value)


def test_gate_1_an_expired_plan(tmp_path, dwg):
    store = PlanStore(str(tmp_path / "plans"), ttl=0.01)
    rec = store.save(CODE, dwg, OPS)
    time.sleep(0.05)
    with pytest.raises(Refused) as ex:
        store.claim(rec["plan_id"], CODE, dwg, OPS)
    assert "expired" in str(ex.value)


def test_gate_2_a_forged_hash(store, dwg):
    rec = store.save(CODE, dwg, OPS)
    with pytest.raises(Refused) as ex:
        store.claim(rec["plan_id"], CODE, dwg, OPS, given_hash="sha256:nope")
    assert "plan_hash mismatch" in str(ex.value)


def test_gate_3_edited_code(store, dwg):
    """cad_modify runs the code that was dry-run, not an edited version of it."""
    rec = store.save(CODE, dwg, OPS)
    with pytest.raises(Refused) as ex:
        store.claim(rec["plan_id"], CODE + "  # tweak", dwg, OPS,
                    given_hash=rec["plan_hash"])
    assert "differs from what was planned" in str(ex.value)


def test_gate_4_the_file_was_written(store, dwg):
    rec = store.save(CODE, dwg, OPS)
    time.sleep(0.01)
    with open(dwg, "ab") as fh:
        fh.write(b"someone saved")
    with pytest.raises(Refused) as ex:
        store.claim(rec["plan_id"], CODE, dwg, OPS, given_hash=rec["plan_hash"])
    assert "has been written since" in str(ex.value)


def test_gate_4_a_different_drawing(store, dwg, tmp_path):
    rec = store.save(CODE, dwg, OPS)
    other = tmp_path / "other.dwg"
    other.write_bytes(b"pretend drawing")
    with pytest.raises(Refused) as ex:
        store.claim(rec["plan_id"], CODE, str(other), OPS, given_hash=rec["plan_hash"])
    assert "was made for" in str(ex.value)


def test_gate_5_the_drawing_moved_underneath(store, dwg):
    """The gate that matters: an unsaved COM edit moves nothing an mtime would show, so the
    plan is re-derived against the live drawing and compared."""
    rec = store.save(CODE, dwg, OPS)
    moved = [Op.modify("2C0B3", {"InsertionPoint": [9.0, 9.0, 0.0]},
                       {"InsertionPoint": [1.0, 2.0, 0.0]}, layer="A-ANNO-NOTE")]
    with pytest.raises(Refused) as ex:
        store.claim(rec["plan_id"], CODE, dwg, moved, given_hash=rec["plan_hash"])
    assert "changed under plan" in str(ex.value)
    assert "unsaved COM edit" in str(ex.value)


def test_gate_5_catches_a_vanished_target(store, dwg):
    """18 targets becoming 12 between plan and write must not pass."""
    rec = store.save(CODE, dwg, OPS + [Op.modify("OTHER", {"x": 1.0}, {"x": 2.0})])
    with pytest.raises(Refused) as ex:
        store.claim(rec["plan_id"], CODE, dwg, OPS, given_hash=rec["plan_hash"])
    assert "changed under plan" in str(ex.value)


def test_gate_5_tolerates_float_noise(store, dwg):
    """COM returns -982.15736116877; a re-read must still match."""
    rec = store.save(CODE, dwg, OPS)
    jittered = [Op.modify("2C0B3", {"InsertionPoint": [1e-9, 2e-10, 0.0]},
                          {"InsertionPoint": [1.0, 2.0, 0.0]}, layer="A-ANNO-NOTE")]
    #: 1e-9 rounds to 0.0 at 6 places, which is the same value the plan recorded.
    store.claim(rec["plan_id"], CODE, dwg, jittered, given_hash=rec["plan_hash"])


# ------------------------------------------------------------------ replay
def test_a_claimed_plan_cannot_be_applied_twice(store, dwg):
    rec = store.save(CODE, dwg, OPS)
    store.claim(rec["plan_id"], CODE, dwg, OPS, given_hash=rec["plan_hash"])
    store.mark_claimed(rec["plan_id"], "20261118T0000Z-abcd1234")
    with pytest.raises(Refused) as ex:
        store.claim(rec["plan_id"], CODE, dwg, OPS, given_hash=rec["plan_hash"])
    assert "already applied" in str(ex.value)


# ------------------------------------------------------------------ hashing
def test_the_hash_covers_code_drawing_mtime_and_work():
    base = plan_hash("code", r"C:\a.dwg", 1, "sha256:x")
    assert plan_hash("other", r"C:\a.dwg", 1, "sha256:x") != base
    assert plan_hash("code", r"C:\b.dwg", 1, "sha256:x") != base
    assert plan_hash("code", r"C:\a.dwg", 2, "sha256:x") != base
    assert plan_hash("code", r"C:\a.dwg", 1, "sha256:y") != base


def test_the_hash_ignores_path_case():
    assert (plan_hash("c", r"C:\A.DWG", 1, "d")
            == plan_hash("c", r"c:\a.dwg", 1, "d"))


# ------------------------------------------------------------------ housekeeping
def test_a_bad_plan_id_is_refused_not_joined_into_a_path(store):
    with pytest.raises(Refused):
        store.load("../../etc/passwd")


def test_gc_sweeps_old_plans(store, dwg):
    rec = store.save(CODE, dwg, OPS)
    path = os.path.join(store.dir, f"{rec['plan_id']}.json")
    old = time.time() - 200_000
    os.utime(path, (old, old))
    assert store.gc(older_than=86400.0) == 1
    assert not os.path.exists(path)


def test_gc_keeps_fresh_plans(store, dwg):
    store.save(CODE, dwg, OPS)
    assert store.gc(older_than=86400.0) == 0
