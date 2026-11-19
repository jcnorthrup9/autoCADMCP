"""MText normalisation. Ported from the source library's only real unit test.

That test exists because there are **two independent implementations** of the same
normalisation -- `norm`, a chain of regex substitutions, and `norm_map`, a single hand-written
pass that also tracks positions -- and the whole module is worthless if they disagree. The
reference cases and the real on-sheet string below are carried over verbatim.
"""
from __future__ import annotations

import time

import pytest

from cadkit import text as T

#: Reference cases, verbatim from the source's test_ndlib.py.
CASES = [
    (r"\pxsm1;{\fArial Baltic|b0|i0|c186|p34;\H0.83333x;GENERAL NOTES}", "general notes"),
    (r"LINE ONE\PLINE TWO", "line one line two"),
    (r"3\S1/2;\" DIA.", '31/2" dia.'),
    ("%%uUNDERLINED%%u TEXT 45%%d 1/2%%c", "underlined text 45° 1/2ø"),
    (r"\pxqc;A0.0", "a0.0"),
    (r"APPROVED \LICBO\l INSPECTION", "approved icbo inspection"),
    (r"A\~B", "a b"),
    ("50%%% MIN.", "50% min."),
    (r"{\fArial|b1;BOLD}\P\P{\fArial|b0;plain}", "bold plain"),
    (r"\A1;\W0.8;TEXT", "text"),
    (r"{\C1;RED} {\C256;BY LAYER}", "red by layer"),
    ("", ""),
    ("   ", ""),
    (r"\P\P\P", ""),
]

#: A real column opener as the drawing reports it -- nested font runs, height changes,
#: paragraph breaks and numbered notes in one entity.
REAL = (r"{\fArial Baltic|b0|i0|c186|p34;\H2.66667x;PLUMBING"
        r"\fArial Baltic|b0|i0|c0|p34; (CONT.)\fArial Baltic|b0|i0|c186|p34;"
        r"\P\H0.375x;\P21.  ALL PLUMBING CONVEYING WATER FOR HUMAN CONSUMPTION SHALL"
        r" COMPLY WITH AB 1953 FOR LEAD CONTENT.\P22.  HOSE BIBBS SHALL HAVE"
        r" NON-REMOVABLE BACKFLOW PREVENTERS (CPC 603.4.7).")


# ------------------------------------------------------------------ norm
@pytest.mark.parametrize("raw,want", CASES, ids=[c[1][:24] or "empty" for c in CASES])
def test_norm_reference_cases(raw, want):
    assert T.norm(raw) == want


def test_a_paragraph_break_is_a_break_not_a_deletion():
    """Treating `\\P` as nothing joins two lines into one word."""
    assert T.norm(r"LINE ONE\PLINE TWO") == "line one line two"
    assert "onel" not in T.norm(r"LINE ONE\PLINE TWO")


def test_a_stacked_fraction_keeps_both_halves():
    assert T.norm(r"3\S1/2;\" DIA.") == '31/2" dia.'
    assert T.norm(r"\S1^2;") == "1/2"


def test_the_legacy_name_is_the_same_function():
    """The playbook and 53 scripts spell it NORM."""
    assert T.NORM is T.norm


# ------------------------------------------------------------------ the two implementations
@pytest.mark.parametrize("raw", [c[0] for c in CASES] + [REAL])
def test_norm_map_agrees_with_norm(raw):
    """The reason this module has a test at all."""
    key, _idx = T.norm_map(raw)
    assert key == T.norm(raw)


@pytest.mark.parametrize("raw", [c[0] for c in CASES] + [REAL])
def test_the_index_is_the_same_length_as_the_key(raw):
    key, idx = T.norm_map(raw)
    assert len(idx) == len(key)


@pytest.mark.parametrize("raw", [c[0] for c in CASES] + [REAL])
def test_the_index_is_in_range_and_monotonic(raw):
    _key, idx = T.norm_map(raw)
    if not idx:
        return
    assert min(idx) >= 0
    assert max(idx) < max(1, len(raw))
    assert list(idx) == sorted(idx)


# ------------------------------------------------------------------ raw_span
def test_raw_span_round_trips_every_word_of_the_real_string():
    """The property that makes a surgical edit possible: every word of the key can be lifted
    back out of the raw string and still normalise to itself."""
    key, idx = T.norm_map(REAL)
    pos = 0
    checked = 0
    for word in key.split(" "):
        i = key.index(word, pos)
        span = T.raw_span(REAL, i, i + len(word), idx)
        assert T.norm(span) == word, f"{word!r} lifted to {span!r}"
        pos = i + len(word)
        checked += 1
    assert checked > 20


