"""spl3 compare / compare-bom: multi-tier file diff and BOM batch compare."""

import asyncio
from pathlib import Path

import click

from spl3.cli._common import _make_out_stem, llm_options
from spl3.cli.util_mermaid import _save_mmd_formats


# ------------------------------------------------------------------ #
# spl3 compare                                                        #
# ------------------------------------------------------------------ #

@click.command("compare", short_help="Multi-tier file diff with verdict synthesis.")
@click.argument("file1")
@click.argument("file2")
@click.option("--mode", "modes", multiple=True, metavar="MODE",
              help=(
                  "Comparison tier(s). Repeatable, or comma-separated: --mode llm,git-diff. "
                  "Choices: llm, git-diff, vector, bert-score, ged, vision, ast-diff, structural, rouge. "
                  "Auto-detected from file extension when omitted: "
                  ".mmd/.json→ged  .md/.spl→llm  .py/.js/.ts→git-diff  .png/.jpg→vision"
              ))
@llm_options()
@click.option("--adapter-embed", default=None, metavar="NAME",
              help="Adapter for embedding modes (vector, bert-score). Defaults to --adapter.")
@click.option("--model-embed", default=None, metavar="MODEL",
              help="Model for embedding.")
@click.option("--adapter-synthesis", default=None, metavar="NAME",
              help="Adapter for synthesis pass. Defaults to --adapter.")
@click.option("--output", "-o", default=None, metavar="FILE",
              help="Write comparison report to FILE.")
@click.option("--out-dir", default=None, metavar="DIR",
              help="Write report to DIR/{stem1}_vs_{stem2}.{ext}. Mutually exclusive with --output.")
@click.option("--format", "output_format", default="markdown", show_default=True,
              type=click.Choice(["markdown", "json", "text", "html"]),
              help="Output format. 'html' renders a 3-panel side-by-side report.")
@click.option("--focus", default="all", show_default=True,
              type=click.Choice(["all", "structure", "logic", "quality", "syntax", "spl"]),
              help="Focus for LLM semantic analysis. 'spl' uses SPL-domain-aware prompt.")
@click.option("--diff-style", default="unified", show_default=True,
              type=click.Choice(["unified", "context", "side-by-side"]),
              help="Style for git-diff output.")
@click.option("--no-color", is_flag=True, default=False,
              help="Disable ANSI color in diff output.")
@click.option("--synthesize/--no-synthesize", default=True, show_default=True,
              help="Run synthesis LLM pass to integrate all tier results into a verdict.")
@click.option("--prompt", "prompt_debug", is_flag=True, default=False,
              help="Display the LLM prompt and exit (mode=llm).")
