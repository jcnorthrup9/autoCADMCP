"""Invariant 1: no write without a sidecar -- and no sidecar that cannot be replayed."""
from __future__ import annotations

import json
import os
import time

import pytest

from cadkit import sidecar as sc
from cadkit.results import Refused


def _modify_record(dwg="C:/job/2071/S3.1.dwg"):
    s = sc.Sidecar(dwg, intent="place Lot 1's callouts on Lot 2")
    s.add(sc.Op.modify("2C0B3",
                       {"InsertionPoint": [-982.15736116877, 3175.886236, 0.0],
                        "dyn.Angle2": 4.712389},
                       {"InsertionPoint": [148.46, 1358.21, 0.0],
                        "dyn.Angle2": 1.570796},
                       layer="A-ANNO-NOTE"))
    return s


# ------------------------------------------------------------------ shape
def test_schema_is_stamped_from_the_first_write():
    """These are permanent records, so the version cannot be retrofitted later."""
    assert _modify_record().finalise()["schema"] == sc.SCHEMA


def test_counts_are_derived_not_declared():
    s = _modify_record()
    s.add(sc.Op.create("228CF", {"kind": "Line"}, layer="D-DETAIL-LINE"))
    counts = s.finalise()["counts"]
    assert counts == {"modify": 1, "create": 1, "delete": 0, "total": 2}


def test_ops_are_indexed_in_order():
    s = _modify_record()
    s.add(sc.Op.create("A", {"kind": "Line"}, layer="L"))
    assert [o["i"] for o in s.finalise()["ops"]] == [0, 1]


def test_an_unknown_op_kind_is_refused():
    with pytest.raises(Refused):
        _modify_record().add({"kind": "teleport", "handle": "X"})


def test_floats_are_rounded_so_a_rerun_can_match():
    """COM returns -982.15736116877; a dry re-run must reproduce the digest."""
    op = _modify_record().finalise()["ops"][0]
    assert op["before"]["InsertionPoint"][0] == -982.157361


# ------------------------------------------------------------------ the irreversible delete
def test_a_delete_without_a_restore_spec_is_refused_at_record_time():
    """Invariant 1 taken to its conclusion: a change we cannot undo is not one we make."""
    with pytest.raises(Refused) as ex:
        _modify_record().add(sc.Op.delete("1C170", None, layer="A-ANNO-NOTE"))
    assert "never be undone" in str(ex.value)


def test_a_delete_with_a_restore_spec_is_accepted():
    s = _modify_record()
    s.add(sc.Op.delete("1C170", {"kind": "InsertBlock", "name": "CALLOUT"},
                       layer="A-ANNO-NOTE"))
    assert s.finalise()["counts"]["delete"] == 1


# ------------------------------------------------------------------ digests
def test_the_digest_ignores_op_order():
    """Handles are sorted, so two dry runs that found the same work agree."""
    a = [sc.Op.modify("A", {"x": 1.0}, {"x": 2.0}), sc.Op.modify("B", {"x": 3.0}, {"x": 4.0})]
    assert sc.ops_digest(a) == sc.ops_digest(list(reversed(a)))


def test_the_digest_survives_float_noise_below_the_rounding():
    a = [sc.Op.modify("A", {"x": 1.0000000004}, {"x": 2.0})]
    b = [sc.Op.modify("A", {"x": 1.0000000001}, {"x": 2.0})]
    assert sc.ops_digest(a) == sc.ops_digest(b)


def test_the_digest_changes_when_the_work_changes():
    a = [sc.Op.modify("A", {"x": 1.0}, {"x": 2.0})]
    b = [sc.Op.modify("A", {"x": 1.0}, {"x": 2.5})]
    assert sc.ops_digest(a) != sc.ops_digest(b)


def test_the_digest_changes_when_the_handle_set_changes():
    """A drawing that moved under you must not pass the hash match."""
    a = [sc.Op.modify("A", {"x": 1.0}, {"x": 2.0})]
    b = a + [sc.Op.modify("B", {"x": 1.0}, {"x": 2.0})]
    assert sc.ops_digest(a) != sc.ops_digest(b)


