# SPL.py — Critical Review Findings

Review date: 2026-12-07 · Package `spl-llm` 3.4.1 · branch `main`
Method: read-only survey of layout, size, config, tests, docs; one full `pytest` run in `spl123`. This is a breadth review, not a line-by-line audit. Claims below are marked **[verified]** (observed directly) or **[inferred]** (from structure/naming, worth confirming).

## 1. Snapshot

| Item | Value |
|---|---|
| Tracked files | ~6,840 |
| `spl/` (2.0 core) | 34 py files, ~12.7k lines |
| `spl3/` (3.0 layer) | 84 py files, ~26.5k lines |
| `tests/` | 43 py files, ~10.6k lines |
| `cookbook/` | 139 entries, ~44.5k lines of py |
| Test run (at review) | **981 passed, 17 failed, 8 skipped** (70 s) **[verified]**. After `spl-py__fix-failing-tests`: 996 passed, 0 failed, 11 skipped |
| CI / lint / type config | none (no `.github/`, no ruff/mypy/black/pre-commit) **[verified]** |
| OpenSpec | initialized (v2.3.0); 1 spec (`test-suite`), 1 archived change (`spl-py__fix-failing-tests`) |

```
 .spl file
    |
    v
 spl/lexer -> spl/parser -> spl/analyzer -> spl/optimizer -> spl/executor
                 ^                                              ^
                 | subclass                                     | subclass
          spl3/parser (IMPORT, SET, CALL PARALLEL,      spl3/executor (workflow CALL,
                       SOLVE/ASSERT, TOOL_API)                COMMIT->exception, kernels)
                                                                |
        adapters ---- dd-llm (external) <---- DDLLMBridge ------+
        transpilers / converters: splc (Go, TS, LangGraph, ...), spl2graph, spl2mmd
```

## 2. Strengths

1. **Clean conceptual layering.** 2.0 core with 3.0 subclasses (`SPL3Parser(SPL2Parser)`, `SPL3Executor(SPL2Executor)`) keeps the language's growth additive. CLAUDE.md documents it well.
2. **Provider code is outsourced.** All real LLM SDKs live in `dd-llm`; only the `echo` test double is local. Small attack surface, no SDK churn here.
3. **Real test suite, mostly LLM-free.** ~1,000 tests, most on the `echo` adapter; Sage/Lean tests skip when tools are absent. 98% of the suite passes on a dev machine. **[verified]**
4. **Round-trip testing of converters.** `spl2graph` / `graph2spl` are tested by round-tripping cookbook recipes, which couples the corpus to correctness.
5. **Cookbook as living spec.** 139 recipes with `cookbook_catalog.json` (tier, category, active) and a runner (`run_all.py --check`). This is the closest thing the repo has to executable requirements.
6. **Rich docs.** `USER-GUIDE.md` (2.7k lines), `SETUP.md`, and a `docs/DEV/` design-note-per-feature habit. The project already thinks in "design note then feature", which maps well onto OpenSpec changes.
7. **Packaging hygiene is decent.** Optional extras per capability (`kernel`, `sage`, `solver`, `mcp`, ...), version single-sourced from `pyproject.toml` in `spl/__init__.py`. **[verified]**

## 3. Weaknesses

### 3.1 Correctness / test health
- **17 failing tests on `main`** **[verified]**. **RESOLVED 2026-12-07** by the archived change `spl-py__fix-failing-tests` (see `~/openspec/graph-store/~/openspec/graph-store/openspec/changes/archive/2026-12-07-spl-py__fix-failing-tests/`). The "Likely cause" column below is the original hypothesis; the confirmed root causes follow it. Grouped:
  | Group | Count | Likely cause |
  |---|---|---|
  | `test_english_morphology_domain.py` | 9 | domain graph data and verifier disagree (e.g. `fail: pieces of inspection include undeclared brick(s) ['in-','spect']`; `reducible(...)` returns True where test expects False). Data drift in the domain YAML vs. tests. |
  | `test_style_profiles.py` + `test_layer4_recipes.py` | 5 | tests assert on `answer_on_demand.spl` text (`@style TEXT`, `style_guide = style_instruction(style)`) that the recipe no longer contains. Tests pinned to recipe source text, recipe was refactored. |
  | `test_lean_bridge.py::TestMathlibTier` | 2 | environment-dependent (Mathlib elaboration) but **not skipped** when unavailable, so it fails instead. |
  | `test_integration.py::test_react_agent_full_pipeline` | 1 | `Procedure 'calc_growth_rate' not found`; depends on a TOOL_API library being "promoted" in local state. Hidden machine-state dependency. |
