"""spl3 configure: read and write persistent SPL configuration (~/.spl/config)."""

from pathlib import Path
import click


# ------------------------------------------------------------------ #
# spl3 configure                                                      #
# ------------------------------------------------------------------ #

_SPL_CONFIG_FILE = Path.home() / ".spl" / "config"

# Named config sources.  "vibescope" path is discovered at runtime.
_CONFIG_SOURCES = {
    "spl":       _SPL_CONFIG_FILE,
}

# Candidate locations for the VibeSCOPE project .env, tried in order.
_VIBESCOPE_CANDIDATES = [
    Path.home() / "projects" / "digital-duck" / "vibescope" / ".env",
    Path.home() / "vibescope" / ".env",
    Path.home() / ".vibescope" / ".env",
]


def _resolve_source(name_or_path: str) -> Path:
    """Resolve a source name ('spl', 'vibescope') or a literal path to a Path."""
    if name_or_path == "spl":
        return _SPL_CONFIG_FILE
    if name_or_path == "vibescope":
        # Check VIBESCOPE_PROJECT_DIR env var or configured key first
        env_dir = (
            import_os().environ.get("VIBESCOPE_PROJECT_DIR")
            or _config_read_file(_SPL_CONFIG_FILE).get("VIBESCOPE_PROJECT_DIR")
        )
        if env_dir:
            p = Path(env_dir).expanduser() / ".env"
            if p.exists():
                return p
        for candidate in _VIBESCOPE_CANDIDATES:
            if candidate.exists():
                return candidate
        raise click.ClickException(
            "Cannot find VibeSCOPE .env file.\n"
            "Set VIBESCOPE_PROJECT_DIR in ~/.spl/config or as an env var, "
            "or pass the path directly: spl3 configure export --source path/to/.env"
        )
    # Treat as a literal file path
    p = Path(name_or_path).expanduser()
    if not p.exists():
        raise click.ClickException(f"Config file not found: {p}")
    return p


def import_os():
    import os
    return os


def _dotenv_parse(text: str) -> dict[str, str]:
    """Parse a .env / KEY=VALUE file, skipping comments and blank lines.
    Strips inline comments (# ...) and optional surrounding quotes from values.
    """
    result: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        # Strip inline comment
        if " #" in v:
            v = v[: v.index(" #")]
        v = v.strip().strip('"').strip("'")
        if k:
            result[k] = v
    return result


def _config_read_file(path: Path) -> dict[str, str]:
    """Read a KEY=VALUE config file. Returns {} if the file doesn't exist."""
    if not path.exists():
        return {}
    return _dotenv_parse(path.read_text(encoding="utf-8"))


def _config_read() -> dict[str, str]:
    """Read ~/.spl/config."""
    return _config_read_file(_SPL_CONFIG_FILE)


