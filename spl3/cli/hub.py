"""spl3 hub: Hub registry, peering, and durable workflow management."""

import asyncio

import click

from spl3.cli._common import llm_options
from spl3.cli.run_cmd import _run_workflow


# ------------------------------------------------------------------ #
# spl3 hub — Hub registry, peering, and workflow management          #
# ------------------------------------------------------------------ #

@click.group("hub", short_help="Hub registry, peering, and workflow management.")
def cmd_hub():
    """Manage the Momagrid Hub: registry, peering, and durable workflow runs."""


# ------------------------------------------------------------------ #
# spl workflow — durable run management                               #
# ------------------------------------------------------------------ #

@click.group()
def workflow():
    """Manage durable workflow runs (persistence required)."""


def _workflow_backend(backend_name: str, **kwargs):
    """Load a persistence backend or raise a helpful error."""
    try:
        from spl3.persistence import get_backend
        return get_backend(backend_name, **kwargs)
    except Exception as exc:
        raise click.ClickException(str(exc))


@workflow.command("list")
@click.option("--backend", default="sqlite", type=click.Choice(["sqlite", "postgres", "dbos"]),
              help="Persistence backend to query.")
@click.option("--status", "filter_status", default=None,
              help="Filter by status: running, complete, error.")
def workflow_list(backend, filter_status):
    """List all durable workflow runs."""
    import sqlite3, json
    from pathlib import Path

    if backend != "sqlite":
        raise click.ClickException(
            "workflow list currently supports 'sqlite' only. "
            "For postgres/dbos, query the workflows table directly."
        )
    db = Path("~/.spl/workflows.db").expanduser()
    if not db.exists():
        click.echo("No workflow database found. Run a workflow with --persistence sqlite first.")
        return
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    sql = "SELECT workflow_id, workflow_name, status, created_at, updated_at FROM workflows"
    args = []
    if filter_status:
        sql += " WHERE status = ?"
        args.append(filter_status)
    sql += " ORDER BY created_at DESC"
    rows = conn.execute(sql, args).fetchall()
    conn.close()
    if not rows:
        click.echo("No workflow runs found.")
        return
    click.echo(f"{'ID':<38}  {'NAME':<30}  {'STATUS':<10}  UPDATED")
    click.echo("-" * 90)
    for r in rows:
        import datetime
        ts = datetime.datetime.fromtimestamp(r["updated_at"]).strftime("%Y-%m-%d %H:%M:%S")
        click.echo(f"{r['workflow_id']:<38}  {r['workflow_name']:<30}  {r['status']:<10}  {ts}")


@workflow.command("status")
@click.option("--workflow-id", required=True, help="Workflow run ID.")
@click.option("--backend", default="sqlite", type=click.Choice(["sqlite", "postgres", "dbos"]))
def workflow_status(workflow_id, backend):
    """Show completed steps and current state for a workflow run."""
    import sqlite3
    from pathlib import Path

    if backend != "sqlite":
        raise click.ClickException("workflow status currently supports 'sqlite' only.")
    db = Path("~/.spl/workflows.db").expanduser()
    if not db.exists():
        raise click.ClickException("No workflow database found.")
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    wf = conn.execute(
        "SELECT * FROM workflows WHERE workflow_id = ?", (workflow_id,)
    ).fetchone()
    if not wf:
        raise click.ClickException(f"No run found with ID: {workflow_id}")

    click.echo(f"\nWorkflow : {wf['workflow_name']}  ({workflow_id})")
    click.echo(f"Status   : {wf['status']}")
    if wf["result"]:
        click.echo(f"Result   : {wf['result'][:200]}")

    steps = conn.execute(
        "SELECT step_idx, step_name, completed_at FROM steps"
        " WHERE workflow_id = ? ORDER BY step_idx",
        (workflow_id,),
    ).fetchall()
    conn.close()
    if steps:
        click.echo(f"\nCompleted steps ({len(steps)}):")
        for s in steps:
            import datetime
            ts = datetime.datetime.fromtimestamp(s["completed_at"]).strftime("%H:%M:%S")
            click.echo(f"  [{s['step_idx']:3d}] {s['step_name']:<50}  {ts}")
    else:
        click.echo("\nNo steps completed yet.")


@workflow.command("send-event")
@click.option("--workflow-id", required=True, help="Target workflow run ID.")
@click.option("--key", required=True, help="Event key (must match wait_for_approval key).")
@click.option("--value", required=True, help="Event value (e.g. 'approved' or 'rejected').")
@click.option("--backend", default="sqlite", type=click.Choice(["sqlite", "postgres", "dbos"]))
def workflow_send_event(workflow_id, key, value, backend):
    """Send a HITL event to a waiting workflow (unblocks wait_for_approval)."""
    async def _send():
        b = _workflow_backend(backend)
        await b.send_event(workflow_id, key, value)
        click.echo(f"Event sent: workflow={workflow_id}  key={key}  value={value}")

    asyncio.run(_send())


