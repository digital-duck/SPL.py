"""Shared plumbing for the spl3 CLI: --llm options, run-log helpers.

Imported (and re-exported) by ``spl3.cli``; kept free of any ``spl3.cli`` import
so command modules and other packages can use it without a cycle.
"""

import os
from datetime import datetime
from pathlib import Path

import click

from spl3.logging_config import setup_logging

_SPL_LOG_DIR = Path.home() / ".spl" / "logs"


# ------------------------------------------------------------------ #
# Shared --llm / --adapter / --model option decorator                 #
# ------------------------------------------------------------------ #

def _parse_llm_spec(spec: str) -> tuple[str, str | None]:
    """Parse 'ADAPTER[:MODEL]' → (adapter, model) via dd-llm. MODEL may contain '/' or ':'."""
    from dd_llm import parse_llm_spec
    try:
        return parse_llm_spec(spec)
    except ValueError as e:
        raise click.BadParameter(str(e), param_hint="--llm")


def llm_options(default_adapter: str = "ollama"):
    """Decorator adding --llm / --adapter / --model to a Click command.

    --llm ADAPTER:MODEL takes precedence over --adapter/--model.
    The decorated function receives resolved ``adapter`` and ``model`` args
    (no ``llm_spec``).
    """
    import functools

    def decorator(fn):
        # Apply click options (reverse order — Click stacks bottom-up)
        fn = click.option("--model", "-m", default=None, metavar="MODEL",
                          help="Model override.")(fn)
        fn = click.option("--adapter", default=default_adapter, show_default=True,
                          metavar="NAME", help="LLM adapter.")(fn)
        fn = click.option("--llm", "llm_spec", default=None, metavar="ADAPTER:MODEL",
                          help="LLM spec as ADAPTER:MODEL (e.g. ollama:gemma3). "
                               "Wins over --adapter/--model.")(fn)

        @functools.wraps(fn)
        def wrapper(*args, llm_spec=None, adapter=default_adapter, model=None, **kwargs):
            if llm_spec:
                adapter, model = _parse_llm_spec(llm_spec)
            return fn(*args, adapter=adapter, model=model, **kwargs)

        return wrapper
    return decorator


def _make_out_stem(alias: str, input_stem: str) -> str:
    """Return a timestamped stem: <alias>-<input_stem>-<YYYYMMDD_HHMMSS>."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{alias}-{input_stem}-{ts}"


# ---------------------------------------------------------------------------
# Run-log helpers (parity with spl-go / spl-ts)
# ---------------------------------------------------------------------------

class _CapturingAdapter:
    """Thin wrapper that records the last prompt/model sent to the LLM."""
    def __init__(self, inner):
        self._inner = inner
        self.last_prompt = ""
        self.last_model = ""

    def __getattr__(self, name):
        return getattr(self._inner, name)

    async def generate(self, prompt: str = "", model: str = "", **kwargs):
        self.last_prompt = prompt
        self.last_model = model or getattr(self._inner, "default_model", "")
        return await self._inner.generate(prompt, model=model, **kwargs)


def _resolve_log_dir(workflow_node, params: dict, spl_file_dir: Path) -> Path:
    """Return the log directory: params['log_dir'] > workflow INPUT default > ~/.spl/logs/."""
    if "log_dir" in params:
        raw = params["log_dir"]
    else:
        raw = None
        for inp in getattr(workflow_node, "inputs", []):
            if inp.name == "log_dir" and inp.default_value is not None:
                raw = getattr(inp.default_value, "value", None)
                break
    if raw:
        p = Path(raw)
        return p if p.is_absolute() else (spl_file_dir / p).resolve()
    return _SPL_LOG_DIR


def _write_run_log(
    stem: str,
    adapter_name: str,
    model_name: str,
    result,
    started_at: datetime,
    log_dir: Path | None = None,
) -> Path:
    """Write a rich markdown run log matching spl-go / spl-ts format. Returns the log path."""
    out_dir = log_dir if log_dir is not None else _SPL_LOG_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    ts_file  = started_at.strftime("%Y%m%d-%H%M%S")
    ts_human = started_at.strftime("%Y-%m-%d %H:%M:%S")

    model_slug = model_name.replace(":", "-").replace(" ", "_") if model_name else ""
    filename = (f"{stem}-{adapter_name}-{model_slug}-{ts_file}.md" if model_slug
                else f"{stem}-{adapter_name}-{ts_file}.md")
    log_path = out_dir / filename

    # Support both WorkflowResult (spl3) and SPLResult / GenerationResult (spl2)
    in_tok  = (getattr(result, "total_input_tokens",  None)
               or getattr(result, "input_tokens",  0) or 0)
    out_tok = (getattr(result, "total_output_tokens", None)
               or getattr(result, "output_tokens", 0) or 0)
    latency = (getattr(result, "total_latency_ms",    None)
               or getattr(result, "latency_ms",    0) or 0)
    output  = (getattr(result, "committed_value", None)
               or getattr(result, "content", "") or "")

    lines = [
        f"# SPL Run: {stem}",
        "",
        f"- **Adapter:** {adapter_name}",
        f"- **Model:** {model_name}",
        f"- **Tokens:** {in_tok} in / {out_tok} out",
        f"- **Latency:** {latency:.0f}ms",
        f"- **Timestamp:** {ts_human}",
    ]

    lines += ["", "## Output", "", "```output", output.rstrip(), "```"]

    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return log_path


def _start_run_log(stem: str, adapter_name: str, log_dir: Path, log_format: str | None,
                   no_log: bool) -> Path | None:
    """Write this run's log (text and/or JSONL, via dd-logging) beside the markdown run report."""
    if no_log:
        return None
    return setup_logging(stem, adapter=adapter_name, log_dir=log_dir,
                         log_format=log_format or os.environ.get("DD_LOG_FORMAT") or "text",
                         console=True)