# ------------------------------------------------------------------ on disk
def test_write_lands_in_a_dated_folder_and_indexes_itself(tmp_path):
    path = _modify_record().write(str(tmp_path))
    data = json.loads(open(path, encoding="utf-8").read())
    assert data["op_id"] in path
    #: YYYY/MM, so a long submittal's records stay browsable.
    rel = os.path.relpath(path, tmp_path).replace(os.sep, "/").split("/")
    assert len(rel) == 3 and rel[0].isdigit() and len(rel[0]) == 4 and len(rel[1]) == 2

    index = (tmp_path / sc.INDEX_NAME).read_text(encoding="utf-8").strip().splitlines()
    assert len(index) == 1
    row = json.loads(index[0])
    assert row["op_id"] == data["op_id"]
    assert row["counts"]["modify"] == 1


def test_the_index_appends_one_line_per_op(tmp_path):
    """An auditor reads one file to see the whole history."""
    for _ in range(3):
        _modify_record().write(str(tmp_path))
    lines = (tmp_path / sc.INDEX_NAME).read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 3


def test_round_trip_through_disk(tmp_path):
    path = _modify_record().write(str(tmp_path))
    data = sc.read(path)
    assert data["schema"] == sc.SCHEMA
    assert data["ops"][0]["handle"] == "2C0B3"


def test_target_stat_records_the_drawing_it_touched(tmp_path):
    dwg = tmp_path / "x.dwg"
    dwg.write_bytes(b"not really a dwg")
    s = sc.Sidecar(str(dwg)).target_stat()
    s.add(sc.Op.modify("A", {"x": 1.0}, {"x": 2.0}))
    data = s.finalise()
    assert data["target"]["size"] == 16
    assert data["target"]["mtime_ns"] > 0


def test_mark_undone_stamps_the_original(tmp_path):
    path = _modify_record().write(str(tmp_path))
    sc.mark_undone(path, "20261118T0000Z-deadbeef")
    data = sc.read(path)
    assert data["undo"]["status"] == "undone"
    assert data["undo"]["undone_by"] == "20261118T0000Z-deadbeef"


def test_op_ids_are_unique():
    """No lock is held, so uniqueness has to come from the id itself."""
    ids = [sc.new_op_id() for _ in range(500)]
    assert len(set(ids)) == 500


def test_op_ids_sort_in_time_order():
    """An auditor reading the directory should see the submittal in sequence."""
    first = sc.new_op_id()
    time.sleep(1.05)
    second = sc.new_op_id()
    assert first < second


# ------------------------------------------------------------------ reversal
def test_reversing_a_modify_swaps_before_and_after():
    data = _modify_record().finalise()
    rev = sc.reverse(data)
    assert rev[0]["kind"] == "modify"
    assert rev[0]["after"] == data["ops"][0]["before"]


def test_reversing_runs_in_reverse_order():
    """Two edits to the same handle only undo correctly backwards."""
    s = sc.Sidecar("x.dwg")
    s.add(sc.Op.modify("A", {"x": 1.0}, {"x": 2.0}))
    s.add(sc.Op.modify("A", {"x": 2.0}, {"x": 3.0}))
    rev = sc.reverse(s.finalise())
    assert [o["before"]["x"] for o in rev] == [3.0, 2.0]
    assert [o["after"]["x"] for o in rev] == [2.0, 1.0]


def test_reversing_a_create_is_a_delete_with_no_restore():
    """Re-creating something the user asked to remove is not undo."""
    s = sc.Sidecar("x.dwg")
    s.add(sc.Op.create("228CF", {"kind": "Line"}, layer="D-DETAIL-LINE"))
    rev = sc.reverse(s.finalise())
    assert rev[0]["kind"] == "delete"
    assert rev[0]["layer"] == "D-DETAIL-LINE"


def test_reversing_a_delete_recreates_from_the_restore_spec():
    s = sc.Sidecar("x.dwg")
    s.add(sc.Op.delete("1C170", {"kind": "InsertBlock", "name": "CALLOUT"}, layer="L"))
    rev = sc.reverse(s.finalise())
    assert rev[0]["kind"] == "create"
    assert rev[0]["after"]["name"] == "CALLOUT"


def test_unapplied_ops_are_not_reversed():
    s = sc.Sidecar("x.dwg")
    s.add(sc.Op.modify("A", {"x": 1.0}, {"x": 2.0}, applied=False))
    assert sc.reverse(s.finalise()) == []


# ------------------------------------------------------------------ fp_undo's guarantee
def test_a_recorded_layer_permits_the_delete():
    op = {"handle": "A", "layer": "D-DETAIL-LINE"}
    sc.may_delete(op, allowlist=None, current_layer="D-DETAIL-LINE")


