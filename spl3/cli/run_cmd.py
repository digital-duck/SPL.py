"""spl3 run: execute an SPL workflow (plus the shared _run_workflow driver used by workflow resume)."""

import asyncio
from datetime import datetime

import click

from spl3.logging_config import get_logger
from spl3.cli._common import _CapturingAdapter, _SPL_LOG_DIR, _resolve_log_dir, _start_run_log, _write_run_log, llm_options

_log = get_logger("cli")


# ------------------------------------------------------------------ #
# spl run                                                             #
# ------------------------------------------------------------------ #

@click.command()
@click.argument("spl_file")
@llm_options()
@click.option("--param", "-p", multiple=True, help="key=value workflow INPUT params")
@click.option(
    "--log-prompts", default=None, metavar="DIR",
    help=(
        "Write each fully-assembled prompt to DIR/<fn>_NNN.md before it is sent "
        "to the model. Each file contains a metadata header (model, max_tokens, "
        "temperature) followed by the raw prompt body — ready to paste into "
        "Google AI Studio, HuggingFace Chat, or any other playground."
    ),
)
@click.option("--tools", "tools_module", default=None, metavar="FILE",
              help="Python module to load as CALL-able tools (e.g. tools/my_tools.py).")
@click.option("--claude-allowed-tools", "allowed_tools", default=None, metavar="TOOLS",
              help="Comma-separated tools for the claude_cli adapter (e.g. WebSearch,Bash).")
@click.option("--llm-timeout", "llm_timeout", default=None, type=int, metavar="SECONDS",
              help="Per-call timeout passed to the adapter (e.g. claude_cli's subprocess "
                   "timeout, default 600s / 900s with --claude-allowed-tools). Overrides "
                   "the adapter's built-in default for adapters that accept a 'timeout' kwarg.")
@click.option("--kernel", is_flag=True, default=False,
              help="Enable persistent IPython kernel for CALL run_python() steps.")
@click.option("--kernel-scope", default="session",
              type=click.Choice(["session", "workflow"]), show_default=True,
              help="Kernel lifecycle scope: 'session' shares state; 'workflow' re-isolates.")
@click.option("--kernel-timeout", default=60.0, type=float, show_default=True,
              help="Per-cell execution timeout in seconds.")
@click.option("--kernel-name", default="python3", show_default=True, metavar="NAME",
              help="Jupyter kernel spec to run kernel steps under (e.g. 'sagemath' "
                   "for SageMath). A non-default value implies --kernel.")
@click.option("--persistence", default="sqlite", show_default=True, metavar="BACKEND",
              type=click.Choice(["sqlite", "postgres", "dbos", "none"]),
              help="Durable execution: 'sqlite' (local, zero-setup — the default), "
                   "'postgres' (production), or 'dbos' (cloud). Checkpoints every "
                   "GENERATE/CALL step; resume a crashed run by passing the same "
                   "--workflow-id. 'none' disables it (no checkpoint writes at all).")
@click.option("--workflow-id", default=None, metavar="ID",
              help="Workflow run ID for persistence. Auto-generated UUID if omitted. "
                   "Pass the same ID to resume a crashed run from its last checkpoint.")
@click.option("--kernel-store", "kernel_store_path", default=None, metavar="PATH",
              help="Enable KernelStore: path to SQLite DB for persisting SOLVE/ASSERT "
                   "Python namespace across steps, crashes, and subprocess boundaries. "
                   "Auto-enabled at ~/.spl/workflows.db when --persistence is active.")
@click.option("--llm-max-output-tokens", "llm_max_output_tokens", default=None, type=int, metavar="N",
              help="Default max output tokens per GENERATE call (overrides built-in default of 1000).")
@click.option("--main", "main_workflow", default=None, metavar="NAME",
              help="Workflow name to use as the entry point. Overrides the implicit "
                   "selection (filename-match → last defined).")
@click.option("--log-format", default=None, type=click.Choice(["text", "jsonl", "both"]),
              help="Format of the run's log file(s) next to the markdown run report "
                   "(default text, or $DD_LOG_FORMAT): .log for people, .jsonl for tools.")
@click.option("--no-log", is_flag=True, default=False,
              help="Do not write a .log/.jsonl file (the markdown run report is still written).")
