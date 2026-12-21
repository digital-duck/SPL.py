"""spl3 validate: parse and check .spl files."""

import click


# ------------------------------------------------------------------ #
# spl3 validate                                                       #
# ------------------------------------------------------------------ #

@click.command("validate")
@click.argument("spl_files", nargs=-1, required=True)
@click.option("--semantic/--no-semantic", default=True, show_default=True,
              help="Run semantic lint checks (undefined vars, unreachable code, WHILE exits, CALL targets)")
@click.option("--strict", is_flag=True, default=False,
              help="Exit non-zero if any WARN-level issues are found (default: only ERRORs count)")
def cmd_validate(spl_files, semantic, strict):
    """Validate SPL syntax and semantics of one or more .spl files.

    \b
    Syntax checks (always):
      - Lexer + parser — catches malformed tokens, unclosed blocks, unknown keywords

    Semantic checks (--semantic, on by default):
      - Undefined variable  @x used before GENERATE/CALL/assignment defines it
      - Unreachable code    statements after RETURN inside a workflow
      - Potential infinite  WHILE loop with no RETURN inside body and no max_iterations
      - Undefined CALL      procedure not in CREATE FUNCTION declarations or stdlib

    Examples:
      spl3 validate workflow.spl
      spl3 validate tests/claude_cli/sonnet/*.spl --strict
      spl3 validate workflow.spl --no-semantic
    """
    from pathlib import Path
    from spl.lexer import Lexer
    from spl3.parser import SPL3Parser
    from spl3.linter import lint_program

    errors = 0
    warnings = 0

    for spl_file in spl_files:
        path = Path(spl_file)
        if not path.exists():
            click.echo(f"MISSING: {path}", err=True)
            errors += 1
            continue
        source = path.read_text(encoding="utf-8")
        try:
            tokens = Lexer(source).tokenize()
            program = SPL3Parser(tokens).parse()
        except Exception as exc:
            click.echo(f"SYNTAX ERROR: {path} — {exc}", err=True)
            errors += 1
            continue

        # Semantic lint pass
        file_warns = 0
        if semantic:
            try:
                issues = lint_program(program)
                for issue in issues:
                    click.echo(f"  {issue}  ({path})", err=(issue.level == "ERROR"))
                    if issue.level == "ERROR":
                        errors += 1
                    else:
                        file_warns += 1
                        warnings += 1
            except Exception as exc:
                click.echo(f"  LINT ERROR: {path} — {exc}", err=True)

        if file_warns == 0 and errors == 0:
            click.echo(f"OK: {path}")
        elif file_warns > 0:
            click.echo(f"OK (with {file_warns} warning(s)): {path}")

    if errors or (strict and warnings):
        raise SystemExit(errors or 1)
