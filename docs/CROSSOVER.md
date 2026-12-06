# cadmcp and Corvid: what each can learn from the other

Written 2026-12-05. **This is the one copy.** Both projects' handoffs point here; don't copy it into
either (playbook §37: two copies drift).

- **cadmcp** (`D:\20_Experiments\autoCADMCP`): an MCP server that edits AutoCAD DWGs safely.
- **Corvid** (`D:\10_Projects\Corvid`): John's AI chat panel for Rhino 8 + Grasshopper.

John's framing: **don't conflate what the two do.** They should learn from each other and might
later be bridged into one workflow. Each stays its own project, worked on in its own sessions.

## How to work on this (decided 2026-12-05)
- **One project per session**, started in that project's folder. Don't use subagents or chats
  that talk to each other: each repo has its own HANDOFF, memory, tests and tools, and a session
  in the wrong folder doesn't load them.
- This file is the bridge. Finish an item, then mark it here and in the project's own tracker.

## cadmcp → Corvid
| # | Idea | Corvid today | Status |
|---|---|---|---|
| C1 | **Before/after overlay for drawings.** Port `cadkit/compare.py` (rasterize two PDFs/PNGs, red removed / blue added, numbered regions, HTML viewer). `drawings_smoke.py` would then check the output against a baseline, not just that it ran. | smoke checks counts and fills | Open |
| C2 | **Apply only what was previewed.** cadmcp's plan returns a digest; modify refuses if the live result differs. Corvid could hash the proposed GH graph or Rhino change and refuse a stale apply. | TurnLedger + Reject (undo after the fact) | Open |
| C3 | **"Found nothing" is a flag, not a quiet empty list** (`out.expect`, ZERO flags). This applies to Corvid's tools that search or select. | silent empties | Open |
| C4 | **A playbook served by section, with a gate.** Corvid's lessons (units, WebView re-parenting, blocks in Make2D) as numbered sections the agent must read before writing. | prompt text | Open |

## Corvid → cadmcp
| # | Idea | cadmcp today | Status |
|---|---|---|---|
| A1 | **Task benchmark.** Corvid's `bench/BENCHMARK.md` and `tools/bench.py` score fixed prompts from CLI logs. cadmcp's version: 5-8 real PJC revision tasks with pass/fail checks. This is also the "proven not buggy" evidence before sharing. | unit tests only | Open |
| A2 | **Zero-cost smoke over RPC**, with no Claude usage (`mcp_smoke.py`, `corvid_rpc.py`). cadmcp has `tests/stdio.Server`; make it a one-command smoke of a real job. | stdio harness exists | Open |
| A3 | **Ask before assuming units** (Corvid's `doc_units` rule). In cadmcp this becomes the PJC check for text height at the viewport scale. | planned (PJC standards) | Open |

## Bridge (later; only once both are solid)
Rhino model → Corvid `make_drawings` (plans and sections) → DWG sheets → cadmcp `cad_check` against
PJC standards → revision clouds and deltas. Corvid's parked "BIM-lite" idea (materials from layers)
is the data that would ride along.

## BHoM (to explore, not to build on yet)
BHoM (Buildings and Habitats object Model) is Buro Happold's open-source (LGPL) AEC toolkit. It has
three parts:
- a shared C# **object model**: `Bar`, `Panel`, `Room`, `Wall`, …;
- **adapters** that push and pull that model to and from other programs (Revit, Robot, ETABS, Excel,
  and others);
- **UIs** in Grasshopper, Excel and Dynamo.

It sits closest to Corvid's BIM-lite idea: a ready-made schema for "what is this element", instead
of inventing one. Next steps, in order:
1. A read-only exploration session: install the BHoM Grasshopper UI and read the object model.
2. Check which adapters are maintained, and whether any touch DWG or AutoCAD. Don't assume.
3. Decide whether Corvid adopts its schema.
4. If something is missing that we would build anyway, propose it on their forum or GitHub as a
   small contribution. That's how to meet the people behind it.
