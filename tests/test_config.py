"""Conventions live in exactly one place, and the precedence is documented.

The user's call on MCP_DESIGN §8.1 was "assume PJC, config-overridable": hardcode the
conventions so `cad_check` can assert them hard, but let a different job override them in one
file rather than editing scattered literals.
"""
from __future__ import annotations

import re

from cadkit import config


# ------------------------------------------------------------------ the PJC defaults
def test_the_defaults_are_arch_d():
    cfg = config.Config()
    assert (cfg.sheet_w, cfg.sheet_h) == (36.0, 24.0)
    assert cfg.plot_origin == (0.0, 0.0)
    assert cfg.title_block_at == (0.0, 0.0)
    assert cfg.ctb == "PJCPlot.ctb"
    assert cfg.require_locked_viewports is True


def test_media_matching_accepts_arch_d_and_rejects_letter():
    """Invariant 3's teeth: this is the comparison that catches a sheet come back Letter."""
    cfg = config.Config()
    assert cfg.media_ok("ARCH_D_(36.00_x_24.00_Inches)")
    assert cfg.media_ok("arch d 36.00 x 24.00 inches")
    assert not cfg.media_ok("Letter")
    assert not cfg.media_ok("ANSI_D_(34.00_x_22.00_Inches)")


def test_an_empty_media_hint_disables_the_check():
    assert config.Config(media_hint="").media_ok("anything at all")


def test_media_matching_survives_a_missing_name():
    assert not config.Config().media_ok("")


def test_the_guarantees_are_on_by_default():
    """Turning either off defeats the design; they exist for tests."""
    cfg = config.Config()
    assert cfg.require_plan is True
    assert cfg.require_skill is True


def test_the_undo_allowlist_is_empty_by_default():
    """Empty means "refuse every delete that has no recorded layer" -- fail closed."""
    assert config.Config().undo_ok_layers == frozenset()


# ------------------------------------------------------------------ the fences
def test_the_layout_fence_skips_scratch_layouts():
    """This regex was duplicated verbatim in two source files; it is now in one place."""
    skip = config.Config().skip_layout
    for name in ("LIBRARY", "REVIEW", "DRAFTS", "Layout1", "Layout", "library-old"):
        assert skip.search(name), f"{name} should be skipped"
    for name in ("S3.1", "A4.1", "E1.1", "SD4.5"):
        assert not skip.search(name), f"{name} is a deliverable sheet"


def test_the_title_block_hint_matches_the_real_layer_names():
    hint = config.Config().tb_hint
    for name in ("Title Block", "TITLEBLOCK", "Sheet No", "sheet number", "Border"):
        assert hint.search(name), f"{name} should read as title block"
    for name in ("S-BEAM", "A-ANNO-NOTE", "D-DETAIL-LINE"):
        assert not hint.search(name)


def test_the_dbx_ladder_tries_newest_first():
    """62 source files hardcode AxDbDocument.25, so one AutoCAD upgrade breaks all of them."""
    versions = config.Config().dbx_versions
    assert versions[0] == "25"
    assert "" in versions, "a bare ProgID must be the last resort"


# ------------------------------------------------------------------ overriding
def test_a_toml_in_the_job_overrides_the_defaults(tmp_path):
    (tmp_path / "cadkit.toml").write_text(
        '[cadkit]\nsheet_w = 24.0\nsheet_h = 18.0\nctb = "monochrome.ctb"\n',
        encoding="utf-8")
    cfg = config.load(tmp_path, env={})
    assert (cfg.sheet_w, cfg.sheet_h) == (24.0, 18.0)
    assert cfg.ctb == "monochrome.ctb"
    assert cfg.plot_origin == (0.0, 0.0), "untouched keys keep their defaults"


def test_toml_can_override_the_fences(tmp_path):
    (tmp_path / "cadkit.toml").write_text(
        '[cadkit]\nskip_layout = "SCRATCH|WIP"\n', encoding="utf-8")
    cfg = config.load(tmp_path, env={})
    assert cfg.skip_layout.search("wip-2")
    assert not cfg.skip_layout.search("LIBRARY")


