# Using OpenSpec on SPL.py — Get Started

OpenSpec (v2.3.0, already initialized in this repo) is a lightweight, spec-driven workflow: you agree on **what** should change in markdown *before* code is written, then keep that record afterwards.

## 1. The mental model

```
 openspec/
   specs/        <- source of truth: what the system DOES today (one folder per capability)
   changes/      <- proposed work in flight (one folder per change)
     <name>/
       proposal.md   why + what + scope
       design.md     how (decisions, trade-offs)
       specs/        DELTAS: ADDED / MODIFIED / REMOVED requirements
       tasks.md      checklist to implement
   changes/archive/  <- finished changes (your change log)

 propose -> (review) -> apply -> archive
                                   |
                       deltas merge into specs/
```

Two ideas matter most:
- **Specs describe current behavior**, written as requirements with scenarios (`WHEN ... THEN ...`).
- **Changes describe differences.** On archive, their deltas are folded into the specs, so specs stay current.

Status: one change is done and archived (`spl-py__fix-failing-tests`, 2026-12-07), which created the first spec, `test-suite`. Everything else is still unspecified, so most of the `spl-py/` specs in the store are still to be backfilled.

> **Where it lives (since 2026-12-12):** this repo no longer holds specs or changes. They live in the shared store
> `~/openspec/graph-store` (git repo `digital-duck/graph-store`), and `openspec/config.yaml` here is just the pointer
> (`store: graph-store`). Names carry a repo token, `spl-py`: changes are `spl-py__<kebab-change>` (archived:
> `<date>-spl-py__<change>`) and capabilities are `spl-py/<capability>`, for example `spl-py/rag-stores`. Commit the store and
> this repo separately: store first, then the code. The `graph-store` skill has the full rules.

## 2. Day-to-day commands

In Claude Code, the workflows are slash commands / skills:

| You want to... | Use |
|---|---|
| Think something through, no files written | `/openspec-explore` |
| Create a change with proposal, design, specs, tasks in one go | `/openspec-propose <what you want>` |
| Revise a change's plan | `openspec-update-change` |
| Implement the tasks | `/openspec-apply-change` |
| Merge deltas into main specs without archiving | `openspec-sync-specs` |
| Finish and archive | `/openspec-archive-change` |

The CLI is useful for inspection (run from the repo root):

```bash
openspec list                    # active changes
openspec list --specs            # capabilities with specs
openspec show <id> --type spec   # read one spec
openspec status --change <name>  # artifact progress for a change
openspec validate <name>         # check format before archiving
```

SPL.py note: activate the environment first (`conda activate spl123`) before running `pytest` or `spl3`, as in CLAUDE.md.

## 3. Configuration

`openspec/config.yaml` here only points at the store (`store: graph-store`, `schema: spec-driven`). The store's own
`config.yaml` applies to **every** repo in it, so do not put SPL-specific rules there. SPL-specific constraints belong in
this repo's `CLAUDE.md`, which already covers the layering (`spl/` vs `spl3/`), `dd-llm` for providers, the `echo` adapter in
tests, and `conda activate spl123`. Add to it when a change needs a standing rule, for example:

- If a CLI command changes, update `spl3/_skill/SKILL.md` and `docs/GUIDE/USER-GUIDE.md`.
- Tasks that change behavior name the test file that covers them.
- New language features graduate with a test and a cookbook recipe.

## 4. Seeding specs for an existing codebase

Because the code predates OpenSpec, specs start empty. Do not try to document everything. Backfill by capability, **and only when you are about to touch it**, plus a few high-value ones up front. Suggested first capabilities (names are suggestions):

| Capability folder | What it pins down |
|---|---|
| `language-core` | statement semantics: SELECT/GENERATE, variables, control flow, retries |
| `exception-handling` | `EXCEPTION WHEN`, COMMIT status to exception mapping (`spl3/status.py`) |
| `workflow-composition` | IMPORT, workflow CALL, CALL PARALLEL, registry |
| `adapters` | adapter naming, `--llm ADAPTER:MODEL` precedence, mandatory baseline adapters |
| `kernel-verification` | SOLVE/ASSERT, kernel lifecycle, Lean/Sage behavior when absent |
| `converters` | spl2graph / graph2spl round-trip guarantees |
| `cli` | command surface and exit codes (`spl3 help`) |