def test_raw_span_of_an_empty_range_is_empty():
    assert T.raw_span(REAL, 5, 5) == ""


def test_raw_span_clamps_out_of_range_indices():
    assert T.raw_span("ABC", 0, 999) == "ABC"


# ------------------------------------------------------------------ splitting
def test_split_isolates_an_appended_tail():
    """The operation behind "this drawing is missing a note the other one has"."""
    short = r"{\fArial;\H2.0x;PLUMBING\P\H0.375x;\P1.  FIRST NOTE."
    long = short + r"\P2.  SECOND NOTE ADDED LATER."
    head, tail = T.raw_split_at_norm_len(long, T.norm_len(short))
    assert T.norm(head) == T.norm(short)
    assert tail == r"\P2.  SECOND NOTE ADDED LATER."


def test_splitting_at_the_full_length_leaves_no_tail():
    _head, tail = T.raw_split_at_norm_len(REAL, T.norm_len(REAL))
    assert tail == ""


def test_splitting_at_zero_leaves_everything():
    head, tail = T.raw_split_at_norm_len(REAL, 0)
    assert head == "" and tail == REAL


# ------------------------------------------------------------------ masking
def test_mask_catches_a_permit_number():
    assert T.mask("permit b26-08912")[0] == "permit <PERMIT>"


def test_mask_catches_a_two_digit_apn_group():
    """The scar: `\\d{3}-\\d{3}-\\d{3}` missed Fresno County's two-digit last group, and a
    sheet diff then offered to copy one parcel number onto another drawing."""
    masked, hits = T.mask("apn 578-140-42")
    assert masked == "apn <APN>"
    assert "<APN>" in hits


def test_mask_catches_a_three_digit_apn_group_too():
    assert T.mask("apn 578-140-423")[0] == "apn <APN>"


def test_mask_catches_an_area_and_a_lot():
    masked, hits = T.mask("lot 1 area 2,418 sq. ft.")
    assert "<LOT>" in masked and "<AREA>" in masked
    assert set(hits) == {"<LOT>", "<AREA>"}


def test_mask_catches_a_filename():
    assert T.mask("x a0.0 - general notes sheet.dwg")[0] == \
        "x a0.0 - general notes sheet<DWG>"


def test_innocent_percentages_survive():
    """A slope is not volatile; masking it would make two identical notes look different."""
    assert T.mask("slope 5% min. within 10 feet")[0] == "slope 5% min. within 10 feet"


def test_two_lot_variants_mask_to_the_same_key():
    """The whole purpose: "do these two sheets say the same thing, allowing for the bits that
    MUST differ?"."""
    assert T.mask(T.norm("LOT 1 PLAN"))[0] == T.mask(T.norm("LOT 2 PLAN"))[0]


def test_extra_patterns_can_be_supplied_per_job():
    """Drawing numbers like 2047/2071 are one job's values, so they are not built in."""
    masked, hits = T.mask("job 2047 sheet", ((r"\b(2047|2071)\b", "<NUM>"),))
    assert masked == "job <NUM> sheet"
    assert "<NUM>" in hits


def test_the_builtin_patterns_do_not_mask_a_bare_number():
    """Deliberate: a bare number is job-specific, and over-masking hides real differences."""
    assert T.mask("job 2047 sheet")[0] == "job 2047 sheet"


# ------------------------------------------------------------------ deriving edits
A = ("FINGER JOINTED STUDS MUST BE GRADE STAMPED BY AN APPROVED ICBO INSPECTION AGENCY")


def test_a_one_word_substitution_is_derived():
    assert T.derive_edits(A.replace("ICBO", "ICC"), A) == [["ICBO", "ICC"]]


def test_a_code_year_substitution_is_derived():
    assert T.derive_edits("PER THE 2025 CRC R802.7", "PER THE 2022 CRC R802.7") == \
        [["2022", "2025"]]


def test_unrelated_sentences_derive_nothing():
    """Otherwise two unrelated strings yield a pile of meaningless word swaps, which would
    then be WRITTEN."""
    assert T.derive_edits("COMPLETELY DIFFERENT SENTENCE", A) is None


def test_identical_strings_derive_nothing():
    assert T.derive_edits(A, A) is None


def test_an_ambiguous_old_span_is_refused():
    """If `old` occurs twice, applying the edit could hit the wrong one."""
    dup = "SEE NOTE 3. ALSO SEE NOTE 3."
    assert T.derive_edits(dup.replace("NOTE 3", "NOTE 4", 1), dup) is None


