# Simplicity pass (branch `claude/nice-sagan-aqw29m`)

Goal: cut branches and lines by 2-4x. **Result: well short of 2x.** Code LOC fell 1.4% (Python: 2.3%), decision
points fell 2.3% (Python: 5%). This repo is a thin FastAPI and browser layer over five external systems (SyberRuntime,
Barn, Bough, OSAHR, Relay). Almost every remaining route is called by the frontend or a guided scenario, and the
frontend is the product. Only code that nothing called was cut.

## Before / after

Counted with `git ls-files '*.py' '*.js' '*.mjs' | xargs cat | wc -l` and `lizard` on the same files (decision
points = sum of CCN minus function count). `systems/` is cloned, not vendored, and is not counted.

| | Before | After |
|---|---|---|
| Code LOC, all / Python | 8341 / 5195 | 8221 / 5075 |
| Files | 18 | 18 |
| Decision points, all / Python | 937 / 439 | 915 / 417 |
| Functions over CC 10 | 17 | 17 |

## Abstractions questioned

- Five HTTP routes nothing called (no frontend, scenario, README or test caller): **deleted**. `POST /api/barn/assign`, `POST /api/barn/retire`, `POST /api/bough/path`, `POST /api/osahr6g/run-to`, `GET /api/solutions/templates/{id}` (the template list route still returns every template).
- Adapter methods only those routes used: **deleted**. `BarnAdapter.assign_work`, `retire_agent`; `BoughAdapter.path_probability`, `last_automaton`, `_last_key`; `Osahr6GAdapter.run_to` (`stream_to` does the same job and is what the UI uses).
- `runtime_evidence` if-chain over 7 kinds: **replaced** by one table. Unknown kinds still return 404.
- `bough_adapter._build` if-chain over 6 families: **replaced** by the `_FAMILIES` table. Unknown families still raise `KeyError`.
- Adapter layer (one class per system), `contract.py` (`Recorder`, `EventSink`, provenance): **kept**. They are the one place each upstream system is called, and every event in the stream goes through `Recorder`.
- `scenarios.py` step tables, `solution_builder.py`: **kept**. They are data the UI walks through, and `solution_builder` has the only unit tests.
- Frontend (`instruments.js`, 1973 lines): **kept**. It is the product. No dead exports were found; a typed pass is the next step (below).
- `GET /api/barn/metrics` and `POST /api/runtime/reset` had no frontend caller: **deleted in round 2** (owner approved).

## Complexity report (lizard CCN)

| Function | Before | After |
|---|---|---|
| `main.runtime_evidence` | 8 | 2 |
| `bough_adapter._build` | 7 | 2 |

## Lint and types

- `pyproject.toml` (tool config only; the platform runs from source): ruff with `C901` (max 8), `PLR0911/0912/0913/0915/1702` (returns 4, branches 8, args 4, statements 30, nesting 3), `ANN`, `SIM`, `RET`, `PIE`, `UP`, `B`, `F`, `E`, `I`. mypy `--strict` on `platform/backend` and `run.py`.
- Ratchets: ruff `per-file-ignores` (9 files) and a mypy override list (`main`, `scenarios`, `test_solution_builder`, `relay_adapter`, `bridge_barn_bough`). Fix a file, then delete its entry. Never add one. `contract`, `solution_builder`, `run.py` and four adapters now pass `--strict`.
- `jsconfig.json`: strict TypeScript checking of the frontend and Relay sidecar, opt-in per file with `// @ts-check`. Turning `checkJs` on today reports 305 errors, so no file opts in yet.
- The repo had no CI. `.github/workflows/lint.yml` runs `ruff check . && mypy`, `tsc -p jsconfig.json` and the `solution_builder` unit tests. None of these need the source systems.
- The cyclomatic-complexity skill is vendored at `.claude/skills/cyclomatic-complexity/`.

## Verified

- Golden run: a FastAPI `TestClient` run of every read route, every guided scenario end to end, solutions, runtime evidence, Bough, OSAHR, OSAHR 6G, Barn, the Barn-Bough bridge and the frontend files, on `origin/main` and on this branch, against the same `systems/` checkout. The output is identical after masking random ids and digests (41 sections).
- `python -m unittest test_solution_builder`: 4 tests pass, before and after, with and without the systems installed.
- `node --check` on every JS file; `ruff check .`, `mypy`, `tsc -p jsconfig.json`: clean.
- Not verified: Relay routes against a live sidecar (needs Node 24; this machine has 22, so they return the "unavailable" response on both sides), and live Gemini inference (needs `GOOGLE_API_KEY`).

## Remaining work

- Hotspots: `instruments.js` (1973 lines, the largest file), `scenarios.py` step functions, `run.py main` (C901), `contract.Recorder` (`PLR0911/0912`), `solution_builder.validate_solution`.
- JS ratchet: add `// @ts-check` to one frontend file at a time and fix its errors (305 in total).
- mypy ratchet: `main.py` (89 errors) and `scenarios.py` (37) are mostly missing parameter types on FastAPI `body: dict` arguments.

## Round 2 (2026-12-07, owner approved "Everything listed")

| | Round 2 start | Round 2 end | vs. original |
|---|---|---|---|
| Code LOC, all / Python | 8221 / 5075 | 8203 / 5057 | 8341 -> 8203 (1.02x) |
| Decision points, all | 915 | 915 | 937 -> 915 |

Still far short of 2x: everything left is called by the frontend or a guided scenario.

- **Deleted `GET /api/barn/metrics`** (the route only; `BarnAdapter.metrics()` stays because `/api/barn/advice` and
  `/api/barn/specialist` feed it to the Barn-Bough bridge). `docs/FIDELITY.md` now says run metrics feed the advice
  and have no panel of their own.
- **Deleted `POST /api/runtime/reset`** and `SyberRuntimeAdapter.reset()`, its only caller; `docs/ADAPTERS.md` updated.
- Removed URLs: `GET /api/barn/metrics` and `POST /api/runtime/reset` now return 404 (API routes; no page to redirect to).
  Nothing in the frontend, scenarios, README or other SyberLabs clones called them.
- Sweep: every adapter, contract, scenario and solution-builder function still has a caller; stopped there.
- Verified: `ruff check . && mypy` clean, `tsc -p jsconfig.json` clean, `python -m unittest test_solution_builder` 4 passed.
  A `TestClient` smoke (11 GET routes, Barn run + advice, runtime thread, all six scenarios at `pace=fast`) against
  the `systems/` checkout gives identical results before and after except the two removed routes (200 -> 404).
  The two Relay scenarios abort on both sides (no Node 24 here).