def cmd_compare(file1, file2, modes, adapter, model, adapter_embed, model_embed,
                adapter_synthesis, output, out_dir, output_format, focus, diff_style,
                no_color, synthesize, prompt_debug):

    """Multi-tier diff: topology · semantic · syntactic · structural · character · embedding.

    Automatically picks the best default tier(s) for each file type, then
    synthesizes all tier results into a single verdict:
    EQUIVALENT | REFACTORED | DEGRADED | DIVERGED.

    \b
    Tier mapping (auto-detected defaults):
      .mmd / .json    → ged          (graph edit distance, SPL-node-aware)
      .md / .spl      → llm          (semantic intent analysis)
      .py / .js / .ts → git-diff     (character-level, upgradeable with --mode llm)
      .png / .jpg     → vision       (PIL pixel-diff; LLM vision if adapter supports it)

    \b
    Examples:
      spl3 compare orig.mmd roundtrip.mmd
      spl3 compare v1.spl v2.spl --mode llm --mode ast-diff
      spl3 compare old.py new.py --mode git-diff --mode structural
      spl3 compare a.png b.png --mode vision
      spl3 compare f1.md f2.md --mode llm --mode vector --format json
    """
    import sys

    if output and out_dir:
        raise click.UsageError("--output and --out-dir are mutually exclusive.")

    path1 = Path(file1)
    path2 = Path(file2)
    if not path1.exists():
        raise click.ClickException(f"File not found: {file1}")
    if not path2.exists():
        raise click.ClickException(f"File not found: {file2}")

    ext1 = path1.suffix.lower()

    # ── Auto-detect comparison tier(s) from file extension ──────────────────
    _EXT_DEFAULTS: dict[str, list[str]] = {
        ".mmd":  ["ged"],
        ".json": ["ged"],
        ".md":   ["llm"],
        ".spl":  ["llm"],
        ".py":   ["git-diff"],
        ".js":   ["git-diff"],
        ".ts":   ["git-diff"],
        ".go":   ["git-diff"],
        ".rs":   ["git-diff"],
        ".png":  ["vision"],
        ".jpg":  ["vision"],
        ".jpeg": ["vision"],
        ".webp": ["vision"],
        ".svg":  ["llm"],
        ".txt":  ["git-diff"],
    }
    _VALID_MODES = {"llm", "git-diff", "vector", "bert-score", "ged", "vision", "ast-diff", "structural", "rouge"}
    # Flatten comma-separated values: --mode llm,git-diff is equivalent to --mode llm --mode git-diff
    active_modes = [m.strip() for raw in modes for m in raw.split(",") if m.strip()]
    invalid = [m for m in active_modes if m not in _VALID_MODES]
    if invalid:
        raise click.UsageError(
            f"Invalid mode(s): {', '.join(invalid)}. "
            f"Choose from: {', '.join(sorted(_VALID_MODES))}"
        )
    if not active_modes:
        active_modes = _EXT_DEFAULTS.get(ext1, ["llm", "git-diff"])
        click.echo(f"Auto-selected tier(s) for {ext1 or 'unknown'}: {', '.join(active_modes)}", err=True)

    # ── --prompt debug: show LLM prompt and exit ─────────────────────────────
    if prompt_debug:
        if "llm" not in active_modes:
            raise click.UsageError("--prompt requires --mode llm (or a file type that auto-selects llm).")
        from spl3.compare.tiers.semantic import build_semantic_prompt
        content1 = path1.read_text(encoding="utf-8")
        content2 = path2.read_text(encoding="utf-8")
        click.echo("=" * 70)
        click.echo("LLM PROMPT:")
        click.echo("=" * 70)
        click.echo(build_semantic_prompt(content1, content2, path1, path2, focus))
        return

    from spl3.compare.engine import run_comparison
    from spl3.compare.report import render_report

    result_obj = asyncio.run(run_comparison(
        path1=path1,
        path2=path2,
        active_modes=active_modes,
        adapter_name=adapter,
        model=model,
        adapter_embed=adapter_embed,
        model_embed=model_embed,
        adapter_synthesis=adapter_synthesis,
        focus=focus,
        diff_style=diff_style,
        no_color=no_color,
        output_format=output_format,
        is_terminal=sys.stdout.isatty() and not output and not out_dir,
        synthesize=synthesize,
    ))

    _FMT_EXT = {"markdown": "md", "json": "json", "text": "txt", "html": "html"}

    # Resolve destination directory first so per-file artifacts can be generated
    # before the report (PNGs are embedded as base64 in the HTML comparison report)
    if out_dir:
        dest_dir = Path(out_dir)
    elif output:
        dest_dir = Path(output).parent
    else:
        dest_dir = None

    # Copy original source files into dest_dir so the output folder is self-contained
    if dest_dir is not None:
        import shutil
        dest_dir.mkdir(parents=True, exist_ok=True)
        for src in (path1, path2):
            dst = dest_dir / src.name
            if dst.resolve() != src.resolve():
                shutil.copy2(src, dst)
                click.echo(f"  Copied: {dst}")

    # For .mmd: generate per-file artifacts (MD / HTML / PNG / PDF) first so the
    # PNG bytes are available for embedding in the HTML comparison report panels
    panel_pngs: tuple = (None, None)
    if dest_dir is not None and ext1 == ".mmd":
        dest_dir.mkdir(parents=True, exist_ok=True)
        for p in (path1, path2):
            for desc in _save_mmd_formats(p, dest_dir, save_md=True, save_html=True, save_png=True, save_pdf=True):
                click.echo(f"  {desc}")
        png1 = dest_dir / f"{path1.stem}.png"
        png2 = dest_dir / f"{path2.stem}.png"
        panel_pngs = (
            png1.read_bytes() if png1.exists() else None,
            png2.read_bytes() if png2.exists() else None,
        )

    # Render the comparison report (PNG bytes embedded in HTML panels if available)
    output_content = render_report(result_obj, output_format, panel_pngs=panel_pngs)

    # Strip trailing dots from stems (guards against filenames like "vibe_output..py")
    s1 = path1.stem.rstrip(".")
    s2 = path2.stem.rstrip(".")
    stem_vs = f"{s1}_vs_{s2}-{'+'.join(active_modes)}"

    if out_dir:
        out_stem = _make_out_stem("compare", f"{s1}-vs-{s2}")
        out_path = dest_dir / f"{out_stem}.{_FMT_EXT.get(output_format, 'md')}"
        out_path.write_text(output_content, encoding="utf-8")
        click.echo(f"Comparison report written to: {out_path}")
        # Always write the HTML comparison report regardless of --format
        if output_format != "html":
            html_report = render_report(result_obj, "html", panel_pngs=panel_pngs)
            html_path = dest_dir / f"{out_stem}.html"
            html_path.write_text(html_report, encoding="utf-8")
            click.echo(f"Comparison report written to: {html_path}")
    elif output:
        out_path = Path(output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(output_content, encoding="utf-8")
        click.echo(f"Comparison report written to: {out_path}")
    else:
        click.echo(output_content)


# ------------------------------------------------------------------ #
# spl3 compare-bom                                                    #
# ------------------------------------------------------------------ #

@click.command("compare-bom", short_help="BOM/manifest batch compare of two trees, rolled up to one verdict.")
@click.argument("manifest")
@click.option("--ref", "ref_dir", default=None, metavar="DIR",
              help="Reference (gold) root dir for manifest 'file' entries.")
@click.option("--cand", "cand_dir", default=None, metavar="DIR",
              help="Candidate root dir for manifest 'file' entries.")
@click.option("--mode", "modes", multiple=True, metavar="MODE",
              help="Comparison tier(s), repeatable or comma-separated. Default: git-diff,structural.")
@llm_options()
@click.option("--adapter-synthesis", default=None, metavar="NAME",
              help="Adapter for the per-item synthesis pass (only with --synthesize).")
@click.option("--synthesize/--no-synthesize", default=False, show_default=True,
              help="LLM synthesis per item. Default off: deterministic per-item verdicts, no LLM.")
@click.option("--format", "output_format", default="markdown", show_default=True,
              type=click.Choice(["markdown", "json"]))
@click.option("--output", "-o", default=None, metavar="FILE",
              help="Write the roll-up report to FILE instead of stdout.")
def cmd_compare_bom(manifest, ref_dir, cand_dir, modes, adapter, model,
                    adapter_synthesis, synthesize, output_format, output):
    """Compare two builds of the same manifest (Bill of Materials), part-by-part.

    The MANIFEST (YAML or JSON) lists items, each with a relative ``file`` (resolved
    under --ref and --cand) or an explicit ``file1``/``file2`` pair. Every item is
    compared with the multi-tier engine and the per-item verdicts roll up to one
    manifest-level verdict (worst-case across items).

    \b
    Examples:
      spl3 compare-bom bom.yaml --ref apps/Claude/todo --cand apps/SPL/todo
      spl3 compare-bom bom.json --ref a/ --cand b/ --mode git-diff,structural,ast-diff
      spl3 compare-bom bom.yaml --ref a --cand b --synthesize --format json -o report.json
    """
    from spl3.compare.manifest import load_manifest, run_manifest, render_manifest

    mpath = Path(manifest)
    if not mpath.exists():
        raise click.ClickException(f"Manifest not found: {manifest}")
    active_modes = [m.strip() for raw in modes for m in raw.split(",") if m.strip()] or \
        ["git-diff", "structural"]
    ref = Path(ref_dir) if ref_dir else None
    cand = Path(cand_dir) if cand_dir else None

    data = load_manifest(mpath)
    report = asyncio.run(run_manifest(
        data, ref, cand, active_modes, adapter, model=model,
        synthesize=synthesize, adapter_synthesis=adapter_synthesis))
    text = render_manifest(report, output_format)
    if output:
        Path(output).write_text(text, encoding="utf-8")
        click.echo(f"Roll-up report written to: {output}")
    else:
        click.echo(text)