def test_derived_edits_apply_cleanly_to_a_formatted_raw_string():
    """The point of lifting through norm_map: formatting outside the edit survives."""
    target = r"{\fArial;APPROVED \LICBO\l INSPECTION AGENCY}"
    source = r"{\fArial;APPROVED \LICC\l INSPECTION AGENCY}"
    edits = T.derive_edits(source, target)
    assert edits, "no edits derived for the formatted case"
    out = target
    for old, new in edits:
        assert out.count(old) == 1
        out = out.replace(old, new, 1)
    assert T.norm(out) == T.norm(source)
    assert out.startswith(r"{\fArial;"), "the format run must survive"


# ------------------------------------------------------------------ edit_risk
def test_no_edits_is_no_risk():
    assert T.edit_risk(None) is None
    assert T.edit_risk([]) is None


def test_a_digits_only_edit_is_refused():
    """Load calculations derived from one building's floor area. The buildings are not the
    same size, so copying the numbers is simply false."""
    why = T.edit_risk([["3,621", "3,591"], ["13,871", "13,841"]])
    assert why and "digits-only" in why


def test_an_edit_touching_volatile_text_is_refused():
    why = T.edit_risk([["b26-08912", "b26-09111"]])
    assert why and "volatile" in why


def test_volatile_detection_survives_formatting_split_across_font_runs():
    """A parcel number broken across font runs looks like a formatting difference to a raw
    comparison, which once called the edit safe."""
    split = r"578-140-4}2{\fArial Baltic|b0;"
    why = T.edit_risk([[split, "578-140-43"]])
    assert why and "volatile" in why


def test_overlapping_edits_are_refused():
    """Applied in order, the second rewrites what the first just produced."""
    why = T.edit_risk([["ENTRY, KITCHEN,", "KITCHEN,"],
                       ["KITCHEN,", "KITCHEN, DINING AREA,"]])
    assert why and "overlapping" in why


def test_an_edit_that_only_deletes_is_refused():
    why = T.edit_risk([["APPROVED ICBO INSPECTION AGENCY", "APPROVED ICBO INSPECTION"]])
    assert why and "deletes" in why


def test_a_plain_wording_change_is_allowed():
    assert T.edit_risk([["ICBO", "ICC"]]) is None


# ------------------------------------------------------------------ helpers
def test_digits_only_change():
    assert T.digits_only_change("SPAN 14'-6\"", "SPAN 16'-0\"")
    assert not T.digits_only_change("ICBO AGENCY", "ICC AGENCY")
    assert not T.digits_only_change("SAME", "SAME")


def test_the_title_block_fence_is_layer_name_only():
    assert T.is_tb_layer("Title Block")
    assert T.is_tb_layer("TITLEBLOCK")
    assert T.is_tb_layer("Sheet Number")
    assert not T.is_tb_layer("A-ROOM LABEL")
    assert not T.is_tb_layer("")


def test_container_detection():
    assert T.is_container([[0, 0], [36, 24]]) is True
    assert T.is_container([[0, 0], [5, 2]]) is False


def test_outside_sheet_detection():
    assert T.outside_sheet([[-0.28, 3.0], [-0.05, 5.58]]) is True
    assert T.outside_sheet([[16.74, 0.49], [21.92, 2.77]]) is False


def test_a_note_overflowing_below_the_sheet_is_detected():
    """A real overflow: text that runs off the bottom does not print."""
    assert T.outside_sheet([[16.74, -2.99], [21.92, 22.61]]) is True


# ------------------------------------------------------------------ performance
def test_norm_map_is_linear_not_quadratic():
    """The predecessor search was O(n^2) and hung on a long column of notes.

    Sized by repeating a real entity until the input is large, rather than by a magic
    multiplier -- the raw string is mostly formatting codes, so "40 copies" is not a
    statement about size.
    """
    reps = -(-60_000 // len(REAL))          # ceil-divide up to ~60k raw characters
    big = REAL * reps
    assert len(big) > 50_000

    t0 = time.time()
    key, idx = T.norm_map(big)
    T.raw_span(big, 100, 400, idx)
    T.raw_split_at_norm_len(big, len(key) // 2)
    elapsed = time.time() - t0

    assert elapsed < 2.0, f"took {elapsed:.2f}s on {len(big)} characters"
    assert len(key) == len(idx)
    #: Normalising strips the formatting, so the key is a fraction of the raw string.
    assert 0.2 < len(key) / len(big) < 0.9