@click.pass_context
def run(ctx, spl_file, adapter, model, param, log_prompts, tools_module, allowed_tools,
        llm_timeout, kernel, kernel_scope, kernel_timeout, kernel_name, persistence, workflow_id,
        kernel_store_path, llm_max_output_tokens, main_workflow, log_format, no_log):
    """Run an orchestrator .spl workflow with workflow composition."""
    from pathlib import Path
    from spl3.registry import LocalRegistry
    from spl3._loader import load_workflows_from_file

    # Parse params: key=value pairs
    params = {}
    for p in param:
        if "=" not in p:
            raise click.BadParameter(f"Expected key=value, got: {p}")
        k, v = p.split("=", 1)
        params[k.strip()] = v.strip()

    path = Path(spl_file)
    if not path.exists():
        raise click.ClickException(f"File not found: {path}")

    hub_url = ctx.obj.get("hub")

    # A non-default kernel spec implies kernel mode; fail fast if it isn't installed.
    if kernel_name != "python3":
        kernel = True
    if kernel:
        from spl3.kernel import ensure_kernelspec, KernelSpecNotFound
        try:
            ensure_kernelspec(kernel_name)
        except KernelSpecNotFound as exc:
            raise click.ClickException(str(exc))

    # Persistence backend setup — on by default (sqlite); "none" opts out.
    persistence_backend = None
    if persistence and persistence != "none":
        import uuid as _uuid
        from spl3.persistence import get_backend
        if workflow_id is None:
            workflow_id = str(_uuid.uuid4())
            click.echo(f"[persistence] workflow-id: {workflow_id}")
        persistence_backend = get_backend(persistence)
        click.echo(f"[persistence] backend={persistence}  workflow-id={workflow_id}")
        # Auto-enable KernelStore on the same DB when --persistence is active
        # and the user hasn't already pointed --kernel-store elsewhere.
        if kernel_store_path is None:
            kernel_store_path = "~/.spl/workflows.db"

    # Build KernelStore if requested
    kernel_store = None
    if kernel_store_path:
        from spl3.kernel_store import KernelStore
        kernel_store = KernelStore(db_path=kernel_store_path)
        click.echo(f"[kernel-store] db={kernel_store_path}")

    from spl.executor import ModelOverloaded, ModelUnavailable
    try:
        asyncio.run(_run_workflow(path, adapter, model, params, hub_url, log_prompts,
                                  tools_module, allowed_tools,
                                  llm_timeout=llm_timeout,
                                  kernel=kernel, kernel_scope=kernel_scope,
                                  kernel_timeout=kernel_timeout, kernel_name=kernel_name,
                                  persistence=persistence_backend, workflow_id=workflow_id,
                                  kernel_store=kernel_store,
                                  llm_max_output_tokens=llm_max_output_tokens,
                                  main_workflow=main_workflow,
                                  log_format=log_format, no_log=no_log))
    except (ModelOverloaded, ModelUnavailable) as exc:
        if (ctx.obj or {}).get("verbose"):
            raise
        click.echo(_limit_message(exc), err=True)
        ctx.exit(EXIT_TEMPFAIL)


EXIT_TEMPFAIL = 75   # sysexits EX_TEMPFAIL: provider limit/unavailable, retry later


def _limit_message(exc) -> str:
    """One human line for a provider limit / unavailability failure."""
    kind = "usage limit reached" if type(exc).__name__ == "ModelOverloaded" else "model unavailable"
    detail = str(exc).split(": ", 1)[-1].strip()
    line = f"[spl3] LLM {kind}: {detail}"
    if getattr(exc, "reset_at", ""):
        line += f"\n[spl3] Resets: {exc.reset_at}. Re-run with the same --workflow-id to resume."
    return line + "\n[spl3] (use `spl3 -v run ...` for the full traceback)"