@workflow.command("resume")
@click.argument("spl_file")
@click.option("--workflow-id", required=True, help="Run ID to resume from its last checkpoint.")
@llm_options()
@click.option("--backend", default="sqlite", type=click.Choice(["sqlite", "postgres", "dbos"]),
              help="Persistence backend.")
@click.pass_context
def workflow_resume(ctx, spl_file, workflow_id, adapter, model, backend):
    """Resume a crashed or interrupted workflow from its last checkpoint.

    Equivalent to:
        spl3 run FILE --persistence BACKEND --workflow-id ID
    """
    from pathlib import Path
    from spl3.persistence import get_backend
    path = Path(spl_file)
    if not path.exists():
        raise click.ClickException(f"File not found: {path}")

    # Load saved params from DB to avoid re-specifying them
    persistence_backend = get_backend(backend)
    click.echo(f"[resume] workflow-id={workflow_id}  backend={backend}")
    asyncio.run(_run_workflow(path, adapter, model, {}, ctx.obj.get("hub"),
                              persistence=persistence_backend, workflow_id=workflow_id))


# ------------------------------------------------------------------ #
# spl registry                                                        #
# ------------------------------------------------------------------ #

@click.group()
def registry():
    """Manage the workflow registry."""


@registry.command("list")
@click.pass_context
def registry_list(ctx):
    """List all registered workflows."""
    hub_url = ctx.obj.get("hub")
    if hub_url:
        from spl3.hub_registry import HubRegistry
        reg = HubRegistry(hub_url)
        workflows = reg.list()
        click.echo(f"Hub {hub_url}: {len(workflows)} workflow(s)")
        for wf in workflows:
            click.echo(f"  {wf}")
    else:
        click.echo("No --hub specified. Use --hub <url> to query Hub registry.")


@click.command()
@click.argument("path")
@click.pass_context
def register(ctx, path):
    """Register workflows from a .spl file or directory into the Hub."""
    from pathlib import Path
    from spl3.registry import LocalRegistry

    hub_url = ctx.obj.get("hub")
    if not hub_url:
        raise click.ClickException("--hub <url> required for spl register")

    local = LocalRegistry()
    p = Path(path)
    if p.is_dir():
        count = local.load_dir(p)
    else:
        count = local.load_file(p)

    from spl3.hub_registry import HubRegistry
    hub_reg = HubRegistry(hub_url)

    # Push each workflow definition to the Hub
    from spl3.registry import WorkflowDefinition
    registered = 0
    for name in local.list():
        defn: WorkflowDefinition = local.get(name)
        try:
            hub_reg.register(defn.name, defn.source_text)
            click.echo(f"  Registered: {name}")
            registered += 1
        except Exception as e:
            click.echo(f"  Failed {name}: {e}", err=True)

    click.echo(f"\nRegistered {registered}/{count} workflow(s) on {hub_url}")


# ------------------------------------------------------------------ #
# spl peers                                                           #
# ------------------------------------------------------------------ #

@click.group()
def peers():
    """Manage Hub-to-Hub peering."""


@peers.command("list")
@click.pass_context
def peers_list(ctx):
    """List peer Hubs."""
    hub_url = ctx.obj.get("hub")
    if not hub_url:
        raise click.ClickException("--hub <url> required")
    import httpx
    try:
        resp = httpx.get(f"{hub_url}/peer/list", timeout=10)
        resp.raise_for_status()
        data = resp.json()
        for peer in data.get("peers", []):
            click.echo(f"  {peer['url']}  tier={peer.get('tier','?')}  "
                       f"workflows={len(peer.get('workflows',[]))}")
    except Exception as e:
        raise click.ClickException(str(e))


@peers.command("add")
@click.argument("peer_url")
@click.pass_context
def peers_add(ctx, peer_url):
    """Add a peer Hub (peering handshake)."""
    hub_url = ctx.obj.get("hub")
    if not hub_url:
        raise click.ClickException("--hub <url> required")
    import httpx
    try:
        resp = httpx.post(
            f"{hub_url}/peer/add",
            json={"peer_url": peer_url},
            timeout=15,
        )
        resp.raise_for_status()
        click.echo(f"Peering established: {hub_url} <-> {peer_url}")
    except Exception as e:
        raise click.ClickException(str(e))


cmd_hub.add_command(workflow)
cmd_hub.add_command(registry)
cmd_hub.add_command(register)
cmd_hub.add_command(peers)
