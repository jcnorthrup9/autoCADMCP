"""Serving the playbook. MCP_DESIGN §5: the highest-value tool here, and not a CAD feature.

The playbook is ~50 sections of knowledge that is **not derivable from the API**: that a
dimension's bounding box spans its extension lines, so dimensions have to be measured by their
text box; that a beam tag's bbox is its leader and is 110 inches wide; that a table bbox wider
than the sum of its columns means breaking is on; that on one plan a bearing wall sits exactly
15 inches inside the roof edge. A model without that will confidently produce plausible, wrong
drawings -- and drawings get stamped and built.

So this is modelled on pyrevit's `get_skill("revit-scripting")`, which is a *required* step
rather than a nicety.

## The trap this tool can walk into

The corpus is ~1,060 lines, call it 20k tokens. A mandatory first call that serves all of it
spends exactly the budget it exists to protect. So:

* the default response is the **index** plus the universal core -- titles, scopes and section
  numbers, about a page;
* bodies come by section number or slug;
* `full=True` is refused unless the caller insists, and says why.

## Universal vs job-specific

Both get served; the difference is labelling. A section like "count ink, never bounding boxes"
transfers to any drawing. A section like "the wall is a fixed offset inside the roof edge" is
true of one plan, and a model applying it elsewhere would be inventing. Since the job-specific
sections are precisely the ones that are not derivable, hiding them would be worse than
labelling them -- so they are tagged `job` and served with that word attached.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any

from cadkit.log import get_logger
from cadkit.results import Refused

log = get_logger(__name__)

#: `## 12. Title` and `## 4b. Title` both occur, so the number is not always an integer.
HEADING = re.compile(r"^##\s+(?P<num>\d+[a-z]?)\.\s+(?P<title>.+?)\s*$", re.M)

#: The core skill, always served on the first call. Universal rules only.
CORE_NAME = "autocad-scripting"

#: Sections whose every number is this-plan-specific, verified against the headings and
#: bodies. They are served, and labelled.
JOB_SECTIONS = {"7", "21", "25", "26", "27", "29", "31", "45"}

#: Sections that are about the source job's own script folder, not about drawings.
SKIP_SECTIONS = {"9", "46"}


def slugify(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")
    return "-".join(s.split("-")[:6])


class Playbook:
    """A parsed corpus, served by section."""

    def __init__(self, text: str, source: str = ""):
        self.source = source
        self.text = text
        self.sections: dict = {}
        self.order: list = []
        self._parse()

    def _parse(self) -> None:
        matches = list(HEADING.finditer(self.text))
        if not matches:
            raise Refused(f"no `## N. Title` sections found in {self.source or 'the corpus'}")
        for i, m in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(self.text)
            num = m.group("num")
            title = m.group("title")
            body = self.text[m.start():end].rstrip()
            if num in SKIP_SECTIONS:
                continue
            entry = {
                "id": num,
                "slug": slugify(title),
                "title": title,
                "scope": "job" if num in JOB_SECTIONS else "universal",
                "chars": len(body),
                "markdown": body,
            }
            self.sections[num] = entry
            self.sections[entry["slug"]] = entry
            self.order.append(num)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def index(self, scope: str = "all") -> list:
        return [
            {k: v for k, v in self.sections[n].items() if k != "markdown"}
            for n in self.order
            if scope == "all" or self.sections[n]["scope"] == scope
        ]

    def get(self, keys: list) -> list:
        out: list = []
        missing: list = []
        for key in keys:
            entry = self.sections.get(str(key).strip())
            if entry is None:
                missing.append(key)
            elif entry not in out:
                out.append(entry)
        if missing:
            raise Refused(
                f"no such section(s): {missing}. Known ids are {self.order}; slugs are in "
                "the index.")
        return out

    def search(self, topic: str, limit: int = 6) -> list:
        """Rank sections by how well their title and body match `topic`."""
        words = [w for w in re.split(r"\W+", topic.casefold()) if len(w) > 2]
        if not words:
            return []
        scored: list = []
        for n in self.order:
            e = self.sections[n]
            title = e["title"].casefold()
            body = e["markdown"].casefold()
            score = sum(6 * title.count(w) + body.count(w) for w in words)
            if score:
                scored.append((score, n))
        scored.sort(key=lambda t: (-t[0], t[1]))
        return [self.sections[n] for _, n in scored[:limit]]

    def total_chars(self) -> int:
        return sum(self.sections[n]["chars"] for n in self.order)


# ------------------------------------------------------------------ loading
def find_corpus(skills_dir: str, job: str | None = None) -> str:
    """The playbook file: the repo's copy first, then the job's, so a job can override.

    The user's call was that the corpus **moves into this repo** -- it is the product, and it
    should outlive any one job. A job-local `_claude/PLAYBOOK.md` is still honoured if the
    repo has no copy, which is what keeps an un-migrated job working.
    """
    candidates = [os.path.join(skills_dir, "playbook.md")]
    if job:
        candidates.append(os.path.join(job, "_claude", "PLAYBOOK.md"))
    for c in candidates:
        if os.path.exists(c):
            return c
    raise Refused(
        "no playbook found. Looked in: " + ", ".join(candidates) +
        ". cad_get_skill is the highest-value tool here; without a corpus the server is "
        "just a worse pywin32.")


def load(skills_dir: str, job: str | None = None) -> Playbook:
    path = find_corpus(skills_dir, job)
    with open(path, "r", encoding="utf-8") as fh:
        return Playbook(fh.read(), source=path)


def write_index(book: Playbook, skills_dir: str) -> str:
    """Freeze the index to disk, so slugs are stable and diffable."""
    os.makedirs(skills_dir, exist_ok=True)
    path = os.path.join(skills_dir, "index.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"source": os.path.basename(book.source), "sha256": book.sha256,
                   "sections": book.index()}, fh, indent=1)
    return path


# ------------------------------------------------------------------ the gate
class SkillGate:
    """Has the caller read the skill? Writers refuse until it has.

    Deliberately per-process rather than clever: the server is one stdio session per
    conversation, so "this session has read it" is the right granularity, and the sha256 of
    what was read goes into every sidecar -- so the record says which guidance the writer had.
    """

    def __init__(self, required: bool = True):
        self.required = required
        self.fetched: dict = {}

    def mark(self, name: str, sha: str) -> None:
        self.fetched[name] = sha

    @property
    def sha(self) -> str | None:
        return self.fetched.get(CORE_NAME)

    def require(self, tool: str) -> None:
        if not self.required or CORE_NAME in self.fetched:
            return
        raise Refused(
            f"{tool} refuses until cad_get_skill('{CORE_NAME}') has been called this "
            "session. The playbook holds measurements that are not derivable from the API, "
            "and a writer without them produces plausible, wrong drawings -- which then get "
            "stamped and built.")
