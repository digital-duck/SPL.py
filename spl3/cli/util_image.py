"""spl3 util: image converters (img2mmd, img2text)."""

import asyncio
from pathlib import Path

import click

from spl3.cli._common import llm_options
from spl3.cli._groups import cmd_util


# ------------------------------------------------------------------ #
# spl3 img2mmd / img2text                                             #
# ------------------------------------------------------------------ #

def _resolve_output_path(
    image_path: str,
    out: str | None,
    out_dir: str | None,
    suffix: str,
    default_stem: str,
) -> "Path | None":
    """Resolve the output file path from --out / --out-dir options."""
    stem = Path(image_path).stem if not image_path.startswith("http") else default_stem
    if out:
        p = Path(out)
        if p.is_dir() or out.endswith(("/", "\\")):
            p.mkdir(parents=True, exist_ok=True)
            return p / f"{stem}{suffix}"
        p = p.with_suffix(p.suffix or suffix)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    if out_dir:
        d = Path(out_dir)
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{stem}{suffix}"
    return None


@cmd_util.command("img2mmd", short_help="Extract a Mermaid flowchart from an image.")
@click.argument("image_path")
@llm_options(default_adapter="openrouter")
@click.option("--out", "-o", default=None, metavar="FILE",
              help="Output .mmd file path (or directory).")
@click.option("--out-dir", default=None, metavar="DIR",
              help="Output directory; filename derived from image stem.")
def cmd_img2mmd(image_path, adapter, model, out, out_dir):
    """Extract Mermaid flowchart logic from an image (multimodal LLM).

    Analyzes the image and reconstructs the workflow/diagram as valid Mermaid
    code.  Handles flowcharts, architecture diagrams, pseudo-code sketches, etc.

    \b
    Default adapter: openrouter (requires OPENROUTER_API_KEY).
    Alternatives:    --adapter google  --adapter anthropic  --adapter claude_cli

    \b
    Examples:
      spl3 img2mmd workflow.png
      spl3 img2mmd screenshot.png -o output.mmd
      spl3 img2mmd diagram.jpg --out-dir ./diagrams --adapter google
    """
    from spl3.image_ops import img2mmd
    try:
        click.echo(f"Extracting Mermaid logic via {adapter}...", err=True)
        mmd = asyncio.run(img2mmd(image_path, adapter_name=adapter, model=model))
        target = _resolve_output_path(image_path, out, out_dir, ".mmd", "logic")
        if target and mmd != "(No workflow logic detected)":
            target.write_text(mmd, encoding="utf-8")
            click.echo(f"Saved to {target}")
        else:
            click.echo(mmd)
    except Exception as e:
        raise click.ClickException(str(e))


@cmd_util.command("img2text", short_help="Extract text and pseudo-code from an image.")
@click.argument("image_path")
@llm_options(default_adapter="openrouter")
@click.option("--out", "-o", default=None, metavar="FILE",
              help="Output .txt file path (or directory).")
@click.option("--out-dir", default=None, metavar="DIR",
              help="Output directory; filename derived from image stem.")
def cmd_img2text(image_path, adapter, model, out, out_dir):
    """Extract text and pseudo-code from an image (OCR via multimodal LLM).

    Preserves indentation, code structure, headings, and formatting.
    Wraps detected code in fenced code blocks with inferred language tags.

    \b
    Default adapter: openrouter (requires OPENROUTER_API_KEY).
    Alternatives:    --adapter google  --adapter anthropic  --adapter claude_cli

    \b
    Examples:
      spl3 img2text screenshot.png
      spl3 img2text pseudocode.jpg -o extracted.txt
      spl3 img2text notes.png --out-dir ./extracted --adapter google
    """
    from spl3.image_ops import img2text
    try:
        click.echo(f"Extracting text via {adapter}...", err=True)
        text = asyncio.run(img2text(image_path, adapter_name=adapter, model=model))
        target = _resolve_output_path(image_path, out, out_dir, ".txt", "extracted")
        if target and text != "(No text detected)":
            target.write_text(text, encoding="utf-8")
            click.echo(f"Saved to {target}")
        else:
            click.echo(text)
    except Exception as e:
        raise click.ClickException(str(e))
