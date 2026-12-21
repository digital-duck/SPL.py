"""spl3 experiment: batch runner and reporting for ablation studies."""

from pathlib import Path
import click


# ------------------------------------------------------------------ #
# spl3 experiment                                                      #
# ------------------------------------------------------------------ #

@click.group("experiment", short_help="Batch runner and reporting for ablation studies.")
def cmd_experiment():
    """Batch experiment runner and reporting for NeurIPS-style ablation studies."""


# ── Helpers shared by run + report ────────────────────────────────────────────

def _exp_auto_alias(model: str) -> str:
    m = model.split(":")[0].split("/")[-1]
    parts = m.split("-")
    if parts[0] == "claude" and len(parts) > 1:
        return parts[1]
    if parts[0] == "gpt":
        return "".join(parts[:2])
    if parts[0] == "gemini":
        return parts[0]
    return parts[0]


def _exp_slug(recipe: str, adapter: str, model_alias: str) -> str:
    return f"{recipe}-{adapter}-{model_alias}"


def _exp_out(base: Path, step: str, slug: str, ts: str, suffix: str) -> Path:
    return base / f"{step}-{slug}-{ts}{suffix}"


def _exp_dir(base: Path, step: str, slug: str) -> Path:
    return base / f"{step}-{slug}"


def _exp_completed(base: Path, step: str, slug: str, ts: str, suffix: str) -> "Path | None":
    """Return the output path if the step is already done (any timestamp), else None."""
    # Exact-ts match first (fastest)
    exact = _exp_out(base, step, slug, ts, suffix)
    if exact.exists():
        return exact
    # Any existing file with this step+slug pattern (prior run checkpoint)
    pattern = f"{step}-{slug}-*{suffix}"
    matches = sorted(base.glob(pattern))
    return matches[-1] if matches else None


def _exp_dir_completed(base: Path, step: str, slug: str) -> "Path | None":
    d = _exp_dir(base, step, slug)
    if d.exists() and d.is_dir() and any(d.iterdir()):
        return d
    return None


# ── spl3 experiment run ────────────────────────────────────────────────────────

@cmd_experiment.command("run")
@click.option("--recipes", "-r", multiple=True, required=True, metavar="RECIPE",
              help="Recipe name(s). Repeatable. E.g. --recipes self_refine react")
@click.option("--spl-paths", multiple=True, metavar="PATH",
              help="Explicit .spl file paths matching --recipes order. "
                   "If omitted, looks for <recipe>.spl in --spl-root.")
@click.option("--spl-root", default=None, metavar="DIR",
              help="Root directory to search for <recipe>.spl files.")
@click.option("--adapters", "-a", multiple=True, required=True, metavar="ADAPTER",
              help="Adapter name(s). E.g. --adapters claude_cli openrouter")
@click.option("--models", "-m", multiple=True, required=True, metavar="MODEL",
              help="Model ID(s) matching --adapters order. E.g. --models claude-sonnet-5 google/gemini-3-flash-preview")
@click.option("--pipeline", default="S1,S2,S3,S4,S5,S6", show_default=True, metavar="STEPS",
              help="Comma-separated pipeline steps to run. E.g. S1,S2,S3,S4,S5,S6 or S1,S2,S3,S4,S5,S6,S7,S8,S9,S10")
@click.option("--judge-adapter", default="claude_cli", show_default=True,
              help="Adapter for compare (S6/S9/S10) judge steps.")
@click.option("--judge-model", default="claude-opus-4-6", show_default=True,
              help="Model for compare (S6/S9/S10) judge steps.")
@click.option("--base-dir", default="~/.vibescope/neurips", show_default=True, metavar="DIR",
              help="Output base directory.")
@click.option("--overwrite/--no-overwrite", default=False, show_default=True,
              help="Overwrite existing step outputs (skip checkpoint logic).")
@click.option("--dry-run", is_flag=True, default=False,
              help="Print commands without executing.")
