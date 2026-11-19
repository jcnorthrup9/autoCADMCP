"""The injected namespace. This test IS the specification for it.

The charter's central design call is that `cad_query`/`cad_plan`/`cad_modify` take code rather
than enum parameters, because the domain has unbounded operations and bounded guarantees. That
makes "what is in reach" the real interface, so it is pinned here rather than left to drift.
"""
from __future__ import annotations

import pytest

from cadkit.config import Config
from cadkit.results import Refused, Result
from cadmcp import sandbox
from tests import fakes


@pytest.fixture
def doc():
    return fakes.Document("C:/job/x.dwg", layouts=[fakes.Layout("S3.1")])


@pytest.fixture
def ns(doc):
    return sandbox.build(doc, Config())


# ------------------------------------------------------------------ the contract
def test_every_documented_name_is_actually_injected(ns):
    for group, names in sandbox.INJECTED.items():
        for name in names:
            assert name in ns, f"{name!r} is documented in INJECTED[{group!r}] but missing"


def test_ops_is_absent_from_a_query_namespace(ns):
    """A read-only tool has nothing to mutate through. This is the read/write split."""
    assert "ops" not in ns


def test_ops_appears_for_a_writer(doc):
    ns = sandbox.build(doc, Config(), recorder=object())
    assert "ops" in ns


def test_the_dangerous_builtins_are_absent(ns):
    """Not a security boundary -- code here is the model's own, in the user's own session.
    They are absent because a writer reaching for them has misunderstood the job."""
    for name in ("__import__", "open", "eval", "exec", "compile", "input", "globals",
                 "locals", "vars", "memoryview"):
        assert name not in ns["__builtins__"], f"{name} should not be in reach"


def test_the_useful_builtins_are_present(ns):
    for name in ("len", "sorted", "round", "min", "max", "abs", "enumerate", "zip",
                 "isinstance", "sum", "any", "all"):
        assert name in ns["__builtins__"]


def test_subprocess_and_os_are_not_reachable(ns):
    assert "os" not in ns and "subprocess" not in ns and "shutil" not in ns


def test_out_is_a_result(ns):
    assert isinstance(ns["out"], Result)


# ------------------------------------------------------------------ running
def test_a_snippet_can_add_rows(ns):
    out = sandbox.run("out.expect('beams')\nout.add('beams', handle='2C0B3')", ns)
    assert out.counts["beams"] == 1
    assert out.ok


def test_a_zero_on_an_expected_category_is_flagged(ns):
    """Invariant 6 reaching all the way out to the tool payload."""
    out = sandbox.run("out.expect('roof_lines')", ns)
    assert not out.ok
    assert "roof_lines" in out.flags[0]


def test_a_snippet_sees_the_document(ns):
    out = sandbox.run("out.add('doc', name=doc.FullName)", ns)
    assert out.rows[0]["name"] == "C:/job/x.dwg"


def test_a_snippet_can_use_the_stdlib(ns):
    out = sandbox.run("out.add('m', v=math.floor(2.7), j=json.dumps([1]))", ns)
    assert out.rows[0]["v"] == 2 and out.rows[0]["j"] == "[1]"


def test_a_snippet_can_use_the_com_helpers(ns):
    code = ("w = walk_block(layouts[0].Block)\n"
            "out.add('walk', total=w.total, skipped=w.skipped)")
    ns["layouts"] = [fakes.Layout("S3.1", [fakes.Entity(handle="A")])]
    out = sandbox.run(code, ns)
    assert out.rows[0]["total"] == 1


def test_a_syntax_error_is_a_refusal_with_a_line_number(ns):
    with pytest.raises(Refused) as ex:
        sandbox.run("out.add('a',", ns)
    assert "will not compile" in str(ex.value)


def test_a_runtime_error_propagates(ns):
    """Not swallowed: a tool that hides a snippet's exception is how a silent zero happens."""
    with pytest.raises(ZeroDivisionError):
        sandbox.run("1 / 0", ns)


def test_replacing_out_with_the_wrong_type_is_refused(ns):
    with pytest.raises(Refused) as ex:
        sandbox.run("out = []", ns)
    assert "out.expect" in str(ex.value), "the refusal must teach the right shape"


def test_assigning_a_fresh_result_is_allowed(ns):
    out = sandbox.run("out = Result()\nout.add('a', i=1)", ns)
    assert out.counts["a"] == 1


def test_importing_is_refused_by_the_absent_import_builtin(ns):
    with pytest.raises(ImportError):
        sandbox.run("import os", ns)


def test_a_snippet_cannot_reach_the_filesystem(ns):
    with pytest.raises(NameError):
        sandbox.run("open('x', 'w')", ns)


def test_the_label_appears_in_the_refusal(ns):
    with pytest.raises(Refused) as ex:
        sandbox.run("(", ns, label="<cad_plan>")
    assert "<cad_plan>" in str(ex.value)


def test_cfg_is_the_config(ns):
    out = sandbox.run("out.add('cfg', w=cfg.sheet_w)", ns)
    assert out.rows[0]["w"] == 36.0