Efficient way to do it: run `/openspec-explore` on one capability, have Claude read the code and tests, and draft requirements with scenarios; you correct what is wrong. Because it is describing *existing* behavior, the tests should already agree. Where they do not, that is a bug to record, not a requirement.

## 5. Your first three changes (recommended order)

These come straight from `Findings.md` and are small enough to learn the loop on.

1. ~~**`spl-py__fix-failing-tests`**~~ — **DONE (archived 2026-12-07).** `main` is green (996 passed, 0 failed, 11 skipped) and the `test-suite` spec exists. Triage overturned two of the original hypotheses, so expect the plan to change once you read the code. See `~/openspec/graph-store/~/openspec/graph-store/openspec/changes/archive/2026-12-07-spl-py__fix-failing-tests/`.
2. **`add-ci`** — pytest on push/PR, plus `ruff`. Tiny spec (`development-workflow`), mostly tasks.
3. **`spl-py__fix-rag-store-locations`** — put both RAG stores under `~/.spl`, repair `splc --rag` (silently broken today), remove the dead `SPL20` fall-through, fix `spl3.__version__`, and add the first tests for the RAG / text-to-recipe path. Real design decisions, so `design.md` earns its keep. (Originally planned as `remove-sibling-path-coupling`; exploring it showed the real problem is the RAG stores.)

Then the big one, `spl-py__split-spl3-cli`, once `language-core` and `cli` specs exist to guard behavior.

## 6. Worked example (what to type)

This is the loop that was used for `spl-py__fix-failing-tests` (now archived):

```
/openspec-propose fix the 17 failing tests on main: skip env-dependent Lean/Mathlib tests when unavailable, and update tests pinned to old answer_on_demand.spl text
```
Review the generated `proposal.md`, `design.md`, `specs/`, and `tasks.md` under `~/openspec/graph-store/openspec/changes/spl-py__fix-failing-tests/` (now archived). Edit freely. Then:

```
/openspec-apply-change spl-py__fix-failing-tests
pytest                                   # confirm green
/openspec-archive-change spl-py__fix-failing-tests
```
Commit the code *and* the `openspec/` changes together, with a message that says what changed (not `refine`).

## 7. Working agreements that fit this repo

- **One change per concern.** `spl/` vs `spl3/` split: say in the proposal which layer is affected.
- **Specs say WHAT, design says HOW, tasks say DO.** If a requirement mentions a class or file name, it probably belongs in the design.
- **Language-visible behavior needs a scenario.** If a user's `.spl` file would behave differently, it is a requirement change.
- **Keep `docs/DEV/` design notes?** Yes for exploratory notes; once a decision is made, it lives in the change's `design.md` and the notes can link to it. Do not maintain both for the same decision.
- **Commit `openspec/`.** It is currently untracked (`?? openspec/`); add it to git so the history and archive are shared.
- **Small tasks.** If `tasks.md` has more than ~15 items, split the change.

## 8. When *not* to use a change

Typos, comment fixes, doc wording, dependency pin bumps: just do them. Use OpenSpec when behavior, public CLI/API, or architecture changes, or when you would otherwise write a `docs/DEV/` plan first.

## 9. Gotchas

- `openspec list` shows only *active* changes, so it is empty once everything is archived; use `openspec list --specs` for capabilities and look in `~/openspec/graph-store/openspec/changes/archive/` for history.
- Do not hand-create change folders; use `openspec new change` (the propose workflow does this) so metadata is created.
- Specs must use the required format (`### Requirement:` with `#### Scenario:` blocks); run `openspec validate` if archive complains.
- See `Findings.md` for the rationale behind the suggested first changes.