def cmd_experiment_run(recipes, spl_paths, spl_root, adapters, models, pipeline,
                       judge_adapter, judge_model, base_dir, overwrite, dry_run):
    """Run a batch of NDD pipeline experiments across recipes × adapters × models.

    \b
    Each (recipe, adapter, model) combination runs the requested pipeline steps
    in sequence. Steps already completed are skipped (checkpoint/resume).

    \b
    Examples:
      spl3 experiment run \\
        --recipes self_refine react \\
        --adapters claude_cli openrouter \\
        --models claude-sonnet-5 google/gemini-3-flash-preview \\
        --pipeline S1,S2,S3,S4,S5,S6

      spl3 experiment run --recipes self_refine --adapters claude_cli \\
        --models claude-sonnet-5 --pipeline S7,S8,S9,S10 --dry-run
    """
    import subprocess
    from datetime import datetime as _dt

    if len(adapters) != len(models):
        raise click.UsageError(
            f"--adapters and --models must have the same count "
            f"(got {len(adapters)} adapters, {len(models)} models)"
        )

    steps = [s.strip() for s in pipeline.split(",") if s.strip()]
    base = Path(base_dir).expanduser()
    base.mkdir(parents=True, exist_ok=True)

    ts = _dt.now().strftime("%Y%m%d_%H%M%S")

    # Build recipe → spl path map
    recipe_spl: dict[str, Path | None] = {}
    for i, recipe in enumerate(recipes):
        if spl_paths and i < len(spl_paths):
            recipe_spl[recipe] = Path(spl_paths[i])
        elif spl_root:
            root = Path(spl_root).expanduser()
            candidates = list(root.rglob(f"{recipe}.spl")) + list(root.rglob(f"*{recipe}*.spl"))
            recipe_spl[recipe] = candidates[0] if candidates else None
        else:
            recipe_spl[recipe] = None

    total = len(recipes) * len(adapters)
    run_num = 0

    for recipe in recipes:
        spl_file = recipe_spl.get(recipe)
        for adapter, model in zip(adapters, models):
            run_num += 1
            model_alias = _exp_auto_alias(model)
            slug = _exp_slug(recipe, adapter, model_alias)
            click.echo(f"\n{'='*60}")
            click.echo(f"Run {run_num}/{total}: {recipe} / {adapter} / {model_alias}")
            click.echo(f"{'='*60}")

            # Resolve step input/output paths (updated as steps complete)
            paths: dict[str, Path] = {}

            def _resolve_input(step: str) -> str:
                """Return the best available input path for a step."""
                dep = {"S2": "S1", "S3": "S2", "S4": "S3", "S5": "S4",
                       "S6": ("S1", "S5"), "S7": "S1", "S8": "S7",
                       "S9": ("S1", "S8"), "S10": ("S6", "S9")}
                d = dep.get(step)
                if isinstance(d, tuple):
                    return tuple(str(paths.get(x, f"<{x}-missing>")) for x in d)
                return str(paths.get(d, f"<{d}-missing>")) if d else ""

            spl_arg = str(spl_file) if spl_file else f"{recipe}.spl"

            for step in steps:
                # Build the command for this step
                out_suffix = {
                    "S1": "-spec.md", "S2": ".mmd", "S3": ".spl",
                    "S5": "-spec.md", "S6": "-compare.md",
                    "S8": "-spec.md", "S9": "-compare.md", "S10": "-compare.md",
                }.get(step)
                is_dir_step = step in ("S4", "S7")

                # Checkpoint: skip if already done
                if not overwrite:
                    if is_dir_step:
                        done = _exp_dir_completed(base, step, slug)
                    else:
                        done = _exp_completed(base, step, slug, ts, out_suffix or "")
                    if done:
                        paths[step] = done
                        click.echo(f"  ✓ {step} already done → {done.name}")
                        continue

                # Build CLI command
                llm_flags = f"--adapter {adapter} --model {model}"
                judge_flags = f"--adapter {judge_adapter} --model {judge_model}"
                out_path = _exp_out(base, step, slug, ts, out_suffix or "")
                dir_path = _exp_dir(base, step, slug)

                if step == "S1":
                    cmd = (f"spl3 splc describe {spl_arg} --include-docs "
                           f"{llm_flags} -o {out_path}")
                elif step == "S2":
                    s1 = _resolve_input("S2")
                    cmd = f"spl3 text2mmd {s1} {llm_flags} -o {out_path}"
                elif step == "S3":
                    s2 = _resolve_input("S3")
                    cmd = f"spl3 mmd2spl {s2} {llm_flags} -o {out_path}"
                elif step == "S4":
                    s3 = _resolve_input("S4")
                    ow = "--overwrite" if overwrite else ""
                    cmd = (f"spl3 splc compile {s3} --lang python/pocketflow --use-llm "
                           f"{llm_flags} --out-dir {dir_path} {ow}").strip()
                elif step == "S5":
                    s4d = paths.get("S4", _exp_dir(base, "S4", slug))
                    cmd = f"spl3 splc describe {s4d}/ {llm_flags} -o {out_path}"
                elif step == "S6":
                    s1, s5 = _resolve_input("S6")
                    cmd = f"spl3 compare {s1} {s5} {judge_flags} -o {out_path}"
                elif step == "S7":
                    s1 = _resolve_input("S7")
                    cmd = f"spl3 vibe --spec {s1} {llm_flags} --out-dir {dir_path}"
                elif step == "S8":
                    s7d = paths.get("S7", _exp_dir(base, "S7", slug))
                    cmd = f"spl3 splc describe {s7d}/ {llm_flags} -o {out_path}"
                elif step == "S9":
                    s1, s8 = _resolve_input("S9")
                    cmd = f"spl3 compare {s1} {s8} {judge_flags} -o {out_path}"
                elif step == "S10":
                    s6, s9 = _resolve_input("S10")
                    cmd = f"spl3 compare {s6} {s9} {judge_flags} -o {out_path}"
                else:
                    click.echo(f"  ⚠ Unknown step {step} — skipping", err=True)
                    continue

                click.echo(f"  → {step}: {cmd}")
                if dry_run:
                    if is_dir_step:
                        paths[step] = dir_path
                    else:
                        paths[step] = out_path
                    continue

                result = subprocess.run(cmd, shell=True, text=True, cwd=str(Path.home()))
                if result.returncode != 0:
                    click.echo(f"  ✗ {step} FAILED (exit {result.returncode}) — stopping this run", err=True)
                    break

                # Record completed path
                if is_dir_step:
                    paths[step] = dir_path
                else:
                    # Find the actual output file (in case name differs slightly)
                    if out_path.exists():
                        paths[step] = out_path
                    else:
                        matches = sorted(base.glob(f"{step}-{slug}-*{out_suffix}"))
                        if matches:
                            paths[step] = matches[-1]
                        else:
                            paths[step] = out_path
                click.echo(f"  ✓ {step} done → {paths[step].name}")

    click.echo(f"\n✅ Experiment batch complete. Results in: {base}")


