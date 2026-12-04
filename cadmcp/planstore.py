"""Plans, and the five gates between a plan and a write. MCP_DESIGN invariant 2.

**No write without a dry run.** `cad_plan` runs the writer with nothing connected and records
what it *would* do; `cad_modify` only accepts a plan it can hash-match. The charter's evidence
for this is concrete: a callout placement dropped from 18 targets to 12 *because* the dry run
surfaced the failures first.

The hash match is five separate checks, each with its own refusal, because they fail for
different reasons and a caller needs to know which:

1. the plan exists and has not expired
2. `plan_hash` is the one we issued
3. the code is byte-identical to what was planned
4. the drawing's `mtime_ns` has not changed since
5. **a fresh dry run now produces the same `ops_digest`**

Gate 5 is the one that matters and the only one that cannot be forged by a caller replaying
its own arguments. A drawing can change without its mtime moving -- an unsaved COM edit does
exactly that, and PLAYBOOK 42 is about precisely this gap between the session and the file. So
the plan is re-derived against the live drawing at modify time and compared. If anything moved
under the model between planning and writing, the write fails closed.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any

from cadkit.log import get_logger
from cadkit.results import Refused
from cadkit.sidecar import canonical, ops_digest, sha256, utc_now

log = get_logger(__name__)

SCHEMA = "cadkit.plan/1"


def plan_hash(code: str, dwg: str, mtime_ns: int | None, digest: str) -> str:
    """What `plan_id` is derived from. Order-stable and explicit."""
    return "sha256:" + sha256(canonical({
        "code_sha256": sha256(code),
        "dwg": os.path.normcase(os.path.abspath(dwg)),
        "mtime_ns": mtime_ns,
        "ops_digest": digest,
    }))


def match(record: dict, fresh_ops: list) -> None:
    """Gate 5: the ops re-derived now are the ops that were planned."""
    fresh = ops_digest(fresh_ops)
    if fresh != record["ops_digest"]:
        raise Refused(
            f"the drawing changed under plan {record['plan_id']}: re-running the dry run now "
            f"proposes different work ({len(fresh_ops)} op(s), digest {fresh[:19]}... "
            f"vs {record['ops_digest'][:19]}...). This is the gate that catches an "
            "unsaved COM edit, which moves nothing an mtime would show. Re-plan.",
            plan_id=record["plan_id"], planned=record["ops_digest"], fresh=fresh)


class PlanStore:
    """Plans on disk, under the job folder.

    Not in scratch: a refused or abandoned plan is also evidence of what was considered, and
    the user's §8.3 call was that this record is defensible rather than disposable. They do
    expire for *claiming* -- an hour-old dry run is not a description of the drawing any more.
    """

    def __init__(self, directory: str, ttl: float = 900.0):
        self.dir = directory
        self.ttl = ttl
        os.makedirs(self.dir, exist_ok=True)

    def _path(self, plan_id: str) -> str:
        if not plan_id or not all(c.isalnum() or c in "-_" for c in plan_id):
            raise Refused(f"not a plan id: {plan_id!r}")
        return os.path.join(self.dir, f"{plan_id}.json")

    # -- writing --------------------------------------------------------------
    def save(self, code: str, dwg: str, ops: list, intent: str = "",
             skill_sha: str | None = None, ttl: float | None = None,
             extra: dict | None = None) -> dict:
        """Record a dry run. `extra` is stored beside it -- the headless backend keeps its
        `backend` and `workspace` there -- and is not part of the hash."""
        digest = ops_digest(ops)
        st = os.stat(dwg) if os.path.exists(dwg) else None
        mtime = st.st_mtime_ns if st else None
        h = plan_hash(code, dwg, mtime, digest)
        plan_id = h.split(":", 1)[1][:16]
        ttl = self.ttl if ttl is None else ttl
        record = {
            "schema": SCHEMA,
            "plan_id": plan_id,
            "plan_hash": h,
            "created_utc": utc_now(),
            "created_mono": time.time(),
            "ttl_s": ttl,
            "intent": intent,
            "code": code,
            "code_sha256": sha256(code),
            "target": {"dwg": os.path.abspath(dwg), "mtime_ns": mtime,
                       "size": st.st_size if st else None},
            "ops_digest": digest,
            "ops": ops,
            "skill_sha256": skill_sha,
            "claimed_by": None,
        }
        for k, v in (extra or {}).items():
            record.setdefault(k, v)
        with open(self._path(plan_id), "w", encoding="utf-8") as fh:
            json.dump(record, fh, indent=1, default=str)
        log.info("plan %s: %d op(s) proposed on %s", plan_id, len(ops),
                 os.path.basename(dwg))
        return record

    def load(self, plan_id: str) -> dict:
        path = self._path(plan_id)
        if not os.path.exists(path):
            raise Refused(
                f"no plan {plan_id!r}. Run cad_plan first -- a write without a dry run is "
                "refused by design.", plan_id=plan_id)
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)

    def mark_claimed(self, plan_id: str, op_id: str) -> None:
        record = self.load(plan_id)
        record["claimed_by"] = op_id
        with open(self._path(plan_id), "w", encoding="utf-8") as fh:
            json.dump(record, fh, indent=1, default=str)

    # -- the five gates -------------------------------------------------------
    def claim(self, plan_id: str, code: str, dwg: str, fresh_ops: list | None,
              given_hash: str | None = None, allow_reclaim: bool = False) -> dict:
        """Validate a plan against the live drawing, or refuse with the reason.

        `fresh_ops=None` runs gates 1-4 only, and the caller owes gate 5 through `match`. The
        headless backend needs that split: its only way to re-derive the ops is to run the
        writer, and that run is the write -- so it checks gates 1-4, applies to the scratch
        copy, and matches the digest of what actually happened, restoring the copy on a
        mismatch. Gate 5 is deferred, never skipped.
        """
        record = self.load(plan_id)

        # 1. expiry
        age = time.time() - float(record.get("created_mono") or 0)
        ttl = float(record.get("ttl_s") or self.ttl)
        if age > ttl:
            raise Refused(
                f"plan {plan_id} expired {age - ttl:.0f}s ago (ttl {ttl:.0f}s). Re-run "
                "cad_plan: a stale dry run is not a description of the drawing.",
                plan_id=plan_id)

        if record.get("claimed_by") and not allow_reclaim:
            raise Refused(
                f"plan {plan_id} was already applied as {record['claimed_by']}. Re-plan "
                "rather than replaying a write.", plan_id=plan_id)

        # 2. the hash we issued
        if given_hash and given_hash != record["plan_hash"]:
            raise Refused(
                f"plan_hash mismatch for {plan_id}: you passed {given_hash!r}, the stored "
                f"plan is {record['plan_hash']!r}", plan_id=plan_id)

        # 3. the same code
        if sha256(code) != record["code_sha256"]:
            raise Refused(
                f"the code differs from what was planned for {plan_id}. cad_modify runs the "
                "code that was dry-run, not an edited version of it.", plan_id=plan_id)

        # 4. the same file
        target = record["target"]
        if os.path.normcase(os.path.abspath(dwg)) != os.path.normcase(target["dwg"]):
            raise Refused(
                f"plan {plan_id} was made for {target['dwg']}, not {dwg}", plan_id=plan_id)
        now_mtime = os.stat(dwg).st_mtime_ns if os.path.exists(dwg) else None
        if target.get("mtime_ns") != now_mtime:
            raise Refused(
                f"{os.path.basename(dwg)} has been written since plan {plan_id} was made "
                f"(mtime {target.get('mtime_ns')} -> {now_mtime}). Re-plan.",
                plan_id=plan_id)

        # 5. the drawing has not moved under us
        if fresh_ops is not None:
            match(record, fresh_ops)
        return record

    # -- housekeeping ---------------------------------------------------------
    def gc(self, older_than: float = 86400.0) -> int:
        """Sweep plans older than a day. Returns how many went."""
        gone = 0
        cutoff = time.time() - older_than
        for name in os.listdir(self.dir):
            if not name.endswith(".json"):
                continue
            path = os.path.join(self.dir, name)
            try:
                if os.path.getmtime(path) < cutoff:
                    os.remove(path)
                    gone += 1
            except OSError:  # pragma: no cover
                continue
        return gone
