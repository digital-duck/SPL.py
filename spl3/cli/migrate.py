"""spl3 migrate: migrate a codebase to a new runtime via the DODA pipeline."""

from pathlib import Path

import click

from spl3.cli._common import llm_options


# ------------------------------------------------------------------ #
# spl3 migrate                                                         #
# ------------------------------------------------------------------ #

@click.command("migrate", short_help="Migrate a codebase to a new runtime via the DODA pipeline.")
@click.argument("source", metavar="SOURCE")
@click.option("--target", "-t", required=True,
              type=click.Choice(["python/pocketflow", "python/langgraph", "python/crewai",
                                 "python/autogen", "python/liquid", "go", "ts", "python"]),
              help="Target runtime to compile to.")
@llm_options(default_adapter="claude_cli")
@click.option("--judge-adapter", default="claude_cli", show_default=True,
              help="Adapter for the final fidelity compare step.")
@click.option("--judge-model", default="claude-opus-4-6", show_default=True,
              help="Model for the final fidelity compare step.")
@click.option("--out-dir", default=None, metavar="DIR",
              help="Output directory for all artifacts. Defaults to ./migrate-<stem>-<ts>/")
@click.option("--name", default=None, metavar="NAME",
              help="Short name used in filenames (default: stem of SOURCE path).")
@click.option("--include-docs/--no-include-docs", default=True, show_default=True,
              help="Pass --include-docs to splc describe (pulls in README if present).")
@click.option("--no-rag", is_flag=True, default=False,
              help="Disable RAG context for compile and vibe steps.")
@click.option("--skip-compare", is_flag=True, default=False,
              help="Skip the final fidelity compare step.")
@click.option("--auto", is_flag=True, default=False,
              help="Non-interactive: skip human checkpoint prompts (CI / dry-run use).")
@click.option("--dry-run", is_flag=True, default=False,
              help="Print commands without executing.")
