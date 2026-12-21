"""spl3 text2spl: compile a natural-language workflow description into SPL."""

import asyncio
from pathlib import Path

import click

from spl3.cli._common import llm_options
from spl3.cli._spl_format import format_spl


# ------------------------------------------------------------------ #
# spl3 text2spl                                                       #
# ------------------------------------------------------------------ #

def _open_code_rag(use_code_rag):
    """Open the Code-RAG store for text2spl, or None.

    Never fails the command: a missing/empty/unavailable store is reported on
    stderr (with the path and the seed command) and text2spl falls back to its
    static examples.
    """
    if use_code_rag is None:
        try:
            from spl.config import load_config
            use_code_rag = bool(load_config().get("code_rag.enabled", True))
        except Exception:
            use_code_rag = True
    if not use_code_rag:
        return None
    try:
        from spl3.code_rag import CodeRAGStore
        store = CodeRAGStore()
    except Exception as exc:
        click.echo(f"Code-RAG unavailable ({exc}); using static examples.", err=True)
        return None
    if store.count() == 0:
        click.echo(f"Code-RAG: store at {store.storage_dir} is empty; using static examples. "
                   f"Seed it with: spl3 code-rag seed cookbook --catalog cookbook/cookbook_catalog.json",
                   err=True)
        return None
    click.echo(f"Code-RAG: {store.count()} examples indexed ({store.storage_dir})", err=True)
    return store


@click.command("text2spl", short_help="Compile workflow description in natural language into SPL code.")
@click.argument("description", required=False, default=None)
@click.option("--description", "-d", "description_opt", default=None, metavar="TEXT_OR_FILE",
              help="Natural language description, a file path, or a -spec.md file "
                   "(Section 0 is extracted automatically).")
@llm_options()
@click.option("--mode", type=click.Choice(["auto", "prompt", "workflow"]),
              default="auto", show_default=True,
              help="Generation mode.")
@click.option("--validate/--no-validate", default=True, show_default=True,
              help="Validate generated SPL code.")
@click.option("--output", "-o", default=None, metavar="FILE",
              help="Write generated SPL to FILE.")
@click.option("--prompt", "prompt_debug", is_flag=True, default=False,
              help="Display the LLM prompt and exit.")
@click.option("--code-rag/--no-code-rag", "use_code_rag", default=None,
              help="Retrieve similar (description, SPL) pairs from the Code-RAG store as "
                   "few-shot examples (default: code_rag.enabled in config).")
def cmd_text2spl(description, description_opt, adapter, model, mode, validate, output, prompt_debug,
                 use_code_rag):
    """Compile natural language DESCRIPTION into SPL 3.0 code.

    DESCRIPTION may be:
      - a literal string passed as a positional argument or via --description
      - a path to a plain text / markdown file (full file used as description)
      - a path to a *-spec.md file (Section 0 is extracted automatically)

    \b
    Examples:
      spl3 text2spl "summarize a document with a 2000 token budget"
      spl3 text2spl --description flow-splc-python_pocketflow-spec.md --mode workflow -o agent.spl
      spl3 text2spl "build a review agent" --mode workflow -o review.spl
      spl3 text2spl "classify intent" --adapter ollama -m gemma3
    """
    import re as _re
    from spl3.text2spl import Text2SPL
    from spl3.adapters import get_adapter

    # Resolve description: --description option takes precedence over positional arg
    raw = description_opt or description
    if not raw:
        raise click.UsageError(
            "Provide a description as a positional argument or via --description."
        )

    # If it looks like a file path, read it
    candidate = Path(raw)
    if candidate.exists() and candidate.is_file():
        content = candidate.read_text(encoding="utf-8")
        # If it's a -spec.md, extract Section 0
        if candidate.name.endswith("-spec.md") or candidate.suffix == ".md":
            # Match "## 0. ..." up to the next "## " heading or end of file
            m = _re.search(
                r"^##\s*0\..*?\n(.*?)(?=^##\s|\Z)",
                content,
                _re.MULTILINE | _re.DOTALL,
            )
            if m:
                section0 = m.group(1).strip()
                click.echo(f"Extracted Section 0 from {candidate.name} "
                           f"({len(section0)} chars)", err=True)
                raw = section0
            else:
                click.echo(f"No 'Section 0' heading found in {candidate.name} — "
                           "using full file content.", err=True)
                raw = content.strip()
        else:
            raw = content.strip()

    adapter = adapter or "ollama"
    try:
        llm = get_adapter(adapter, **({"model": model} if model else {}))
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc

    code_rag = _open_code_rag(use_code_rag)
    compiler = Text2SPL(adapter=llm, code_rag=code_rag)

    if prompt_debug:
        system, user = compiler.build_prompt(raw, mode=mode)
        click.echo("=" * 70)
        click.echo("LLM SYSTEM PROMPT:")
        click.echo("=" * 70)
        click.echo(system)
        click.echo("\n" + "=" * 70)
        click.echo("LLM USER PROMPT:")
        click.echo("=" * 70)
        click.echo(user)
        return

    try:
        spl_code = asyncio.run(compiler.compile(raw, mode=mode))
    except Exception as exc:
        raise click.ClickException(f"Compilation failed: {exc}") from exc

    spl_code = format_spl(spl_code)

    if output:
        out_path = Path(output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(spl_code, encoding="utf-8")
        click.echo(f"Written to {output}")
    else:
        click.echo(spl_code)

    # Always validate the generated SPL using the real parser
    try:
        from spl.lexer import Lexer
        from spl3.parser import SPL3Parser
        tokens = Lexer(spl_code).tokenize()
        SPL3Parser(tokens).parse()
        click.echo("Validation: OK")
    except Exception as exc:
        click.echo(f"Validation: FAILED — {exc}", err=True)
        click.echo("  Fix the .spl file or re-run text2spl.", err=True)
