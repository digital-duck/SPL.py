"""Guards for the ``spl3`` command-line surface (OpenSpec: spl-py/cli).

The golden file ``tests/data/spl3_cli_surface.json`` records every command path,
option, default and help text. A refactor of ``spl3/cli`` must leave it
byte-identical. After a *deliberate* CLI change, regenerate it with::

    python tests/test_cli_surface.py --update
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from spl3.cli import main

GOLDEN = Path(__file__).parent / "data" / "spl3_cli_surface.json"
REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _restore_spl_logger():
    """Invoking ``main`` runs ``setup_console_logging``, which changes the global ``spl``
    logger (level, propagate, handlers). Restore it so other tests' ``caplog`` still works."""
    import logging

    lg = logging.getLogger("spl")
    level, propagate, handlers = lg.level, lg.propagate, list(lg.handlers)
    yield
    lg.setLevel(level)
    lg.propagate = propagate
    lg.handlers[:] = handlers


def _jsonable(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if callable(value):
        return f"<callable {getattr(value, '__name__', type(value).__name__)}>"
    return str(value)


def _param(p: click.Parameter) -> dict:
    d = {
        "name": p.name,
        "kind": type(p).__name__,
        "opts": list(p.opts),
        "secondary_opts": list(p.secondary_opts),
        "type": p.type.name,
        "required": p.required,
        "default": _jsonable(p.default),
        "nargs": p.nargs,
        "multiple": p.multiple,
        "envvar": _jsonable(p.envvar),
    }
    if isinstance(p, click.Option):
        d["help"] = p.help
        d["is_flag"] = p.is_flag
        d["hidden"] = p.hidden
        d["show_default"] = _jsonable(p.show_default)
        d["metavar"] = p.metavar
    if isinstance(p.type, click.Choice):
        d["choices"] = list(p.type.choices)
    return d


def _node(cmd: click.Command) -> dict:
    d = {
        "help": cmd.help,
        "hidden": cmd.hidden,
        "deprecated": bool(cmd.deprecated),
        "params": sorted((_param(p) for p in cmd.params), key=lambda x: x["name"]),
    }
    if isinstance(cmd, click.Group):
        d["commands"] = {n: _node(c) for n, c in sorted(cmd.commands.items())}
    return d


def build_surface() -> dict:
    return _node(main)


def command_paths() -> list[tuple[str, ...]]:
    paths: list[tuple[str, ...]] = [()]

    def walk(cmd: click.Command, prefix: tuple[str, ...]) -> None:
        if isinstance(cmd, click.Group):
            for name, sub in sorted(cmd.commands.items()):
                p = prefix + (name,)
                paths.append(p)
                walk(sub, p)

    walk(main, ())
    return paths


def _dump(surface: dict) -> str:
    return json.dumps(surface, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def test_surface_matches_golden():
    assert GOLDEN.exists(), f"missing {GOLDEN}; run: python tests/test_cli_surface.py --update"
    assert _dump(build_surface()) == GOLDEN.read_text(encoding="utf-8")


@pytest.mark.parametrize("path", command_paths(), ids=lambda p: " ".join(p) or "spl3")
def test_help_for_every_command(path):
    result = CliRunner().invoke(main, [*path, "--help"])
    assert result.exit_code == 0, result.output
    assert "Usage:" in result.output


def test_module_help_matches_script_help():
    proc = subprocess.run(
        [sys.executable, "-m", "spl3.cli", "--help"],
        capture_output=True, text=True, cwd=REPO, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    expected = CliRunner().invoke(main, ["--help"], prog_name="python -m spl3.cli").output
    assert proc.stdout == expected


def test_reexported_names_import():
    from spl3.cli import (  # noqa: F401
        _open_code_rag,
        _parse_llm_spec,
        _resolve_llm,
        llm_options,
        main as m,
    )

    assert m is main
    assert isinstance(m, click.Group)


if __name__ == "__main__":
    if "--update" in sys.argv:
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(_dump(build_surface()), encoding="utf-8")
        print(f"wrote {GOLDEN}")
    else:
        print(__doc__)