- **Confirmed root causes (from the change's design.md):**
  - Morphology (9): the YAML was deliberately redesigned to 3 primitives with 13 instance bricks; the verifier and tests were stale. Fixed by teaching `graph_lib.verify_character_lego` about instance bricks and rewriting the tests.
  - Style/layer4 (5): the recipe moved from `@style`/SOLVE to `@lvl`/CALL; tests updated.
  - Mathlib (2): *not* a missing skip. `mathlib_available()` only checked the package directory, while the lakefile's mathlib `[[require]]` was commented out, so `import Mathlib` failed. The probe now checks the lakefile, so the tier skips in that state.
  - ReAct (1): *not* TOOL_API promotion. The recipe needs `cookbook/006_react_agent/tools.py` (the CLI's `--tools`); the test now loads it.
- A red `main` with no CI means nobody is forced to notice. These are probably all small, but they erode trust in the suite.

### 3.2 Structure / maintainability
- **`spl3/cli.py` is 5,547 lines / 233 KB** (about 108 functions) plus a 1,575-line `spl/cli.py` and a separate `spl3/splc/cli.py`. This is the single largest risk for change collisions and review difficulty. **[verified]**
- **Two parallel CLIs and a shadowing import trick.** `spl3/__init__.py` extends `__path__` into a sibling `../SPL20/spl`, and `spl3/adapters/__init__.py` extends it into this repo's `spl/adapters` (intentional; `spl3.adapters.base`/`echo` resolve there) with a legacy `SPL20` branch. **[verified 2026-12-07]** `../SPL20` (last commit 2026-04-18) and `../SPL30` exist on the author's machine, so the `SPL20` fall-through is live there, but no `spl3.*` import in `spl/`, `spl3/`, `tests/` or `cookbook/` resolves through it, and the full suite gives identical results (996 passed) with it removed. It is dead code that could silently pull a stale module if one were ever missing from `spl3/`. Same-named modules (`cli.py`, `executor.py`, `parser.py`, `ast_nodes.py`, `code_rag.py`) exist in both packages, which makes "which file runs?" a real question.
- **Stale identity strings.** `spl3.__version__ = "3.0.0-alpha"` while the package is 3.4.1; the docstring still says "Momagrid as Compute OS"; `liquid.py` sends `SPL30` in HTTP headers; several files still use the names `SPL20`/`SPL30` (e.g. `SPL30_ROOT` in `spl3/splc/cli.py` actually resolves to *this* repo's root, so that one is a stale name, not an outside path). **[verified]**
- **RAG stores are mislocated and `splc --rag` is silently broken.** **[verified 2026-12-07 by reading code; not run end to end]** There are two stores: the *recipe store* (`spl3/rag/.chroma`, git-tracked, 2.8 MB, last indexed 2026-04-19; read/written by `spl3/rag/search.py` and `index_recipes.py`) and the *Code-RAG store* (`.spl/code_rag`, resolved **relative to the current directory**, used by `text2spl` and `spl3 code-rag`; not built on this machine). `spl3/splc/cli.py` checks `spl/rag/.chroma` (does not exist) and imports `rag.search` from `<repo>/spl` (no such module), so with `--rag` on by default it returns no few-shot context and says nothing unless `--verbose`. `index_recipes.py` reads its catalog from `../SPL20/cookbook/cookbook_catalog.json` (stale April copy) rather than this repo's. The Streamlit bridges use `../SPL30/spl`, which does not exist here. No tests cover any of this, and the text-to-recipe flow is untested. This is the most consequential finding of the review because RAG is the critical piece for generating new recipes from plain text.
- **Large single-file modules in the core:** `spl/parser.py` 1.8k, `spl/executor.py` 1.5k, `spl/stdlib.py` 1.3k, `spl3/executor.py` 1.2k. Tolerable for a hand-written recursive-descent parser, but executors mixing statement dispatch, retries, and logging would benefit from seams.
- **Broad exception handling:** 124 `except Exception` sites in `spl/` and `spl3/`, no bare `except:`. **[verified]** In an executor whose contract is exception channels (`EXCEPTION WHEN ...`, COMMIT status mapping), swallowing generic exceptions can hide the distinction the language promises. Worth sampling which of these are in the executor path.
- **Repo clutter in the working tree:** `NeurIPS-26-lab/` (4.9 MB), `claude/`, `.spl/`, `.serena/`, `logs/` (1.8 MB), `go_git.log` (434 KB, git-ignored), `spl_llm.egg-info/`. Several are ignored, but the root is noisy for newcomers. **[verified]**

### 3.3 Process / tooling
- **No CI.** Nothing runs the suite on push or PR.
- **No linter, formatter, or type checker configured.** For ~40k lines of library code with a public API, even `ruff` alone would pay off.
- **Commit history is uninformative:** of 50 commits, 33 are literally `refine`. **[verified]** Git history cannot currently serve as a change log; there is no CHANGELOG either **[inferred; I did not find one]**.
- **"Graduation" workflow is only in prose.** CLAUDE.md says features are prototyped in the sibling SPL30 repo and graduate here with tests and a cookbook recipe, but nothing enforces or records that gate. That is exactly what OpenSpec can encode.

## 4. Gaps

1. **No normative spec of the language.** `USER-GUIDE.md` is a tutorial/reference, not a testable spec. `docs/SPEC/` holds a single design note. There is no statement of what each statement type *must* do (retry semantics, COMMIT status to exception mapping, CALL PARALLEL ordering and failure, SOLVE/ASSERT on kernel loss). The behavior lives only in executor code and tests.
2. **No inventory of what is stable vs. experimental.** 3.4.1 ships judge, persistence (SQLite/Postgres/DBOS), cache, rag, codecs, MCP bridge, three transpilers; there is no statement of support level or which paths are covered by tests. Persistence and Postgres/DBOS look the most at risk **[inferred]**.
3. **Cookbook is not tied to tests.** `run_all.py --check` exists, but only a few recipes (`layer4`, `pii_compliance`, domain tests) have pytest coverage. Recipes needing an LLM can't be regression-tested without a recorded-response mechanism.
4. **No contract tests for the `dd-llm` boundary.** `DDLLMBridge` maps adapter names to providers. A `dd-llm` release can change behavior with `>=0.2.0` as the only pin, and there is no upper bound or compatibility test. The baseline-adapter rule (ollama, claude_cli, openrouter, momagrid) is stated in CLAUDE.md but not checked.
5. **No security/trust statement for execution features.** Python tool loading (`tools.py`, TOOL_API promotion), `CREATE TOOL_API`, kernel execution (IPython/Sage), `mcp_bridge`, and transpiled code all run user-supplied code. There is no documented sandboxing or trust model. **[inferred; not audited]**
6. **No release process.** Version in `pyproject.toml`, no tag/changelog/publish workflow documented in-repo.
7. **Packaged skill drift risk.** `spl3/_skill/SKILL.md` must be hand-synced with CLI changes (per CLAUDE.md); nothing tests that.

## 5. Prioritized recommendations

| # | Action | Effort | OpenSpec fit |
|---|---|---|---|
| 1 | ~~Get `main` green (17 failures).~~ **Done:** change `spl-py__fix-failing-tests`, archived 2026-12-07. | S | Regular change |
| 2 | Add minimal CI (pytest on py3.11/3.12) and `ruff`. | S | Change: `add-ci` |
| 3 | Backfill specs for the core language contracts (see Get-Started.md, "Seeding specs"). | M | Specs, no code |
| 4 | Fix RAG store locations (both stores under `~/.spl`), repair `splc --rag`, remove the dead `SPL20` fall-through, fix `spl3.__version__`, add tests. | M | Change: `spl-py__fix-rag-store-locations` (supersedes `remove-sibling-path-coupling`) |
| 5 | Split `spl3/cli.py` into a `cli/` package by command group, behavior-preserving. | L | Change `spl-py__split-spl3-cli` (captured). Note: `tests/test_cli.py` covers the old `spl.cli`, not `spl3.cli`; the change adds its own surface-snapshot guard first |
| 6 | Audit `except Exception` in executor paths against the exception-channel spec. | M | Change after step 3 |
| 7 | Add a CHANGELOG and require meaningful commit messages (OpenSpec archive gives you this for free). | S | Process |
| 8 | Document trust model for tools, kernels, and transpiled code. | M | Spec: `execution-trust` |

## 6. Caveats

- I did not read the executor, parser, or persistence code line by line; weaknesses in 3.2 about exception handling and size are structural signals, not confirmed bugs.
- The original categorization of the 17 failures was from assertion output; two of the four hypotheses (Mathlib skip, ReAct TOOL_API) turned out wrong once root-caused. This is a reminder that the other structural findings here are likewise unconfirmed until investigated.
- Test results are from one machine (`spl123` env, no Sage/Lean guarantees); some failures may not reproduce elsewhere.