def _resolve_llm(llm_specs: tuple[str, ...], adapter: str, model: str | None):
    """Resolve (adapter_name, model) pairs from --llm or --adapter/--model fallback.

    --llm takes precedence; --adapter/--model are the legacy fallback.
    Each --llm value is ADAPTER:MODEL-ID where MODEL-ID may contain '/'.
    """
    if llm_specs:
        pairs = []
        for spec in llm_specs:
            pairs.append(_parse_llm_spec(spec))
        return pairs
    return [(adapter, model or None)]


def _extract_spec_intro(text: str, llm=None, model=None) -> str:
    """Extract the workflow-relevant intro from a spec file.

    Tries two naming conventions in order:
      1. Named sections: '## Summary' and/or '### 1. Purpose'
      2. Numbered sections: '## 0. ...' through end of '## 1. ...'
    If neither is found, falls back to LLM summarization (when llm is
    provided) or the first 1000 chars (when no llm is available).
    """
    import re

    def _extract_block(pattern: str, src: str) -> str | None:
        """Return the heading block matching pattern up to the next same-or-higher heading."""
        lines = src.splitlines(keepends=True)
        heading_re = re.compile(pattern, re.IGNORECASE)
        level = len(re.match(r"^(#+)", pattern.lstrip("^")).group(1))
        stop_re = re.compile(r"^#{1," + str(level) + r"}\s", re.MULTILINE)
        start = None
        for i, line in enumerate(lines):
            if heading_re.match(line.rstrip()):
                start = i
                break
        if start is None:
            return None
        for i, line in enumerate(lines[start + 1:], start + 1):
            if stop_re.match(line):
                return "".join(lines[start:i]).strip()
        return "".join(lines[start:]).strip()

    # Convention 1: named sections (## Summary, ### 1. Purpose)
    named_patterns = [r"^##\s+Summary\b", r"^###\s+1\.\s+Purpose\b"]
    named_blocks = [b for p in named_patterns if (b := _extract_block(p, text))]
    if named_blocks:
        return "\n\n".join(named_blocks)

    # Convention 2: numbered sections (## 0. ... ## 1. ...)
    sec0 = re.search(r'^#{1,6}\s+0[.\s]', text, re.MULTILINE)
    if sec0:
        sec2 = re.search(r'^#{1,6}\s+2[.\s]', text, re.MULTILINE)
        end = sec2.start() if sec2 else len(text)
        return text[sec0.start():end].strip()

    # Fallback: LLM summarization or first 1000 chars
    if llm is not None:
        import asyncio as _asyncio
        summary_prompt = (
            "Read the following document and write a concise (3–6 sentence) "
            "workflow description suitable for code generation. "
            "Focus on the steps, decisions, and data flow. Output ONLY the description.\n\n"
            f"{text}"
        )
        result = _asyncio.run(llm.generate(summary_prompt, **({"model": model} if model else {})))
        return result if isinstance(result, str) else getattr(result, "content", str(result))

    return text[:1000].strip()
