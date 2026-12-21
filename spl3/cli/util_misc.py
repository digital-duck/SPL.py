"""spl3 util: install-skill, explain, describe, clean-port."""

import asyncio
from pathlib import Path

import click

from spl3.cli._common import _make_out_stem, llm_options
from spl3.cli._groups import cmd_util


# ------------------------------------------------------------------ #
# spl3 util install-skill                                             #
# ------------------------------------------------------------------ #

@cmd_util.command("install-skill", short_help="Install the /spl3 Claude Code skill.")
@click.option(
    "--global/--local", "global_", default=True,
    help="Install to ~/.claude (global, default) or ./.claude (project-local).",
)
@click.option("--dry-run", is_flag=True, help="Show what would be done without making changes.")
def cmd_install_skill(global_: bool, dry_run: bool):
    """Install the /spl3 Claude Code skill so you can type /spl3 in Claude Code.

    This copies SKILL.md to the Claude Code skills directory and adds the
    required registration block to CLAUDE.md.  Safe to re-run — it is
    idempotent.

    \b
    After installing, open a new Claude Code session and type:
        /spl3 --help
    """
    import shutil

    skill_src = Path(__file__).parent.parent / "_skill" / "SKILL.md"
    if not skill_src.exists():
        raise click.ClickException(
            f"SKILL.md not found at {skill_src}. "
            "Re-install spl-llm: pip install --force-reinstall spl-llm"
        )

    claude_dir = Path.home() / ".claude" if global_ else Path.cwd() / ".claude"
    skill_dst  = claude_dir / "skills" / "spl3" / "SKILL.md"
    claude_md  = claude_dir / "CLAUDE.md"

    registration = (
        "\n# spl3\n"
        "- **spl3** (`~/.claude/skills/spl3/SKILL.md`) - Run, author, and manage SPL 3.0 workflows. Trigger: `/spl3`\n"
        'When the user types `/spl3`, invoke the Skill tool with `skill: "spl3"` before doing anything else.\n'
    )

    tag = "  (dry run)" if dry_run else ""

    # 1. Copy SKILL.md
    if dry_run:
        click.echo(f"  would create  {skill_dst}")
    else:
        skill_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(skill_src, skill_dst)
        click.echo(f"  ✓  {skill_dst}")

    # 2. Patch CLAUDE.md (idempotent)
    existing = claude_md.read_text(encoding="utf-8") if claude_md.exists() else ""
    if 'skill: "spl3"' in existing or "skill: 'spl3'" in existing:
        click.echo(f"  ✓  {claude_md}  (already registered){tag}")
    else:
        if dry_run:
            click.echo(f"  would append registration block to  {claude_md}")
        else:
            with claude_md.open("a", encoding="utf-8") as f:
                f.write(registration)
            click.echo(f"  ✓  {claude_md}  (registration added)")

    click.echo("")
    if not dry_run:
        click.echo("Done. Open a new Claude Code session and type /spl3 --help to verify.")
    else:
        click.echo("Dry run complete — no files were changed.")


# ------------------------------------------------------------------ #
# spl3 explain                                                        #
# ------------------------------------------------------------------ #

@cmd_util.command("explain")
@click.argument("spl_file")
def cmd_explain(spl_file):
    """Show execution plan for an .spl file (no LLM call)."""
    from pathlib import Path
    from spl.lexer import Lexer
    from spl.analyzer import Analyzer
    from spl.optimizer import Optimizer
    from spl.explain import explain_plans
    from spl3.parser import SPL3Parser

    path = Path(spl_file)
    if not path.exists():
        raise click.ClickException(f"File not found: {path}")
    source = path.read_text(encoding="utf-8")
    try:
        tokens = Lexer(source).tokenize()
        ast = SPL3Parser(tokens).parse()
        analysis = Analyzer().analyze(ast)
        plans = Optimizer().optimize(analysis)
        click.echo(explain_plans(plans))
    except click.ClickException:
        raise
    except Exception as exc:
        raise click.ClickException(str(exc)) from exc


