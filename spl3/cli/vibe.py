"""spl3 vibe: one-shot natural language to working code + README."""

import click

from spl3.cli._common import _extract_spec_intro, llm_options


@click.command("vibe", short_help="One-shot: NL description → working code + README.")
@click.argument("description", default=None, required=False, metavar="DESCRIPTION")
@click.option("--description", "-d", "description_opt", default=None, metavar="TEXT_OR_FILE",
              help="Natural language requirement or file path (overrides positional arg).")
@click.option("--spec", "spec_file", default=None, metavar="SPEC_FILE",
              help="Reverse-engineered spec file (e.g. S1-spec.md). Uses the full spec as the "
                   "authoritative requirement — bypasses Mermaid and SPL IR steps. "
                   "Mutually exclusive with --description / positional arg.")
@click.option("--target", "-t", "lang", default="python/pocketflow", show_default=True,
              help="Target language/framework (e.g. go, ts, python/langgraph).")
@llm_options()
@click.option("--output", "-o", default=None, metavar="FILE",
              help="Write generated code to FILE (single-file mode).")
@click.option("--out-dir", default=None, metavar="DIR",
              help="Write all outputs (code, README.md, test_data.py) to DIR (folder mode).")
@click.option("--rag/--no-rag", "use_rag", default=True, show_default=True,
              help="Include RAG examples from the shared SPL recipe store.")
@click.option("--rag-k", default=3, show_default=True, type=click.IntRange(1, 10),
              help="Number of RAG examples to include when --rag is on.")
@click.option("--references", multiple=True, metavar="URL_OR_PATH",
              help="Reference codebase(s) to ground the output.")
@click.option("--no-readme", is_flag=True, default=False,
              help="Skip generating readme section.")
@click.option("-v", "--verbose", "verbose", is_flag=True, default=False,
              help="Print progress and token counts.")
@click.option("--prompt", "prompt_debug", is_flag=True, default=False,
              help="Display the LLM prompt and exit.")