def test_an_entity_moved_to_another_layer_is_not_deleted():
    """The strengthening over fp_undo: a stale handle cannot match a layer it never
    recorded, so the recorded layer is a better guard than any allowlist."""
    with pytest.raises(Refused) as ex:
        sc.may_delete({"handle": "A", "layer": "D-DETAIL-LINE"},
                      allowlist={"D-DETAIL-LINE"}, current_layer="S-BEAM")
    assert "moved or reused" in str(ex.value)


def test_a_legacy_handle_inside_the_allowlist_is_deletable():
    sc.may_delete({"handle": "A", "layer": None},
                  allowlist={"d-detail-line"}, current_layer="D-DETAIL-LINE")


def test_a_legacy_handle_outside_the_allowlist_is_refused():
    """fp_undo's own words: a stale or wrong handle file cannot delete someone else's work."""
    with pytest.raises(Refused) as ex:
        sc.may_delete({"handle": "A", "layer": None},
                      allowlist={"D-DETAIL-LINE"}, current_layer="S-BEAM")
    assert "not in the allowlist" in str(ex.value)


def test_no_recorded_layer_and_no_allowlist_refuses():
    with pytest.raises(Refused) as ex:
        sc.may_delete({"handle": "A", "layer": None}, allowlist=None, current_layer="X")
    assert "undo_ok_layers" in str(ex.value)


# ------------------------------------------------------------------ adopting the old ones
def test_adopts_the_s31_place_shape(tmp_path):
    """s31_l2_place.py is PLAYBOOK 46's named reference implementation; 421 sidecars of this
    family exist on disk."""
    legacy = {"dwg": "C:/job/2071/S3.1.dwg",
              "rows": [{"h": "2C0B3", "det": "04",
                        "before": {"x": -982.157, "y": 3175.886, "a2": 4.712, "d1": 45.25},
                        "after": {"x": 148.46, "y": 1358.21, "a2": 1.571, "d1": 45.25}}]}
    path = tmp_path / "s31_l2_place.json"
    path.write_text(json.dumps(legacy), encoding="utf-8")

    data = sc.read(str(path))
    assert data["schema"] == sc.SCHEMA
    op = data["ops"][0]
    assert op["kind"] == "modify"
    assert op["before"]["InsertionPoint"] == [-982.157, 3175.886, 0.0]
    assert op["before"]["dyn.Angle2"] == 4.712
    assert op["note"] == "04"


def test_an_adopted_record_can_be_reversed(tmp_path):
    legacy = {"dwg": "x.dwg", "rows": [{"h": "A", "before": {"x": 1.0, "y": 2.0},
                                        "after": {"x": 3.0, "y": 4.0}}]}
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps(legacy), encoding="utf-8")
    rev = sc.reverse(sc.read(str(path)))
    assert rev[0]["after"]["InsertionPoint"] == [1.0, 2.0, 0.0]


def test_adopts_the_mirror_created_shape(tmp_path):
    legacy = {"when": "2026-11-10", "mirror": 1268.92, "created": ["228CF", "228D0"]}
    path = tmp_path / "kn6_mirror_L2.json"
    path.write_text(json.dumps(legacy), encoding="utf-8")
    data = sc.read(str(path))
    assert data["counts"]["create"] == 2
    assert data["ops"][0]["layer"] is None, "no layer recorded, so undo needs the allowlist"


def test_an_unrecognised_legacy_shape_is_refused_not_guessed(tmp_path):
    path = tmp_path / "mystery.json"
    path.write_text(json.dumps({"something": "else"}), encoding="utf-8")
    with pytest.raises(Refused) as ex:
        sc.read(str(path))
    assert "unrecognised shape" in str(ex.value)


def test_adopts_a_handles_file(tmp_path):
    """24 writers in the source drop these and are reverted by fp_undo.py."""
    hf = tmp_path / "fp_draw_L1_handles.txt"
    hf.write_text("228CF\n228D0\n\n228D1\n", encoding="utf-8")
    data = sc.from_handle_file(str(hf), "C:/job/x.dwg", layer="D-DETAIL-LINE")
    assert data["counts"]["create"] == 3
    assert all(o["layer"] == "D-DETAIL-LINE" for o in data["ops"])
    assert data["adopted_from"]["handles"] == 3