_DESCRIBE_PROMPT = """\
You are an expert in SPL (Structured Prompt Language), a declarative language for orchestrating
LLM workflows. SPL key constructs are:

  WORKFLOW <name>          — declares a named orchestration workflow
  INPUT @<var> <TYPE>      — input parameter declaration with optional default (:= value)
  OUTPUT @<var> <TYPE>     — output variable declaration
  CREATE FUNCTION <name>   — defines a reusable prompt template with {{parameter}} slots
  GENERATE <fn>(...) INTO @<var>   — calls an LLM using a prompt function, stores result
  CALL <tool>(...) INTO @<var>     — invokes a side-effect tool (e.g. write_file, http_get)
  WHILE <cond> DO ... END  — loop until condition is false
  EVALUATE @<var> WHEN <pattern> THEN ... ELSE ... END  — branch on variable content
  LOGGING <msg> LEVEL <INFO|DEBUG|WARN|ERROR>  — emit a structured log message
  RETURN @<var> WITH <k>=<v>, ...  — return value with metadata (status, iteration count, etc.)
  EXCEPTION WHEN <Type> THEN ...   — catch named exception types
  Exception types: MaxIterationsReached, BudgetExceeded, HallucinationDetected,
                   QualityBelowThreshold, ContextLengthExceeded, ModelOverloaded

Read the following SPL script and produce a functional specification in plain English.

Structure your output as Markdown with these sections IN ORDER:

## 0. High-level Description
Write 4-6 sentences of flowing prose (no bullet points) that form a self-contained description
rich enough to serve as a prompt for regenerating this workflow from scratch.
IMPORTANT: anchor your description using the SPL construct names above wherever they apply.
Cover ALL of the following that are present in the script:
- Pattern or technique (e.g. "self-refine", "map-reduce", "chain-of-thought")
- Every CREATE FUNCTION — name, role, and any notable prompt convention (sentinel tokens,
  scoring instructions, output format constraints)
- Control flow expressed in SPL terms: WHILE condition, EVALUATE branch, RETURN metadata
- Multi-model or multi-role design (which INPUT param drives each model choice)
- CALL side-effects (file writes, external tools) and LOGGING strategy
- Resource-limit strategy: EXCEPTION types handled and what each does

## 1. Purpose
One sentence summarising what the script accomplishes for the end user.

## 2. Inputs
A Markdown table — columns: Parameter | Default | Description.
List every INPUT variable declared in the workflow.

## 3. Process
Numbered steps in plain language following actual execution order.

## 4. Error Handling
Bullet list of each EXCEPTION case and the workflow's response.

## 5. Output
What is returned, including status codes and any metadata fields.

SPL Script:
```spl
{source}
```

Write the specification now.
"""


@cmd_util.command("describe", short_help="Generate a plain-English spec for an .spl file or folder.")
@click.argument("spl_path")
@llm_options()
@click.option("--out-dir", "spec_dir", default=None, metavar="DIR",
              help="Directory to write the spec file (default: same dir as input).")
@click.option("--prompt", "prompt_debug", is_flag=True, default=False,
              help="Display the LLM prompt and exit.")