# ── spl3 experiment report ─────────────────────────────────────────────────────

@cmd_experiment.command("report")
@click.option("--base-dir", default="~/.vibescope/neurips", show_default=True, metavar="DIR",
              help="Directory to scan for compare results.")
@click.option("--steps", default="S6,S9,S10", show_default=True, metavar="STEPS",
              help="Comma-separated compare steps to include in the report.")
@click.option("--format", "output_format", default="markdown", show_default=True,
              type=click.Choice(["markdown", "csv", "json"]),
              help="Output format.")
@click.option("--output", "-o", default=None, metavar="FILE",
              help="Write report to FILE instead of stdout.")
def cmd_experiment_report(base_dir, steps, output_format, output):
    """Aggregate compare scores from completed experiments into a leaderboard.

    \b
    Scans --base-dir for S6/S9/S10 compare files, extracts Structure/Logic/Quality/Overall
    scores, and renders a ranked leaderboard table.

    \b
    Examples:
      spl3 experiment report
      spl3 experiment report --format csv -o leaderboard.csv
      spl3 experiment report --steps S6 --format json
    """
    import csv as _csv
    import io
    import re

    base = Path(base_dir).expanduser()
    if not base.exists():
        raise click.ClickException(f"Directory not found: {base}")

    target_steps = [s.strip() for s in steps.split(",") if s.strip()]

    # Filename: S{N}-{recipe}-{adapter}-{model_alias}-{ts}-compare.md
    FNAME_RE = re.compile(r"^(S\d+)-(.+?)-([^-]+)-([^-]+)-(\d{8}_\d{6})-compare\.md$")
    DIM_RE   = re.compile(
        r"\|\s*\*{0,2}(Structure|Logic|Quality|Overall)\*{0,2}\s*\|"
        r"\s*\*{0,2}([\d.]+)\*{0,2}\s*\|\s*\*{0,2}([\d.]+)\*{0,2}",
        re.IGNORECASE,
    )

    def _parse_scores(path: Path) -> dict:
        text = path.read_text(encoding="utf-8")
        dims: dict[str, tuple] = {}
        for m in DIM_RE.finditer(text):
            dim = m.group(1).capitalize()
            try:
                dims[dim] = (float(m.group(2)), float(m.group(3)))
            except ValueError:
                pass
        overall = dims.get("Overall")
        avg = round(sum(overall) / 2, 2) if overall else None
        return {"dims": dims, "overall_avg": avg}

    # Scan files, keep latest timestamp per (step, recipe, adapter, model_alias)
    runs: dict[tuple, dict] = {}
    for f in sorted(base.glob("S*-compare.md")):
        m = FNAME_RE.match(f.name)
        if not m:
            continue
        step, recipe, adapter, model_alias, ts = m.groups()
        if step not in target_steps:
            continue
        key = (recipe, adapter, model_alias)
        runs.setdefault(key, {})
        existing = runs[key].get(step)
        if existing is None or ts > existing["ts"]:
            runs[key][step] = {"ts": ts, "file": f, **_parse_scores(f)}

    if not runs:
        raise click.ClickException(
            f"No compare files found for steps {target_steps} in {base}\n"
            "Run the pipeline first with: spl3 experiment run ..."
        )

    def _score(run_step: dict, dim: str) -> str:
        if not run_step:
            return "—"
        pair = run_step.get("dims", {}).get(dim)
        return f"{pair[0]:.1f}/{pair[1]:.1f}" if pair else "—"

    def _overall(run_step: dict) -> float | None:
        return run_step.get("overall_avg") if run_step else None

    # Build rows
    rows = []
    for (recipe, adapter, model_alias), step_data in sorted(runs.items()):
        row: dict = {"recipe": recipe, "adapter": adapter, "model": model_alias}
        for step in target_steps:
            sd = step_data.get(step, {})
            row[f"{step}_structure"] = _score(sd, "Structure")
            row[f"{step}_logic"]     = _score(sd, "Logic")
            row[f"{step}_quality"]   = _score(sd, "Quality")
            row[f"{step}_overall"]   = f"{_overall(sd):.2f}" if _overall(sd) else "—"

        # ΔIR if both S6 and S9 available
        s6o = _overall(step_data.get("S6", {}))
        s9o = _overall(step_data.get("S9", {}))
        row["delta_ir"] = f"{s6o - s9o:+.2f}" if (s6o is not None and s9o is not None) else "—"
        row["_s6o"] = s6o
        row["_s9o"] = s9o
        row["_delta"] = (s6o - s9o) if (s6o is not None and s9o is not None) else None
        rows.append(row)

    # Sort by S6 overall desc, then ΔIR desc
    rows.sort(key=lambda r: (-(r["_s6o"] or 0), -(r["_delta"] or 0)))

    # ── Format ────────────────────────────────────────────────────────────────
    if output_format == "json":
        import json as _json
        clean = [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]
        text = _json.dumps(clean, indent=2)

    elif output_format == "csv":
        buf = io.StringIO()
        if rows:
            fieldnames = [k for k in rows[0] if not k.startswith("_")]
            writer = _csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        text = buf.getvalue()

    else:  # markdown
        # Build header
        step_cols = []
        for step in target_steps:
            step_cols += [f"{step} S", f"{step} L", f"{step} Q", f"{step} Ovr"]
        header = ["Recipe", "Adapter", "Model"] + step_cols
        if "S6" in target_steps and "S9" in target_steps:
            header.append("ΔIR")

        sep = ["---"] * len(header)
        md_rows = [header, sep]
        for r in rows:
            cells = [r["recipe"], r["adapter"], r["model"]]
            for step in target_steps:
                cells += [r[f"{step}_structure"], r[f"{step}_logic"],
                           r[f"{step}_quality"], r[f"{step}_overall"]]
            if "S6" in target_steps and "S9" in target_steps:
                cells.append(r["delta_ir"])
            md_rows.append(cells)

        # Summary
        delta_vals = [r["_delta"] for r in rows if r["_delta"] is not None]
        lines = ["# NeurIPS Experiment Leaderboard", ""]
        if delta_vals:
            avg_ir = sum(delta_vals) / len(delta_vals)
            ir_wins = sum(1 for d in delta_vals if d > 0)
            lines += [
                f"**Runs:** {len(rows)}  |  "
                f"**Avg ΔIR:** {avg_ir:+.2f}  |  "
                f"**IR wins:** {ir_wins}/{len(delta_vals)}  |  "
                f"**Max ΔIR:** {max(delta_vals):+.2f}",
                "",
            ]
        lines += [" | ".join(row) for row in md_rows]
        text = "\n".join(lines)

    if output:
        Path(output).write_text(text, encoding="utf-8")
        click.echo(f"Report written to: {output}")
    else:
        click.echo(text)