def test_toml_can_set_the_undo_allowlist(tmp_path):
    (tmp_path / "cadkit.toml").write_text(
        '[cadkit]\nundo_ok_layers = ["D-DETAIL-LINE", "A-ANNO-NOTE"]\n', encoding="utf-8")
    cfg = config.load(tmp_path, env={})
    assert cfg.undo_ok_layers == frozenset({"d-detail-line", "a-anno-note"})


def test_toml_can_set_a_point(tmp_path):
    (tmp_path / "cadkit.toml").write_text(
        "[cadkit]\nplot_origin = [0.5, -0.25]\n", encoding="utf-8")
    assert config.load(tmp_path, env={}).plot_origin == (0.5, -0.25)


def test_an_unknown_toml_key_is_ignored_not_fatal(tmp_path):
    """A job's config outliving a key rename must not stop the server starting."""
    (tmp_path / "cadkit.toml").write_text(
        '[cadkit]\nsheet_w = 30.0\nwhat_is_this = "?"\n', encoding="utf-8")
    assert config.load(tmp_path, env={}).sheet_w == 30.0


def test_no_toml_is_fine(tmp_path):
    assert config.load(tmp_path, env={}).sheet_w == 36.0


# ------------------------------------------------------------------ the environment
def test_the_environment_beats_the_toml(tmp_path):
    (tmp_path / "cadkit.toml").write_text(
        '[cadkit]\nmedia_hint = "ARCH"\n', encoding="utf-8")
    cfg = config.load(tmp_path, env={"MEDIA": "Letter"})
    assert cfg.media_hint == "Letter"


def test_the_legacy_env_names_still_work():
    """MEDIA, PLOT_OFFSET and PY_RASTER are the knobs the source scripts already use."""
    cfg = config.load(None, env={"MEDIA": "ANSI", "PLOT_OFFSET": "1,2",
                                 "PY_RASTER": r"C:\py.exe"})
    assert cfg.media_hint == "ANSI"
    assert cfg.plot_offset == "1,2"
    assert cfg.py_raster == r"C:\py.exe"


def test_a_boolean_env_var_is_coerced():
    assert config.load(None, env={"CADKIT_REQUIRE_PLAN": "false"}).require_plan is False
    assert config.load(None, env={"CADKIT_REQUIRE_PLAN": "yes"}).require_plan is True


def test_an_empty_env_var_does_not_override():
    assert config.load(None, env={"MEDIA": ""}).media_hint == "ARCH"


# ------------------------------------------------------------------ shape
def test_config_is_frozen():
    """One place, read-only: a tool that mutates config has smuggled in a convention."""
    import dataclasses

    cfg = config.Config()
    try:
        cfg.sheet_w = 1.0
    except dataclasses.FrozenInstanceError:
        return
    raise AssertionError("Config should be frozen")


def test_with_overrides_ignores_none():
    cfg = config.Config().with_overrides(sheet_w=None, ctb="x.ctb")
    assert cfg.sheet_w == 36.0 and cfg.ctb == "x.ctb"


def test_every_collection_default_is_immutable():
    """A frozen dataclass whose fields are lists or sets is only half frozen -- a caller
    could still mutate the shared default in place and change every other instance.

    (Compiled regexes are immutable too, and `re.compile` caches, so two Configs
    legitimately share one pattern object.)
    """
    cfg = config.Config()
    for name, value in vars(cfg).items():
        assert not isinstance(value, (list, dict, set)), \
            f"{name} is a mutable {type(value).__name__}"
    assert isinstance(cfg.skip_layout, re.Pattern)
    assert isinstance(cfg.tb_base, frozenset)
    assert isinstance(cfg.dbx_versions, tuple)
    assert isinstance(cfg.plot_origin, tuple)