def cmd_describe(spl_path, adapter, model, spec_dir, prompt_debug):
    """Generate a plain-English functional specification for a .spl file or folder.

    \b
    SPL_PATH can be:
      - a single .spl file  → spec named <stem>-spec.md
      - a folder            → all *.spl files in the folder are gathered and
                              described together as one recipe unit;
                              spec named <folder>-spec.md

    \b
    Examples:
      spl3 describe cookbook/005_self_refine/self_refine.spl
      spl3 describe cookbook/063_parallel_code_review/
      spl3 describe my_workflow.spl --adapter claude_cli --out-dir docs/specs
    """
    path = Path(spl_path)
    if not path.exists():
        raise click.ClickException(f"Path not found: {path}")

    if path.is_dir():
        spl_files = sorted(path.glob("*.spl"))
        if not spl_files:
            raise click.ClickException(f"No .spl files found in {path}")
        # Concatenate all sources with file headers so the LLM sees the full recipe
        parts = []
        for f in spl_files:
            parts.append(f"-- File: {f.name}\n" + f.read_text(encoding="utf-8"))
        source = "\n\n".join(parts)
        stem = path.resolve().name          # folder name → spec stem
        spec_parent = path
    else:
        source = path.read_text(encoding="utf-8")
        stem = path.stem
        spec_parent = path.parent

    prompt = _DESCRIBE_PROMPT.format(source=source)

    if prompt_debug:
        click.echo("=" * 70)
        click.echo("LLM PROMPT:")
        click.echo("=" * 70)
        click.echo(prompt)
        return

    if path.is_dir():
        click.echo(f"Describing {len(spl_files)} .spl file(s) in {path.name}/: "
                   f"{', '.join(f.name for f in spl_files)}")
    else:
        click.echo(f"Generating spec for {path.name} ...")

    try:
        from spl3.adapters import get_adapter
    except ImportError:
        raise click.ClickException("spl-llm 2.0 not installed: pip install spl-llm>=2.0.0")

    llm = get_adapter(adapter, **({"model": model} if model else {}))
    result = asyncio.run(llm.generate(prompt, **({"model": model} if model else {})))
    spec_text = result if isinstance(result, str) else getattr(result, "content", str(result))

    spec_filename = f"{stem}-spec.md"
    if spec_dir:
        out_dir = Path(spec_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        spec_path = out_dir / (_make_out_stem("spl2spec", stem) + "-spec.md")
    else:
        spec_path = spec_parent / spec_filename

    spec_path.write_text(spec_text, encoding="utf-8")
    click.echo(f"Spec written to: {spec_path}")


# ------------------------------------------------------------------ #
# spl3 util clean-port                                                 #
# ------------------------------------------------------------------ #

def _parse_port_spec(spec: str) -> list[int]:
    """Parse a comma-separated port/range spec into a sorted list of ports.

    Accepts individual ports and inclusive ranges, freely mixed and spaced,
    e.g. "8000, 8001, 8010 - 8020". Raises ValueError on anything that
    doesn't parse as an int (or int-int) after stripping whitespace.
    """
    ports: set[int] = set()
    for raw in spec.split(","):
        token = raw.strip()
        if not token:
            continue
        if "-" in token:
            lo_s, hi_s = (t.strip() for t in token.split("-", 1))
            lo, hi = int(lo_s), int(hi_s)
            if lo > hi:
                lo, hi = hi, lo
            ports.update(range(lo, hi + 1))
        else:
            ports.add(int(token))
    return sorted(ports)


def _pids_on_port(port: int) -> list[int]:
    """Return PIDs of processes with a listening socket on `port` (Linux/macOS)."""
    import subprocess
    try:
        result = subprocess.run(
            ["lsof", "-ti", f":{port}"],
            capture_output=True, text=True, timeout=5,
        )
    except FileNotFoundError:
        raise click.ClickException(
            "clean-port requires 'lsof' on PATH (present by default on macOS "
            "and most Linux distros)."
        )
    return [int(p) for p in result.stdout.split() if p.strip()]


@cmd_util.command("clean-port", short_help="Kill whatever process is listening on given ports.")
@click.argument("ports")
@click.option("--force", "-9", is_flag=True, default=False,
              help="Send SIGKILL instead of SIGTERM.")
@click.option("--dry-run", is_flag=True, default=False,
              help="Show what would be killed without killing anything.")
def cmd_clean_port(ports: str, force: bool, dry_run: bool) -> None:
    """Kill whatever process is listening on each given port.

    PORTS is a comma-separated list of ports and/or inclusive ranges:

    \b
        spl3 util clean-port "8319"
        spl3 util clean-port "8319, 8219"
        spl3 util clean-port "8319, 8219, 9000-9010"

    Stray dev servers (vite, uvicorn --reload, ...) are the usual target —
    this is a plain "whatever owns this port, kill it" hammer, not aware of
    what the process actually is.
    """
    import os
    import signal

    try:
        port_list = _parse_port_spec(ports)
    except ValueError:
        raise click.ClickException(f"Could not parse port spec: {ports!r}")
    if not port_list:
        click.echo("No ports given.")
        return

    sig = signal.SIGKILL if force else signal.SIGTERM
    any_killed = False
    for port in port_list:
        pids = _pids_on_port(port)
        if not pids:
            click.echo(f"  port {port}: nothing listening")
            continue
        for pid in pids:
            if dry_run:
                click.echo(f"  port {port}: would kill PID {pid} ({sig.name})")
                continue
            try:
                os.kill(pid, sig)
                click.echo(f"  port {port}: killed PID {pid} ({sig.name})")
                any_killed = True
            except ProcessLookupError:
                click.echo(f"  port {port}: PID {pid} already gone")
            except PermissionError:
                click.echo(f"  port {port}: no permission to kill PID {pid} (try sudo)")

    if dry_run:
        click.echo("(dry run — nothing was actually killed)")
    elif not any_killed:
        click.echo("Nothing was killed.")