async def _run_workflow(path, adapter_name, model, params, hub_url, log_prompts=None,
                        tools_module=None, allowed_tools=None, llm_timeout=None,
                        kernel=False, kernel_scope="session", kernel_timeout=60.0,
                        kernel_name="python3",
                        persistence=None, workflow_id=None,
                        kernel_store=None,
                        llm_max_output_tokens=None,
                        main_workflow=None,
                        log_format=None, no_log=False):
    from spl3.registry import LocalRegistry, FederatedRegistry
    from spl3.composer import WorkflowComposer

    try:
        from spl3.executor import Executor
        from spl3.adapters import get_adapter
    except ImportError:
        raise click.ClickException("spl-llm 2.0 not installed: pip install spl-llm>=2.0.0")

    started_at = datetime.now()

    # Build registry: load all .spl files in the same directory
    local = LocalRegistry()
    local.load_dir(path.parent)
    click.echo(f"Registry: {local.list()}")

    # Optionally attach Hub registry
    registry = local
    if hub_url:
        from spl3.hub_registry import HubRegistry
        hub_reg = HubRegistry(hub_url)
        from spl3.registry import FederatedRegistry
        registry = FederatedRegistry(local, hub_reg)
        click.echo(f"Hub registry: {hub_url}")

    # Build executor and attach composer for CALL workflow_name() dispatch
    from spl3.adapters import _model_compatible
    adapter_kwargs = {"model": model} if model else {}
    if allowed_tools:
        adapter_kwargs["allowed_tools"] = [t.strip() for t in allowed_tools.split(",")]
    if llm_timeout is not None:
        adapter_kwargs["timeout"] = llm_timeout
    _inner_adapter = get_adapter(adapter_name, **adapter_kwargs)

    # Resolve the effective model: if the requested model was incompatible,
    # the adapter dropped it and uses its default — reflect that here so
    # @model in the workflow gets the adapter's actual default, not an invalid name.
    effective_model = model if (model and _model_compatible(adapter_name, model)) else (
        getattr(_inner_adapter, "default_model", None)
        or getattr(_inner_adapter, "_default_model", None)
        or model or ""
    )
    if model and effective_model != model:
        click.echo(
            f"Note: model '{model}' is not compatible with adapter '{adapter_name}' "
            f"— using '{effective_model}' instead."
        )

    # Propagate effective model into workflow @model param so USING MODEL @model picks it up.
    # Only set if the user hasn't already passed --param model=... explicitly.
    if effective_model and "model" not in params:
        params["model"] = effective_model
    capturing = _CapturingAdapter(_inner_adapter)
    executor = Executor(adapter=capturing,
                        kernel=kernel, kernel_scope=kernel_scope,
                        kernel_timeout=kernel_timeout, kernel_name=kernel_name,
                        persistence=persistence, workflow_id=workflow_id,
                        kernel_store=kernel_store)
    if llm_max_output_tokens is not None:
        executor.default_max_tokens = llm_max_output_tokens
    executor.composer = WorkflowComposer(registry, executor)
    if kernel:
        click.echo(f"IPython kernel: enabled (name={kernel_name}, scope={kernel_scope}, "
                   f"timeout={kernel_timeout}s)")
    if log_prompts:
        executor.prompt_log_dir = log_prompts
        click.echo(f"Prompt logging → {log_prompts}/")

    # Load tools module (or auto-load tools.py from .spl directory)
    if tools_module:
        from spl.tools import load_tools_module
        loaded = load_tools_module(tools_module)
        for tool_name, tool_fn in loaded.items():
            executor.register_tool(tool_name, tool_fn)
        click.echo(f"Loaded {len(loaded)} tool(s) from {tools_module}")
    else:
        auto_tools = path.parent / "tools.py"
        if auto_tools.exists():
            from spl.tools import load_tools_module
            loaded = load_tools_module(str(auto_tools))
            for tool_name, tool_fn in loaded.items():
                executor.register_tool(tool_name, tool_fn)
            click.echo(f"Auto-loaded {len(loaded)} tool(s) from {auto_tools}")

    # If kernel is enabled, re-register the kernel's run_python AFTER tool loading.
    # The stdlib registers a subprocess-based run_python globally; loading any
    # --tools module returns all global tools including that one, which would
    # override the kernel version. Re-registering here ensures the kernel wins.
    if kernel and executor._kernel is not None:
        executor._register_run_python()

    # Parse the file — needed for function registration and PROMPT fallback
    from spl.lexer import Lexer
    from spl.ast_nodes import CreateFunctionStatement, PromptStatement
    from spl3.parser import SPL3Parser
    from spl3._loader import load_definitions_from_file, load_workflows_from_file

    source = path.read_text(encoding="utf-8")
    _tokens = Lexer(source).tokenize()
    _program = SPL3Parser(_tokens).parse()

    # Register CREATE TOOL_API / CREATE FUNCTION definitions — both from this
    # file AND recursively through its IMPORTs (a shared 'tools.spl' imported
    # via IMPORT 'tools' previously registered nothing, since IMPORT only
    # loaded WORKFLOW definitions; CALLs to those tools silently fell back to
    # the LLM). load_definitions_from_file walks IMPORTs the same way
    # load_workflows_from_file does, with the importing file's own
    # declarations registered last so they win on name collisions.
    _imported_tool_apis, _imported_functions, _imported_procedures = load_definitions_from_file(path)

    for _stmt in _imported_functions:
        executor.functions.register(_stmt)
    for _stmt in _imported_procedures:
        executor.functions.register_procedure(_stmt)

    # Load promoted TOOL_API libraries from registry (~/.spl/tool_apis/)
    try:
        from spl3.tool_api_registry import load_all_into_executor
        _n_libs = load_all_into_executor(executor)
        if _n_libs:
            _log.debug("Loaded %d TOOL_API library file(s) from registry", _n_libs)
    except Exception as _exc:
        _log.warning("TOOL_API registry load failed (non-fatal): %s", _exc)

    # Inline TOOL_API blocks from the .spl file (override library tools on collision)
    from types import SimpleNamespace
    executor._load_tool_apis(SimpleNamespace(statements=_imported_tool_apis))

    stem = path.stem.replace("-", "_")
    defns = load_workflows_from_file(path)

    if defns:
        # ── SPL 3.0 WORKFLOW path ──────────────────────────────────────────
        if main_workflow:
            target = next((d for d in defns if d.name == main_workflow), None)
            if target is None:
                available = ", ".join(d.name for d in defns)
                raise click.BadParameter(
                    f"Workflow '{main_workflow}' not found in {path.name}. "
                    f"Available: {available}",
                    param_hint="--main",
                )
        else:
            target = next((d for d in defns if d.name == stem), defns[-1])
        click.echo(f"Running workflow: {target.name}({list(params)})")

        log_stem = target.name
        resolved_log_dir = _resolve_log_dir(target.ast_node, params, path.parent)
        run_log = _start_run_log(log_stem, adapter_name, resolved_log_dir, log_format, no_log)

        result = await executor.execute_workflow(target.ast_node, params=params)

        resolved_model = capturing.last_model or model or ""
        click.echo(f"\nStatus:  {result.status}")
        click.echo(f"Output:  {result.committed_value or '(no COMMIT)'}")
        click.echo(f"LLM calls: {result.total_llm_calls}  "
                   f"Latency: {result.total_latency_ms:.0f}ms")
        if result.response_workers:
            click.echo(f"Workers: {', '.join(sorted(result.response_workers))}")
        log_result = result

    else:
        # ── SPL 2.0 PROMPT fallback ────────────────────────────────────────
        prompts = [s for s in _program.statements if isinstance(s, PromptStatement)]
        if not prompts:
            raise click.ClickException(
                f"No WORKFLOW or PROMPT definitions found in {path}"
            )

        from spl.analyzer import Analyzer
        analysis = Analyzer().analyze(_program)
        spl2_results = await executor.execute_program(analysis, params=params)

        for r in spl2_results:
            click.echo(f"\nStatus:     complete")
            click.echo(f"Output:     {getattr(r, 'content', '') or '(no output)'}")
            click.echo(f"LLM calls:  1")
            click.echo(f"Latency:    {getattr(r, 'latency_ms', 0):.0f}ms")
            toks_in  = getattr(r, "input_tokens",  0)
            toks_out = getattr(r, "output_tokens", 0)
            if toks_in:
                click.echo(f"Tokens:     {toks_in} in / {toks_out} out")

        log_stem = stem
        resolved_log_dir = _SPL_LOG_DIR
        run_log = _start_run_log(log_stem, adapter_name, resolved_log_dir, log_format, no_log)
        resolved_model = capturing.last_model or model or getattr(spl2_results[0], "model", "") if spl2_results else model or ""
        log_result = spl2_results[-1] if spl2_results else None

    if log_result is not None:
        log_path = _write_run_log(
            stem=log_stem,
            adapter_name=adapter_name,
            model_name=resolved_model,
            result=log_result,
            started_at=started_at,
            log_dir=resolved_log_dir,
        )
        click.echo(f"Log:     {log_path}")
    if run_log:
        click.echo(f"Trace:   {run_log}")