def cmd_vibe(description, description_opt, spec_file, lang, adapter, model, output, out_dir, use_rag, rag_k, references, no_readme, verbose, prompt_debug):
    """One-shot prototype generator: NL description → working code + README + test data.

    Generates a complete, runnable implementation directly from a natural language
    description or spec file — no .mmd or .spl IR steps required. Outputs code,
    README.md, and test data in one pass. Works with any model available via
    ollama (local) or openrouter (400+ cloud models).

    \b
    Input modes (mutually exclusive):
      positional / --description   Free-form NL or file; extracts Summary/Purpose
                                   sections if present, otherwise summarizes.
      --spec SPEC_FILE             Full spec file (e.g. S1-spec.md from splc describe).
                                   Uses the complete content as the authoritative
                                   requirement — no section filtering. Intended for
                                   the NeurIPS S7 ablation step (bypass .mmd + .spl IR).

    \b
    Output (folder mode --out-dir):
      {dir}/vibe_output.py     generated implementation
      {dir}/README.md          setup, usage, expected output
      {dir}/test_data.py       2-3 realistic test inputs

    \b
    Examples:
      # Quick prototype to a folder (recommended)
      spl3 vibe "build a ReAct research agent" --out-dir ./out

      # Against a spec file, specific model via openrouter
      spl3 vibe --description spec.md --out-dir ./out \\
        --adapter openrouter -m qwen/qwen3.6-plus

      # Spec-driven (ablation S7): full spec → code, bypassing .mmd and .spl IR
      spl3 vibe --spec S1-agent-spec.md --out-dir ./out \\
        --adapter claude_cli --model claude-sonnet-5

      # Preview prompt before sending
      spl3 vibe --spec S1-spec.md --adapter claude_cli --prompt
    """
    from pathlib import Path
    from spl3.splc.cli import (
        SUPPORTED_LANGS, VIBE_SYSTEM_PROMPT, VIBE_README_INSTRUCTION,
        _fetch_rag_examples, _fetch_references, compile_llm_code
    )

    if lang not in SUPPORTED_LANGS:
        available = ", ".join(SUPPORTED_LANGS.keys())
        raise click.UsageError(f"Invalid target '{lang}'. Supported: {available}")

    lang_meta = SUPPORTED_LANGS[lang]

    # ── Resolve input ─────────────────────────────────────────────────────────
    # --spec: full spec file, used as-is (spec-driven coding, NeurIPS S7 ablation)
    # --description / positional: free text or file with section extraction
    if spec_file and (description_opt or description):
        raise click.UsageError("--spec is mutually exclusive with --description / positional arg.")

    if spec_file:
        spec_path = Path(spec_file)
        if not spec_path.exists() or not spec_path.is_file():
            raise click.UsageError(f"--spec file not found: {spec_file}")
        raw_desc = spec_path.read_text(encoding="utf-8")
        prompt_label = "Functional Specification"
        if verbose:
            click.echo(f"  Spec-driven mode: {spec_path.name} ({len(raw_desc)} chars) — full content used, no IR steps")
    else:
        raw = description_opt or description
        if not raw:
            raise click.UsageError(
                "Provide a description as a positional argument, --description, or --spec."
            )
        candidate = Path(raw)
        if candidate.exists() and candidate.is_file():
            try:
                from spl3.adapters import get_adapter as _get_adapter
                _llm = _get_adapter(adapter, **({"model": model} if model else {}))
            except Exception:
                _llm = None
            raw_desc = _extract_spec_intro(candidate.read_text(encoding="utf-8"), llm=_llm, model=model)
            if verbose:
                click.echo(f"  Spec extracted: {len(raw_desc)} chars (Summary/Purpose sections, numbered sections, or LLM summary)")
        else:
            raw_desc = raw
        prompt_label = "Requirement to Implement"

    # ── Fetch references ──────────────────────────────────────────────────────
    ref_context = _fetch_references(references, verbose=verbose)

    # ── RAG few-shot examples ─────────────────────────────────────────────────
    rag_context = ""
    if use_rag:
        # Pass raw_desc as the RAG query directly — bypasses _spl_to_query()
        # which is designed for SPL syntax and would return "SPL workflow" for
        # natural language input.
        rag_context = _fetch_rag_examples(raw_desc, lang, k=rag_k, verbose=verbose, query=raw_desc)

    # ── Build prompt ──────────────────────────────────────────────────────────
    readme_instruction = "" if no_readme else VIBE_README_INSTRUCTION

    vibe_system = VIBE_SYSTEM_PROMPT.format(
        lang_label   = lang_meta["label"],
        readme_instr = readme_instruction,
    )

    prompt_parts = [vibe_system]
    if rag_context:
        prompt_parts.append(rag_context)
    if ref_context:
        prompt_parts.append(ref_context)

    prompt_parts.append(
        f"# {prompt_label}\n\n"
        f"{raw_desc}\n\n"
        f"Generate the {lang_meta['label']} code now."
    )

    full_prompt = "\n\n---\n\n".join(prompt_parts)

    if prompt_debug:
        click.echo("=" * 70)
        click.echo("LLM PROMPT:")
        click.echo("=" * 70)
        click.echo(full_prompt)
        click.echo(f"\n[Prompt length: {len(full_prompt)} chars / ~{len(full_prompt)//4} tokens]")
        return

    click.echo(f"Vibing {lang} code using {adapter}...")
    # vibe prompts are large — double the default timeout for claude_cli
    impl_code, readme_text, test_data = compile_llm_code(
        full_prompt, adapter=adapter, model=model, verbose=verbose, timeout=600
    )

    ext = lang_meta.get("ext", ".py").lstrip(".")  # strip leading dot: ".py" → "py"

    if out_dir:
        # ── Folder mode: write code + README.md + test_data.py to out_dir ──
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        # derive a clean stem from the description or lang
        stem = Path(output).stem if output else "vibe_output"
        code_file = out_path / f"{stem}.{ext}"
        code_file.write_text(impl_code, encoding="utf-8")
        click.echo(f"Code    → {code_file}")
        if readme_text and not no_readme:
            readme_file = out_path / "README.md"
            readme_file.write_text(readme_text, encoding="utf-8")
            click.echo(f"Readme  → {readme_file}")
        if test_data:
            test_file = out_path / f"test_data.{ext}"
            test_file.write_text(test_data, encoding="utf-8")
            click.echo(f"Tests   → {test_file}")
    elif output:
        # ── Single-file mode ─────────────────────────────────────────────────
        out_path = Path(output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(impl_code, encoding="utf-8")
        click.echo(f"Code written to: {output}")
        if readme_text and not no_readme:
            readme_path = out_path.with_name(out_path.stem + "-readme.md")
            readme_path.write_text(readme_text, encoding="utf-8")
            click.echo(f"Readme written to: {readme_path}")
        if test_data:
            test_path = out_path.with_name(out_path.stem + f"-test_data.{ext}")
            test_path.write_text(test_data, encoding="utf-8")
            click.echo(f"Test data written to: {test_path}")
    else:
        click.echo(impl_code)
        if readme_text:
            click.echo("\n--- README ---\n")
            click.echo(readme_text)
        if test_data:
            click.echo("\n--- TEST DATA ---\n")
            click.echo(test_data)


_VIBE_PROMPT = """\
You are an expert software engineer. Your task is to generate complete, production-ready source code
for a {target} application based on the following requirement.

Requirement:
{description}

MANDATORY CONSTRAINTS:
1. Generate ONLY the source code. No explanations, no preambles, no markdown fences.
2. The code must be complete and executable.
3. If using Python/PocketFlow, ensure the workflow implements robust error handling and follows the
   latest patterns for node-based orchestration.
4. Include all necessary imports and a main execution block for testing.

Generate the code now.
"""
