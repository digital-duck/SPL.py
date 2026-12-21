"""Shared Click groups for spl3 command modules (defined here so command modules need not import spl3.cli)."""

import click


# ------------------------------------------------------------------ #
# spl3 util — format conversion, document tools, one-off helpers     #
# ------------------------------------------------------------------ #

@click.group("util", short_help="Format conversion, document tools, and one-off helpers.")
def cmd_util():
    """Utility commands: format conversion, document generation, and helpers."""
