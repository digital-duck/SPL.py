"""SPL 3.0 CLI: spl

Commands:
  spl register <path>             Register workflows from .spl file(s) into Hub registry
  spl run <file.spl>              Run an orchestrator workflow
  spl describe <file.spl>         Generate a plain-English functional specification
  spl registry list               List registered workflows (local + Hub)
  spl peers list                  List peer Hubs and their workflow counts
  spl peers add <url>             Add a peer Hub (peering handshake)

This package holds the entry point (``main``) and the command registration; each
command group lives in its own module (see the ``add_command`` block below).
"""

from importlib.metadata import version as _pkg_version

import click

from spl3.logging_config import setup_console_logging

try:
    _SPL_VERSION = _pkg_version("spl-llm")
except Exception:
    _SPL_VERSION = "unknown"

# Importable names that other code depends on (spec: spl-py/cli).
from spl3.cli._common import (  # noqa: F401
    _SPL_LOG_DIR,
    _CapturingAdapter,
    _make_out_stem,
    _parse_llm_spec,
    _resolve_llm,
    _resolve_log_dir,
    _start_run_log,
    _write_run_log,
    llm_options,
)
from spl3.cli.text2spl import _open_code_rag  # noqa: F401

from spl3.cli._groups import cmd_util
from spl3.cli.code_rag import cmd_code_rag
from spl3.cli.compare import cmd_compare, cmd_compare_bom
from spl3.cli.configure import _load_spl_config_into_env, cmd_configure
from spl3.cli.experiment import cmd_experiment
from spl3.cli.hub import cmd_hub
from spl3.cli.judge import cmd_judge
from spl3.cli.migrate import cmd_migrate
from spl3.cli.run_cmd import run
from spl3.cli.show import cmd_show
from spl3.cli.spl_test import cmd_test
from spl3.cli.text2spl import cmd_text2spl
from spl3.cli.tool_api import cmd_tool_api
from spl3.cli.validate import cmd_validate
from spl3.cli.vibe import cmd_vibe

# Importing these attaches their commands to the shared ``util`` group.
from spl3.cli import util_graph, util_image, util_mermaid, util_misc, util_pdf  # noqa: F401


@click.group(
    help=f"SPL 3.0 — Declarative Structured Prompt Language (v{_SPL_VERSION}).",
    context_settings=dict(terminal_width=120, help_option_names=["-h", "--help"]),
)
@click.version_option(_SPL_VERSION, "--version", "-V", prog_name="spl3")
@click.option("--hub", default=None, envvar="SPL3_HUB", help="Momagrid Hub URL")
@click.option("--verbose", "-v", is_flag=True)
@click.pass_context
def main(ctx, hub, verbose):
    """SPL 3.0 — Declarative Structured Prompt Language."""
    _load_spl_config_into_env()
    setup_console_logging("debug" if verbose else None)    # warnings/info on stderr; `run` adds a log file
    ctx.ensure_object(dict)
    ctx.obj["hub"] = hub
    ctx.obj["verbose"] = verbose


@main.command("help")
@click.pass_context
def cmd_help(ctx):
    """Show this help message and exit."""
    click.echo(ctx.parent.get_help())


# ------------------------------------------------------------------ #
# Command registration                                                #
# ------------------------------------------------------------------ #

from spl3.splc.cli import splc as _splc_command
from spl3.docs.cli import cmd_docs as _docs_command
from spl3.cache.cli import cmd_cache as _cache_command

main.add_command(run, name="run")
main.add_command(cmd_test, name="test")
main.add_command(cmd_validate, name="validate")
main.add_command(cmd_configure, name="configure")
main.add_command(cmd_hub, name="hub")
main.add_command(cmd_code_rag, name="code-rag")
main.add_command(cmd_text2spl, name="text2spl")
main.add_command(cmd_tool_api, name="tool-api")
main.add_command(cmd_util, name="util")
main.add_command(cmd_experiment, name="experiment")
main.add_command(cmd_compare, name="compare")
main.add_command(cmd_compare_bom, name="compare-bom")
main.add_command(cmd_judge, name="judge")
main.add_command(cmd_show, name="show")
main.add_command(cmd_vibe, name="vibe")
main.add_command(cmd_migrate, name="migrate")
main.add_command(_docs_command, name="docs")
main.add_command(_splc_command, name="splc")
main.add_command(_cache_command, name="cache")
