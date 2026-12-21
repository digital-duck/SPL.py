"""spl3 tool-api: manage the CREATE TOOL_API library registry."""

import click


# ── spl3 tool-api ────────────────────────────────────────────────────────────

@click.group("tool-api", short_help="Manage the CREATE TOOL_API library registry.")
def cmd_tool_api():
    """List, promote, and remove deterministic TOOL_API libraries.

    TOOL_API libraries are .spl files stored in ~/.spl/tool_apis/.
    They are loaded automatically before each workflow execution so any
    CALL statement can dispatch to their deterministic Python functions.

    \b
    Workflow:
        spl3 tool-api promote my_recipe.spl --name finance_tools   # register
        spl3 tool-api list                                          # inspect
        spl3 tool-api remove finance_tools                          # remove
    """


@cmd_tool_api.command("list", short_help="List registered TOOL_API libraries.")
@click.option("--tools", "show_tools", is_flag=True,
              help="Show individual function signatures inside each library.")
@click.option("--stdlib", is_flag=True,
              help="Also list built-in stdlib tools (web_search, http_get, ...).")
def cmd_tool_api_list(show_tools, stdlib):
    """Show all .spl files registered in the TOOL_API library (~/.spl/tool_apis/).

    \b
    Examples:
        spl3 tool-api list                  # file-level summary
        spl3 tool-api list --tools          # show function signatures
        spl3 tool-api list --tools --stdlib # include stdlib tools too
    """
    from spl3.tool_api_registry import list_libraries, list_tools, registry_dir

    if show_tools:
        # Function-level view
        tools = list_tools(include_stdlib=stdlib)
        if not tools:
            msg = "No TOOL_API tools found"
            if not stdlib:
                msg += " in registry (use --stdlib to include built-in tools)"
            click.echo(msg)
            return

        # Group by source
        by_source: dict[str, list] = {}
        for t in tools:
            by_source.setdefault(t.source, []).append(t)

        if stdlib and "stdlib" in by_source:
            click.echo("Stdlib tools (built-in, always available):")
            for t in by_source.pop("stdlib"):
                click.echo(f"  CALL {t.spl_signature()}")
            click.echo()

        if by_source:
            click.echo(f"User library tools in {registry_dir()}:")
            for lib_name, sigs in sorted(by_source.items()):
                click.echo(f"\n  [{lib_name}.spl]")
                for t in sigs:
                    click.echo(f"    CALL {t.spl_signature()}")
        elif not stdlib:
            click.echo(f"No library tools in {registry_dir()}")
            click.echo("Use `spl3 tool-api promote <file.spl>` to add one.")
    else:
        # File-level view (original behaviour)
        libs = list_libraries()
        if not libs:
            click.echo(f"No TOOL_API libraries registered in {registry_dir()}")
            click.echo("Use `spl3 tool-api promote <file.spl>` to add one.")
            return
        click.echo(f"TOOL_API libraries in {registry_dir()}:\n")
        for lib in libs:
            click.echo(
                f"  {lib['name']:<30}  {lib['tool_count']} tool(s)  "
                f"({lib['size']:,} bytes)  {lib['path']}"
            )


@cmd_tool_api.command("promote", short_help="Add a .spl file to the TOOL_API library.")
@click.argument("spl_file", metavar="FILE")
@click.option("--name", "-n", default=None,
              help="Registry name (default: stem of FILE).")
@click.option("--force", is_flag=True,
              help="Overwrite existing library entry with the same name.")
def cmd_tool_api_promote(spl_file, name, force):
    """Promote a .spl file containing CREATE TOOL_API blocks to the shared library.

    The file is copied to ~/.spl/tool_apis/<name>.spl.
    All future `spl3 run` invocations will load these tools automatically.

    \b
    Example:
        spl3 tool-api promote cookbook/65_stock_analysis/stock_analysis.spl --name finance
        spl3 tool-api list
    """
    from pathlib import Path as _Path
    from spl3.tool_api_registry import promote, registry_dir

    src = _Path(spl_file)
    if not src.exists():
        click.echo(f"Error: file not found: {spl_file}", err=True)
        raise SystemExit(1)

    dest_name = name or src.stem
    dest = registry_dir() / f"{dest_name}.spl"
    if dest.exists() and not force:
        click.echo(
            f"Error: library '{dest_name}' already exists. "
            f"Use --force to overwrite.", err=True
        )
        raise SystemExit(1)

    try:
        dest_path = promote(src, name=dest_name)
        click.echo(f"✓  Promoted → {dest_path}")
    except ValueError as exc:
        click.echo(f"Error: {exc}", err=True)
        raise SystemExit(1)


@cmd_tool_api.command("search", short_help="Search TOOL_API functions by name or keyword.")
@click.argument("query", metavar="QUERY")
@click.option("--stdlib", is_flag=True,
              help="Also search built-in stdlib tools.")
def cmd_tool_api_search(query, stdlib):
    """Search registered TOOL_API functions whose name or parameter names
    contain QUERY (case-insensitive).

    \b
    Examples:
        spl3 tool-api search log
        spl3 tool-api search csv --stdlib
    """
    from spl3.tool_api_registry import list_tools

    q = query.lower()
    hits: list = []
    for t in list_tools(include_stdlib=stdlib):
        searchable = t.name.lower()
        for p in t.parameters:
            searchable += " " + p.name.lower()
        if q in searchable:
            hits.append(t)

    if not hits:
        click.echo(f"No tools matching '{query}'.")
        if not stdlib:
            click.echo("Tip: add --stdlib to include built-in tools.")
        return

    by_source: dict[str, list] = {}
    for t in hits:
        by_source.setdefault(t.source, []).append(t)

    click.echo(f"{len(hits)} tool(s) matching '{query}':\n")
    for src, sigs in sorted(by_source.items()):
        label = "stdlib (built-in)" if src == "stdlib" else f"{src}.spl"
        click.echo(f"  [{label}]")
        for t in sigs:
            click.echo(f"    CALL {t.spl_signature()}")
        click.echo()


@cmd_tool_api.command("remove", short_help="Remove a library from the registry.")
@click.argument("name", metavar="NAME")
def cmd_tool_api_remove(name):
    """Remove a registered TOOL_API library by its registry name (no .spl suffix).

    \b
    Example:
        spl3 tool-api remove finance
    """
    from spl3.tool_api_registry import remove
    if remove(name):
        click.echo(f"✓  Removed TOOL_API library: {name}")
    else:
        click.echo(f"Not found: no library named '{name}' in the registry.")
        raise SystemExit(1)