def _config_write_file(path: Path, data: dict[str, str]) -> None:
    """Upsert key=value pairs into path, preserving comments and key order."""
    path.parent.mkdir(parents=True, exist_ok=True)
    remaining = dict(data)  # keys yet to be written
    lines: list[str] = []
    if path.exists():
        for raw in path.read_text(encoding="utf-8").splitlines():
            stripped = raw.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                k = stripped.partition("=")[0].strip()
                if k in remaining:
                    lines.append(f"{k}={remaining.pop(k)}")
                    continue
            lines.append(raw)
    # Append keys not already present in the file
    for k, v in remaining.items():
        lines.append(f"{k}={v}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _config_write(data: dict[str, str]) -> None:
    """Write to the default SPL config file."""
    _config_write_file(_SPL_CONFIG_FILE, data)


def _load_spl_config_into_env() -> None:
    """Load ~/.spl/config into os.environ so executor class-level defaults pick them up.

    Shell env vars already set take precedence — config file only fills gaps.
    Also loads .env from CWD when present, with the same no-overwrite rule.
    """
    import os
    for path in (_SPL_CONFIG_FILE, Path(".env")):
        for k, v in _config_read_file(path).items():
            if v and k not in os.environ:
                os.environ[k] = v


def _dotenv_format(data: dict[str, str], header: str = "") -> str:
    """Render a dict as .env-format text."""
    lines = []
    if header:
        lines.append(header)
        lines.append("")
    for k, v in data.items():
        lines.append(f"{k}={v}")
    return "\n".join(lines) + "\n"


@click.group("configure", short_help="Read and write persistent SPL configuration.")
def cmd_configure():
    """Read and write persistent SPL configuration stored in ~/.spl/config.

    \b
    Named config sources:
      spl        ~/.spl/config          (SPL runtime defaults, adapter keys)
      vibescope  <project>/.env         (VibeSCOPE server and UI settings)
      <path>     any explicit file path

    The VibeSCOPE .env is auto-discovered from VIBESCOPE_PROJECT_DIR or
    common locations. Override by setting VIBESCOPE_PROJECT_DIR in ~/.spl/config.
    """


@cmd_configure.command("init")
@click.option("--from", "from_file", default=None, metavar="FILE",
              help="Source .env file. Defaults to .env then example.env in CWD.")
@click.option("--overwrite", is_flag=True,
              help="Overwrite keys already present in ~/.spl/config.")
@click.option("--dry-run", is_flag=True,
              help="Show what would be written without modifying any file.")
def cmd_configure_init(from_file, overwrite, dry_run):
    """Bootstrap ~/.spl/config from example.env or a given .env file.

    Copies non-empty values from the source into ~/.spl/config, skipping
    keys already configured (use --overwrite to replace them).

    \b
      spl3 configure init                       # from example.env or .env in CWD
      spl3 configure init --from /path/.env     # explicit source
      spl3 configure init --overwrite           # replace existing keys too
      spl3 configure init --dry-run             # preview without writing
    """
    # Discover source file
    if from_file:
        src = Path(from_file).expanduser()
        if not src.exists():
            raise click.ClickException(f"File not found: {src}")
    else:
        for candidate in (Path(".env"), Path("example.env")):
            if candidate.exists():
                src = candidate
                break
        else:
            raise click.ClickException(
                "No .env or example.env found in the current directory.\n"
                "Pass an explicit file: spl3 configure init --from /path/to/example.env"
            )

    incoming = _config_read_file(src)
    # Strip blank values (template placeholders like KEY=)
    incoming = {k: v for k, v in incoming.items() if v}

    if not incoming:
        raise click.ClickException(f"No non-empty KEY=VALUE pairs found in {src}")

    existing = _config_read_file(_SPL_CONFIG_FILE)
    to_write: dict[str, str] = {}
    skipped: list[str] = []
    for k, v in incoming.items():
        if k in existing and not overwrite:
            skipped.append(k)
        else:
            to_write[k] = v

    tag = "  (dry-run)" if dry_run else ""
    click.echo(f"\n  Bootstrapping ~/.spl/config from {src}{tag}\n")
    col_w = max(len(k) for k in incoming) + 2
    if to_write:
        click.echo(f"  {'KEY'.ljust(col_w)}  VALUE")
        click.echo(f"  {'-' * col_w}  -----")
        for k, v in to_write.items():
            click.echo(f"  {k.ljust(col_w)}  {v}")
    if skipped:
        click.echo(f"\n  Skipped (already set — use --overwrite to replace):")
        for k in skipped:
            click.echo(f"    {k}")

    if to_write and not dry_run:
        _config_write_file(_SPL_CONFIG_FILE, to_write)
        click.echo(f"\n  Wrote {len(to_write)} key(s) → {_SPL_CONFIG_FILE}")
    elif dry_run:
        click.echo("\n  (dry-run: no files written)")


@cmd_configure.command("set")
@click.argument("pairs", nargs=-1, required=True, metavar="KEY=VALUE [KEY=VALUE ...]")
@click.option("--dest", default="spl", metavar="SOURCE",
              help="Config destination: spl (default), vibescope, or a file path.")
def cmd_configure_set(pairs, dest):
    """Set one or more configuration values.

    Accepts KEY=VALUE pairs as separate arguments or comma-separated in a
    single argument:

    \b
      spl3 configure set SPL_DEFAULT_ADAPTER=claude_cli
      spl3 configure set SPL_DEFAULT_ADAPTER=ollama SPL_DEFAULT_MODEL=gemma3
      spl3 configure set SPL_DEFAULT_ADAPTER=openrouter,SPL_DEFAULT_MODEL=qwen/qwen3-235b-a22b
      spl3 configure set VIBESCOPE_LOG_LEVEL=DEBUG --dest vibescope
    """
    updates: dict[str, str] = {}
    for token in pairs:
        for item in token.split(","):
            item = item.strip()
            if not item:
                continue
            if "=" not in item:
                raise click.BadParameter(
                    f"Expected KEY=VALUE, got: {item!r}", param_hint="pairs"
                )
            k, _, v = item.partition("=")
            k, v = k.strip(), v.strip()
            if not k:
                raise click.BadParameter(
                    f"Empty key in: {item!r}", param_hint="pairs"
                )
            updates[k] = v

    target = _resolve_source(dest) if dest != "spl" else _SPL_CONFIG_FILE
    _config_write_file(target, dict(updates))

    for k, v in updates.items():
        click.echo(f"  set  {k}={v}")
    click.echo(f"\nSaved to {target}")


@cmd_configure.command("get")
@click.argument("keys", nargs=-1, metavar="[KEY [KEY ...]]")
@click.option("--source", default="spl", metavar="SOURCE",
              help="Config source: spl (default), vibescope, or a file path.")
def cmd_configure_get(keys, source):
    """Show configuration values.

    With no arguments, prints all keys in a table.
    With one or more KEY names, prints only those keys.

    \b
      spl3 configure get
      spl3 configure get SPL_DEFAULT_ADAPTER
      spl3 configure get SPL_DEFAULT_ADAPTER SPL_DEFAULT_MODEL
      spl3 configure get --source vibescope
      spl3 configure get VIBESCOPE_LOG_LEVEL --source vibescope
    """
    src_path = _resolve_source(source) if source != "spl" else _SPL_CONFIG_FILE
    data = _config_read_file(src_path)

    import os
    if not data and not keys:
        click.echo(f"No configuration found in {src_path}")
        click.echo("  Run: spl3 configure init   (bootstrap from example.env / .env)")
        return

    if keys:
        requested: dict[str, str] = {}
        for k in keys:
            for k2 in k.split(","):
                k2 = k2.strip()
                if k2:
                    requested[k2] = data.get(k2, "(not set)")
        data = requested

    col_w   = max((len(k) for k in data), default=10) + 2
    val_w   = max((len(v) for v in data.values()), default=5) + 2
    click.echo(f"\n  {'KEY'.ljust(col_w)}  {'FILE VALUE'.ljust(val_w)}  EFFECTIVE (env)")
    click.echo(f"  {'-' * col_w}  {'-' * val_w}  ---------------")
    for k, v in data.items():
        effective = os.environ.get(k, "(not in env)")
        marker = "" if effective == v or v == "(not set)" else "  ← overridden"
        click.echo(f"  {k.ljust(col_w)}  {v.ljust(val_w)}  {effective}{marker}")
    click.echo(f"\n  Source: {src_path}")


@cmd_configure.command("export")
@click.option("--source", default="spl", metavar="SOURCE",
              help="Config source: spl (default), vibescope, or a file path.")
@click.option("-o", "--output", default=None, metavar="FILE",
              help="Write to FILE instead of stdout.")
@click.option("--keys", default=None, metavar="KEY[,KEY...]",
              help="Export only these comma-separated keys.")
def cmd_configure_export(source, output, keys):
    """Export configuration as a .env file.

    Reads from the named source and writes valid KEY=VALUE lines that can be
    sourced by a shell or consumed by dotenv-aware tools.

    \b
      spl3 configure export                         # SPL config → stdout
      spl3 configure export -o backup.env           # SPL config → file
      spl3 configure export --source vibescope      # VibeSCOPE .env → stdout
      spl3 configure export --source vibescope -o combined.env
      spl3 configure export --keys SPL_DEFAULT_ADAPTER,SPL_DEFAULT_MODEL
    """
    src_path = _resolve_source(source) if source != "spl" else _SPL_CONFIG_FILE
    data = _config_read_file(src_path)

    if not data:
        raise click.ClickException(f"No configuration found in {src_path}")

    if keys:
        wanted = {k.strip() for k in keys.split(",") if k.strip()}
        data = {k: v for k, v in data.items() if k in wanted}

    header = f"# Exported from {src_path}"
    text = _dotenv_format(data, header=header)

    if output:
        out_path = Path(output).expanduser()
        out_path.write_text(text, encoding="utf-8")
        click.echo(f"Exported {len(data)} key(s) → {out_path}")
    else:
        click.echo(text, nl=False)


@cmd_configure.command("import")
@click.argument("file", metavar="FILE")
@click.option("--dest", default="spl", metavar="SOURCE",
              help="Config destination: spl (default), vibescope, or a file path.")
@click.option("--keys", default=None, metavar="KEY[,KEY...]",
              help="Import only these comma-separated keys.")
@click.option("--dry-run", is_flag=True,
              help="Show what would be written without modifying any file.")
def cmd_configure_import(file, dest, keys, dry_run):
    """Import configuration from a .env file.

    Reads KEY=VALUE pairs from FILE (comments and blank lines are ignored)
    and merges them into the destination config, preserving existing keys
    and comments.

    \b
      spl3 configure import backup.env
      spl3 configure import .env.example --dest vibescope
      spl3 configure import combined.env --keys SPL_DEFAULT_ADAPTER,OPENROUTER_API_KEY
      spl3 configure import production.env --dry-run
    """
    src = Path(file).expanduser()
    if not src.exists():
        raise click.ClickException(f"File not found: {src}")

    data = _config_read_file(src)
    if not data:
        raise click.ClickException(f"No KEY=VALUE pairs found in {src}")

    if keys:
        wanted = {k.strip() for k in keys.split(",") if k.strip()}
        data = {k: v for k, v in data.items() if k in wanted}

    if not data:
        raise click.ClickException("No matching keys to import.")

    dest_path = _resolve_source(dest) if dest != "spl" else _SPL_CONFIG_FILE

    col_w = max(len(k) for k in data) + 2
    tag = "  (dry-run)" if dry_run else ""
    click.echo(f"\n  Importing {len(data)} key(s) from {src} → {dest_path}{tag}\n")
    click.echo(f"  {'KEY'.ljust(col_w)}  VALUE")
    click.echo(f"  {'-' * col_w}  -----")
    for k, v in data.items():
        click.echo(f"  {k.ljust(col_w)}  {v}")

    if not dry_run:
        _config_write_file(dest_path, data)
        click.echo(f"\n  Saved to {dest_path}")
    else:
        click.echo("\n  (dry-run: no files written)")