def cmd_migrate(source, target, adapter, model, judge_adapter, judge_model,
                out_dir, name, include_docs, no_rag, skip_compare, auto, dry_run):
    """Migrate an existing implementation to a new runtime via the DODA pipeline.

    \b
    Chains four steps with human checkpoints at the two IR stages:

      SOURCE  →  splc describe  →  spec.md
              →  text2mmd       →  .mmd       ⚠️  HUMAN CHECKPOINT: review topology
              →  mmd2spl        →  .spl       ⚠️  HUMAN CHECKPOINT: review IR + validate
              →  splc compile   →  target code
              →  spl3 compare   →  fidelity score

    \b
    Human checkpoints are interactive pauses (press Enter to continue, Ctrl-C to abort).
    Use --auto to skip them (non-interactive / CI mode).

    \b
    Examples:
      # Migrate a PocketFlow recipe to LangGraph
      spl3 migrate cookbook/005_self_refine/ --target python/langgraph \\
        --adapter claude_cli --model claude-sonnet-5 --out-dir ./migrate-self_refine/

      # Migrate single file, dry-run to preview commands
      spl3 migrate agent.py --target go --adapter claude_cli --dry-run

      # Non-interactive (e.g. batch migration script)
      spl3 migrate src/ --target python/pocketflow --adapter openrouter \\
        --model google/gemini-3-flash-preview --auto
    """
    import subprocess
    from datetime import datetime as _dt

    src_path = Path(source).expanduser().resolve()
    if not src_path.exists():
        raise click.ClickException(f"SOURCE not found: {src_path}")

    stem = name or src_path.stem
    ts   = _dt.now().strftime("%Y%m%d_%H%M%S")

    if out_dir:
        work = Path(out_dir).expanduser()
    else:
        work = Path.cwd() / f"migrate-{stem}-{ts}"
    work.mkdir(parents=True, exist_ok=True)

    llm_flags   = f"--adapter {adapter}" + (f" --model {model}" if model else "")
    judge_flags = f"--adapter {judge_adapter} --model {judge_model}"
    rag_flag    = "--no-rag" if no_rag else ""

    def _run(cmd: str, label: str) -> bool:
        click.echo(f"\n  → {cmd}")
        if dry_run:
            return True
        result = subprocess.run(cmd, shell=True, text=True)
        if result.returncode != 0:
            click.echo(f"  ✗ {label} failed (exit {result.returncode})", err=True)
            return False
        return True

    def _checkpoint(step: str, path: str, instruction: str) -> None:
        """Pause for human review. Skipped in --auto mode."""
        click.echo(f"\n{'='*60}")
        click.echo(f"  ⚠️  HUMAN CHECKPOINT — {step}")
        click.echo(f"{'='*60}")
        click.echo(f"  File : {path}")
        click.echo(f"  Task : {instruction}")
        click.echo()
        if not auto and not dry_run:
            click.prompt(
                "  Review the file, make any edits, then press Enter to continue "
                "(Ctrl-C to abort)",
                default="", show_default=False,
            )

    # ── Step 1: splc describe → spec.md ──────────────────────────────────────
    spec_file = work / f"{stem}-spec.md"
    click.echo(f"\n{'='*60}")
    click.echo(f"  MIGRATE: {src_path.name}  →  {target}")
    click.echo(f"  Output : {work}")
    click.echo(f"{'='*60}")

    click.echo("\n[ Step 1/4 ] splc describe → spec.md")
    docs_flag = "--include-docs" if include_docs else ""
    cmd1 = f"spl3 splc describe {src_path} {docs_flag} {llm_flags} -o {spec_file}".strip()
    if not _run(cmd1, "splc describe"):
        raise SystemExit(1)

    # ── Step 2: text2mmd → .mmd  (HUMAN CHECKPOINT) ──────────────────────────
    mmd_file = work / f"{stem}.mmd"
    click.echo("\n[ Step 2/4 ] text2mmd → Mermaid diagram")
    cmd2 = f"spl3 text2mmd {spec_file} {llm_flags} -o {mmd_file}"
    if not _run(cmd2, "text2mmd"):
        raise SystemExit(1)

    _checkpoint(
        "Mermaid diagram",
        str(mmd_file),
        "Verify: all nodes present, edges correct, loop back-edge present, no dangling nodes.\n"
        "  Edit the .mmd file directly to fix any issues before continuing.",
    )

    # ── Step 3: mmd2spl → .spl  (HUMAN CHECKPOINT) ───────────────────────────
    spl_file = work / f"{stem}.spl"
    click.echo("\n[ Step 3/4 ] mmd2spl → SPL IR")
    cmd3 = f"spl3 mmd2spl {mmd_file} {llm_flags} -o {spl_file}"
    if not _run(cmd3, "mmd2spl"):
        raise SystemExit(1)

    # Auto-validate after mmd2spl
    click.echo(f"  Validating {spl_file.name} …")
    val_cmd = f"spl3 validate {spl_file}"
    click.echo(f"  → {val_cmd}")
    if not dry_run:
        subprocess.run(val_cmd, shell=True, text=True)  # non-fatal — user reviews next

    _checkpoint(
        "SPL IR",
        str(spl_file),
        "Check: CREATE FUNCTION bodies use {{param}} single-braces, WHILE loops have exits,\n"
        "  all GENERATE calls reference declared functions, no invented keywords.\n"
        "  Fix any issues in the .spl file before continuing.",
    )

    # ── Step 4: splc compile → target ─────────────────────────────────────────
    target_dir = work / "target"
    target_dir.mkdir(exist_ok=True)
    click.echo(f"\n[ Step 4/4 ] splc compile → {target}")
    llm_compile = "--use-llm" if target not in ("python/pocketflow", "python/langgraph", "go", "ts") else ""
    cmd4 = (
        f"spl3 splc compile {spl_file} --lang {target} {llm_compile} "
        f"{llm_flags} --out-dir {target_dir} {rag_flag} --overwrite"
    ).strip()
    if not _run(cmd4, "splc compile"):
        raise SystemExit(1)

    # ── Optional: fidelity compare ────────────────────────────────────────────
    if not skip_compare:
        # Describe the target output to get spec2, then compare spec1 vs spec2
        spec2_file  = work / f"{stem}-spec2.md"
        score_file  = work / f"{stem}-migration-score.md"
        click.echo("\n[ Bonus ] Fidelity compare: describe target → compare specs")
        cmd5a = f"spl3 splc describe {target_dir}/ {llm_flags} -o {spec2_file}"
        if _run(cmd5a, "splc describe target"):
            cmd5b = (
                f"spl3 compare {spec_file} {spec2_file} "
                f"{judge_flags} -o {score_file}"
            )
            _run(cmd5b, "compare fidelity")

    # ── Summary ───────────────────────────────────────────────────────────────
    click.echo(f"\n{'='*60}")
    click.echo(f"  ✅ Migration complete")
    click.echo(f"{'='*60}")
    artifacts = [
        ("Spec (source)",  spec_file),
        ("Mermaid IR",     mmd_file),
        ("SPL IR",         spl_file),
        ("Target code",    target_dir),
    ]
    if not skip_compare:
        artifacts += [
            ("Spec (target)",  work / f"{stem}-spec2.md"),
            ("Fidelity score", work / f"{stem}-migration-score.md"),
        ]
    for label, path in artifacts:
        exists = "✓" if (dry_run or Path(path).exists()) else "✗"
        click.echo(f"  {exists}  {label:16}  {path}")

    if not skip_compare and not dry_run:
        score_path = work / f"{stem}-migration-score.md"
        if score_path.exists():
            click.echo(f"\n  Fidelity report → {score_path}")
