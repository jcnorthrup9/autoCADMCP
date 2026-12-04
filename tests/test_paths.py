"""Invariant 7: one derived path root, never a literal -- and never from `__file__`."""
from __future__ import annotations

import ast
import os
import pathlib

import pytest

from cadkit import paths

CADKIT_DIR = pathlib.Path(paths.__file__).parent


def test_explicit_job_wins(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    p = paths.Paths(job=tmp_path, env={paths.JOB_ENV: str(other)})
    assert p.job == os.path.normpath(str(tmp_path))


def test_env_job_used_when_no_argument(tmp_path):
    p = paths.Paths(env={paths.JOB_ENV: str(tmp_path)})
    assert p.job == os.path.normpath(str(tmp_path))


def test_toml_discovered_upward(tmp_path):
    (tmp_path / "cadkit.toml").write_text("[cadkit]\n", encoding="utf-8")
    deep = tmp_path / "_claude" / "scripts"
    deep.mkdir(parents=True)
    assert paths.find_job(deep) == os.path.normpath(str(tmp_path))


def test_refuses_rather_than_guessing(tmp_path):
    """The whole point. No root means no answer, not a plausible wrong one."""
    with pytest.raises(paths.PathError) as ex:
        paths.resolve_job(env={}, start=tmp_path)
    assert "REFUSED" in str(ex.value)


def test_refuses_a_nonexistent_root(tmp_path):
    with pytest.raises(paths.PathError):
        paths.resolve_job(tmp_path / "nope", env={})


def test_scratch_is_not_the_package_directory(tmp_path):
    """In the job folder SCRATCH == the scripts folder, so ~1,900 generated files live
    among 469 sources. An installed package must never do that."""
    p = paths.Paths(job=tmp_path, env={})
    assert not p.scratch.startswith(str(CADKIT_DIR))
    assert p.inside_job(p.scratch)


def test_sidecars_are_in_the_job_not_scratch(tmp_path):
    """The user's §8.3 call: sidecars are the defensible record, so they live in the job's
    git, not in a scratch folder that gets swept."""
    p = paths.Paths(job=tmp_path, env={})
    assert p.inside_job(p.sidecars)
    assert "scratch" not in p.sidecars.replace(os.sep, "/").lower()
    assert "_claude" in p.sidecars


def test_ensure_creates_all_three(tmp_path):
    p = paths.Paths(job=tmp_path, env={}).ensure()
    for d in (p.scratch, p.plans, p.sidecars):
        assert os.path.isdir(d)


def test_inside_job_rejects_a_sibling_prefix(tmp_path):
    """`startswith` without a separator would call `/job-backup` part of `/job`."""
    job = tmp_path / "job"
    job.mkdir()
    (tmp_path / "job-backup").mkdir()
    p = paths.Paths(job=job, env={})
    assert p.inside_job(job / "2047" / "a.dwg")
    assert not p.inside_job(tmp_path / "job-backup" / "a.dwg")


def test_same_file_matches_case_insensitively(tmp_path):
    f = tmp_path / "A.dwg"
    f.write_text("x", encoding="utf-8")
    assert paths.same_file(str(f).upper(), str(f).lower())


def test_same_file_sees_through_a_link_when_the_os_can(tmp_path):
    """The junction scar: a `D:\\OneDrive\\...` literal and the live `C:\\...` path are the
    same file but never the same string. Where both exist, samefile must say so."""
    real = tmp_path / "real"
    real.mkdir()
    (real / "a.dwg").write_text("x", encoding="utf-8")
    link = tmp_path / "link"
    try:
        os.symlink(real, link, target_is_directory=True)
    except (OSError, NotImplementedError, AttributeError):
        pytest.skip("no privilege to create a directory link here")
    assert paths.same_file(real / "a.dwg", link / "a.dwg")


def test_no_module_in_cadkit_derives_a_root_from_dunder_file():
    """Invariant 7 as a test, not a comment.

    `e11lib` does `SCRATCH = dirname(abspath(__file__))` and `JOB = dirname(dirname(SCRATCH))`,
    which is correct only because the scripts folder sits two levels inside the job. In an
    installed package the same code resolves to site-packages. So: no `__file__` anywhere in
    `cadkit` may be fed to `dirname`.
    """
    offenders = []
    for py in CADKIT_DIR.rglob("*.py"):
        tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
            if name not in ("dirname", "abspath", "realpath"):
                continue
            for sub in ast.walk(node):
                if isinstance(sub, ast.Name) and sub.id == "__file__":
                    offenders.append(f"{py.name}:{node.lineno}")
    assert not offenders, (
        "these feed __file__ to a path builder, which is invariant 7's bug: "
        + ", ".join(offenders))


def test_state_moves_sidecars_plans_and_scratch_together(tmp_path):
    """A job whose owner forbids writes at its root (Awad: 'only inside JohnExport')."""
    p = paths.Paths(job=tmp_path, env={paths.STATE_ENV: "JohnExport/_claude"})
    root = os.path.join(str(tmp_path), "JohnExport", "_claude")
    for d in (p.sidecars, p.plans, p.scratch):
        assert d.startswith(root), d
    assert not os.path.exists(os.path.join(str(tmp_path), "_claude"))


def test_state_outside_the_job_is_refused(tmp_path):
    job = tmp_path / "job"
    job.mkdir()
    with pytest.raises(paths.PathError, match="inside the job"):
        paths.Paths(job=job, state=tmp_path / "elsewhere", env={})


def test_scratch_still_overrides_state(tmp_path):
    p = paths.Paths(job=tmp_path, env={paths.STATE_ENV: "X/_claude",
                                       paths.SCRATCH_ENV: str(tmp_path / "S")})
    assert p.scratch == str(tmp_path / "S")
    assert p.sidecars.startswith(str(tmp_path / "X"))
