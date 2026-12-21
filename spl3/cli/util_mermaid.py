"""spl3 util: Mermaid converters (text2mmd, spl2mmd, mmd2spl, mmd2img) and shared mermaid helpers."""

import asyncio
from pathlib import Path

import click

from spl3.cli._common import _extract_spec_intro, _make_out_stem, llm_options
from spl3.cli._groups import cmd_util
from spl3.cli._spl_format import _rewrite_for_loops, format_spl


# ------------------------------------------------------------------ #
# Mermaid Syntax Post-Processor                                        #
# ------------------------------------------------------------------ #

def _join_multiline_quoted(text: str) -> str:
    """Replace actual newlines inside double-quoted strings with <br/>.

    Handles both node labels  ["line1\nline2"]  and
    edge labels               |"line1\nline2"|
    """
    result = []
    in_quote = False
    for ch in text:
        if ch == '"':
            in_quote = not in_quote
            result.append(ch)
        elif ch == '\n' and in_quote:
            result.append('<br/>')
        else:
            result.append(ch)
    return ''.join(result)


def fix_mermaid_syntax(mermaid_text, style="flowchart"):
    """
    Rule-based post-processor to fix common LLM Mermaid syntax errors.

    Handles:
    - Actual newlines inside quoted labels/edge-labels  →  <br/>
    - Wrong bare arrow ->  →  -->
    - Unicode → inside labels  →  plain ->
    - Literal \\n inside unquoted node labels  →  quoted label with <br/>
    - Dotted edge with quoted label  -. "text" .-->  →  -.->|text|
    - Malformed dotted arrows  -.-->  -.--->  →  -.->
    - Unquoted node labels containing colons  [label: text]  →  ["label: text"]
    - Edge targeting a subgraph name  A --> SG  →  A --> first_node_inside_SG
    - Missing diagram declaration
    - Diagram declaration (flowchart/graph) kept at column 0 (no indent)
    """
    import re

    # Pre-pass: fix actual newlines inside quoted strings before line-splitting
    mermaid_text = _join_multiline_quoted(mermaid_text)

    # Strip trivial "RETURN default" edge labels — implicit linear advance, not a branch
    mermaid_text = re.sub(r'\|"RETURN default"\|', '', mermaid_text)
    mermaid_text = re.sub(r'\|RETURN default\|', '', mermaid_text)

    lines = mermaid_text.strip().split('\n')

    # ── Pass 1: collect subgraph names → first node inside each ──────────────
    subgraph_first_node: dict[str, str] = {}
    current_sg: str | None = None
    sg_depth = 0

    for raw in lines:
        s = raw.strip()
        m_sg = re.match(r'^subgraph\s+(\w+)', s)
        if m_sg:
            sg_id = m_sg.group(1)
            subgraph_first_node[sg_id] = ""   # placeholder
            current_sg = sg_id
            sg_depth += 1
            continue
        if s == "end":
            sg_depth = max(0, sg_depth - 1)
            if sg_depth == 0:
                current_sg = None
            continue
        # First node/edge line inside a subgraph → record the leading node ID
        if current_sg and not subgraph_first_node[current_sg] and s and not s.startswith(('%%', 'direction')):
            m_node = re.match(r'^(\w+)', s)
            if m_node:
                subgraph_first_node[current_sg] = m_node.group(1)

    # ── Pass 2: line-by-line fixes ────────────────────────────────────────────
    fixed_lines = []

    has_declaration = any(
        l.strip().startswith(('flowchart', 'graph', 'sequenceDiagram'))
        for l in lines
    )
    if not has_declaration:
        fixed_lines.append(f"{style} TD")

    def _fix_label_newlines(m):
        bracket, content, close = m.group(1), m.group(2), m.group(3)
        if r'\n' in content:
            content = content.replace(r'\n', '<br/>')
            if not (content.startswith('"') and content.endswith('"')):
                content = f'"{content}"'
        return f'{bracket}{content}{close}'

    for line in lines:
        line = line.strip()
        if not line:
            continue

        # Diagram declaration: must be at column 0, no indent
        if line.startswith(('flowchart', 'graph', 'sequenceDiagram')):
            fixed_lines.append(line)
            continue

        # Other structural keywords: indent once
        if line.startswith(('subgraph', 'end', 'direction')):
            fixed_lines.append("    " + line if not line.startswith('    ') else line)
            continue

        # Fix malformed dotted arrows: -.-> variants with extra dashes
        # e.g. -.-->, -.--> all normalise to -.->
        line = re.sub(r'-\.(-*>)', '-.->',  line)

        # Fix dotted edge with quoted label:  -. "text" .-->  →  -.->|text|
        line = re.sub(r'-\.\s+"([^"]+)"\s+\.-->', r'-.->|\1|', line)
        line = re.sub(r'-\.\s+\'([^\']+)\'\s+\.-->', r'-.->|\1|', line)

        # Simplify non-standard cylindrical/database shape [("text")] → ["text"]
        # Mermaid cylindrical shape is [(text)] not [("text")]
        line = re.sub(r'\[\("([^"]+)"\)\]', r'["\1"]', line)
        line = re.sub(r"\[\('([^']+)'\)\]", r"['\1']", line)

        # Fix bare -> arrow (not part of --> or -.->)
        # Lookbehind excludes . so that -.-> (dotted arrow) is not corrupted
        line = re.sub(r'(?<![=\-!.])->(?!>)', '-->', line)

        # Replace Unicode → inside labels
        line = line.replace('→', '->')

        # Fix \n inside unquoted square-bracket and curly-brace labels
        line = re.sub(r'(\[)([^\]]+?)(\])', _fix_label_newlines, line)
        line = re.sub(r'(\{)([^}]+?)(\})', _fix_label_newlines, line)

        # Auto-quote unquoted node labels that contain a colon (colon breaks Mermaid parser)
        # Matches:  NodeId[label: with colon]  →  NodeId["label: with colon"]
        def _quote_colon_label(m):
            bracket, content, close = m.group(1), m.group(2), m.group(3)
            if ':' in content and not (content.startswith('"') or content.startswith("'")):
                content = f'"{content}"'
            return f'{bracket}{content}{close}'
        line = re.sub(r'(\[)([^\]"\']+:[^\]]+)(\])', _quote_colon_label, line)

        # Redirect edges that target a subgraph name to its first interior node
        # Handles:  A --> SG,  A -->|label| SG,  A -.-> SG
        for sg_name, first_node in subgraph_first_node.items():
            if not first_node:
                continue
            # Edge with label:  -->|...|  SG_NAME  or  -.->|...| SG_NAME
            line = re.sub(
                r'(\|[^|]*\|)\s+' + re.escape(sg_name) + r'\b',
                r'\1 ' + first_node, line
            )
            # Plain edge ending in SG_NAME (word boundary, not inside a label)
            line = re.sub(
                r'(--?>|-.->)\s+' + re.escape(sg_name) + r'\b',
                r'\1 ' + first_node, line
            )

        # Indent
        if not line.startswith('    '):
            line = "    " + line

        fixed_lines.append(line)

    return '\n'.join(fixed_lines)


def fix_node_syntax(text, node_map, node_id_counter):
    """Fix individual node syntax"""
    import re

    text = text.strip()
    if not text:
        return text

    # Already properly formatted node: A[Label] or A{{Label}}
    if re.match(r'^[A-Z]\[.*\]$', text) or re.match(r'^[A-Z]\{\{.*\}\}$', text):
        return text

    # Decision node with proper ID but wrong braces: A{Label}
    decision_match = re.match(r'^([A-Z])\{([^}]+)\}$', text)
    if decision_match:
        node_id, label = decision_match.groups()
        return f"{node_id}{{{{{label}}}}}"

    # Node with proper ID: A[Label]
    node_match = re.match(r'^([A-Z])\[([^\]]+)\]$', text)
    if node_match:
        return text  # Already correct

    # Unbracketed text - need to assign ID and format
    if text not in node_map:
        node_id = chr(node_id_counter[0])
        node_map[text] = node_id
        node_id_counter[0] += 1
    else:
        node_id = node_map[text]

    # Determine if it should be a decision node (contains question words or ends with ?)
    if any(word in text.lower() for word in ['check', 'verify', 'validate', '?', 'ok', 'pass', 'fail', 'approved', 'decision']):
        return f"{node_id}{{{{{text}}}}}"
    else:
        return f"{node_id}[{text}]"


# ------------------------------------------------------------------ #
# Mermaid rendering helpers (shared by text2mmd and compare)          #
# ------------------------------------------------------------------ #

def _mmd_single_html(mmd_text: str, title: str) -> str:
    """Standalone HTML page that renders one mermaid diagram."""
    return f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="UTF-8">
  <title>{title}</title>
  <script src="https://cdn.jsdelivr.net/npm/mermaid/dist/mermaid.min.js"></script>
  <style>
    body{{font-family:Arial,sans-serif;margin:20px;background:#f5f5f5}}
    .container{{max-width:1400px;margin:0 auto;background:white;padding:20px;border-radius:8px;box-shadow:0 2px 10px rgba(0,0,0,.1)}}
    .mermaid{{text-align:center;margin:20px 0}}
    pre{{background:#f8f9fa;border:1px solid #e9ecef;border-radius:4px;padding:15px;font-family:monospace;white-space:pre-wrap}}
  </style>
</head>
<body>
  <div class="container">
    <h2>{title}</h2>
    <div class="mermaid">{mmd_text}</div>
    <details style="margin-top:20px"><summary style="cursor:pointer;color:#57606a">Source</summary>
      <pre>{mmd_text}</pre></details>
  </div>
  <script>mermaid.initialize({{startOnLoad:true,theme:'default',securityLevel:'loose',errorLevel:'warn'}});</script>
</body>
</html>"""


def _save_mmd_formats(
    mmd_path: "Path",
    out_dir: "Path",
    *,
    save_html: bool = True,
    save_png: bool = True,
    save_md: bool = False,
    save_pdf: bool = False,
) -> list[str]:
    """Save a .mmd file as HTML / PNG / MD / PDF. Returns saved-file descriptions."""
    import shutil, subprocess
    saved: list[str] = []
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = mmd_path.stem
    mmd_text = mmd_path.read_text(encoding="utf-8")

    if save_md:
        md_path = out_dir / f"{stem}.md"
        md_path.write_text(f"# {stem}\n\n```mermaid\n{mmd_text}\n```\n", encoding="utf-8")
        saved.append(f"MD: {md_path}")

    if save_html:
        html_path = out_dir / f"{stem}.html"
        html_path.write_text(_mmd_single_html(mmd_text, stem), encoding="utf-8")
        saved.append(f"HTML: {html_path}")

    # PNG and PDF both go through mmdc (supports -o *.png and -o *.pdf natively)
    if save_png or save_pdf:
        import json, tempfile
        mmdc = shutil.which("mmdc")
        mmdc_base = [mmdc] if mmdc else ["npx", "--yes", "@mermaid-js/mermaid-cli"]

        # Puppeteer needs --no-sandbox on Linux systems with restricted user namespaces
        puppet_cfg = Path(tempfile.mktemp(suffix=".json"))
        puppet_cfg.write_text(json.dumps({"args": ["--no-sandbox"]}))
        try:
            for ext, flag in (("png", save_png), ("pdf", save_pdf)):
                if not flag:
                    continue
                out_path = out_dir / f"{stem}.{ext}"
                args = mmdc_base + ["-i", str(mmd_path), "-o", str(out_path), "-p", str(puppet_cfg)]
                try:
                    r = subprocess.run(args, capture_output=True, timeout=60)
                    if r.returncode == 0:
                        saved.append(f"{ext.upper()}: {out_path}")
                    else:
                        click.echo(f"Warning: mmdc failed for {mmd_path.name} → .{ext}", err=True)
                except Exception as exc:
                    click.echo(f"Warning: {ext.upper()} render error — {exc}", err=True)
        finally:
            puppet_cfg.unlink(missing_ok=True)

    return saved


# ------------------------------------------------------------------ #
# spl3 text2mmd                                                       #
# ------------------------------------------------------------------ #

def _extract_mmd_sections(text: str, llm, model) -> str:
    """Delegate to _extract_spec_intro for consistent section extraction across commands."""
    return _extract_spec_intro(text, llm=llm, model=model)


@cmd_util.command("text2mmd", short_help="Generate a Mermaid flowchart from natural language.")
@click.argument("description", required=False, default=None)
@click.option("--description", "-d", "description_opt", default=None, metavar="TEXT_OR_FILE",
              help="Natural language workflow description or file path.")
@llm_options()
@click.option("--style", default="flowchart", show_default=True,
              type=click.Choice(["flowchart", "graph", "sequence"]),
              help="Mermaid diagram style.")
@click.option("--output", "-o", default=None, metavar="FILE",
              help="Write generated Mermaid to FILE.")
@click.option("--validate/--no-validate", default=True, show_default=True,
              help="Validate generated Mermaid syntax.")
@click.option("--preview", is_flag=True, default=True,
              help="Open diagram in browser preview.")
@click.option("--save-markdown", "--save-md", is_flag=True, default=True,
              help="Save as .md file with mermaid code blocks (VS Code compatible).")
@click.option("--save-html", is_flag=True, default=True,
              help="Save as .html file for browser viewing.")
@click.option("--save-png", is_flag=True, default=True,
              help="Save as .png image file using headless browser.")
@click.option("--out-dir", default=None, metavar="DIR",
              help="Output directory (default: $HOME/.spl/mermaid).")
@click.option("--no-defaults", is_flag=True, default=False,
              help="Disable default --save-html, --save-markdown, --preview.")
@click.option("--prompt", "prompt_debug", is_flag=True, default=False,
              help="Display the LLM prompt and exit.")
def cmd_text2mmd(description, description_opt, adapter, model, style, output, validate, preview, save_markdown, save_html, save_png, out_dir, no_defaults, prompt_debug):
    """Generate Mermaid flowchart from natural language workflow description.

    This creates a visual representation of the workflow that can be reviewed
    and edited before converting to SPL code.

    \b
    Examples:
      spl3 text2mmd "build a review agent that refines text until quality > 0.8"
      spl3 text2mmd --description "research workflow" -o research.mmd
      spl3 text2mmd "parallel code review" --style flowchart --preview
    """
    import re as _re
    import sys
    import os
    from pathlib import Path

    try:
        from spl3.adapters import get_adapter
    except ImportError:
        raise click.ClickException("spl adapters not available")

    # Handle --no-defaults flag
    if no_defaults:
        save_html = False
        save_markdown = False
        save_png = False
        preview = False

    # Setup output directory
    if out_dir is None:
        out_dir = Path.home() / ".spl" / "mermaid"
    else:
        out_dir = Path(out_dir)

    # Create output directory if it doesn't exist
    out_dir.mkdir(parents=True, exist_ok=True)

    # Setup default output file if not provided
    if output is None:
        from datetime import datetime
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output = out_dir / f"workflow_{timestamp}.mmd"
    else:
        # If output provided, use it but place in out_dir if it's just a filename
        output_path = Path(output)
        if not output_path.is_absolute() and output_path.parent == Path('.'):
            output = out_dir / output_path
        else:
            output = output_path

    # --description option takes precedence over positional arg
    raw = description_opt or description
    if not raw:
        raise click.ClickException("DESCRIPTION is required (positional arg or --description)")

    # Generate Mermaid diagram
    llm = get_adapter(adapter, **({"model": model} if model else {}))

    # Check if it's a file path
    if Path(raw).exists():
        full_text = Path(raw).read_text(encoding="utf-8")
        desc_text = _extract_mmd_sections(full_text, llm, model)
    else:
        desc_text = raw

    prompt = f"""Create a valid Mermaid {style} diagram from this workflow description.

Workflow Description:
{desc_text}

MANDATORY SYNTAX RULES:
1. Every node must have an ID and a label: A[Label Text]
2. Decision/branch node: use SINGLE braces — C{{Decision?}}  (renders as a diamond)
3. Connections: A --> B  or  A -->|edge label| B  (always two dashes, never ->)
4. Multi-word labels: keep them short. If you need a line break, use a QUOTED label with <br/>:
   A["First line<br/>Second line"]
5. Do NOT use \\n inside labels — it renders as a literal backslash-n.
6. Do NOT use Unicode arrows (→) or other Unicode operators inside labels.
7. Subgraphs: connect edges to the FIRST NODE inside the subgraph, not to the subgraph name.
   CORRECT:  A --> B  (where B is the first node inside subgraph SG)
   WRONG:    A --> SG  (subgraph name as edge target)
8. Start with: {style} TD

CORRECT Examples:
- Process node:   A[Start],  B[Process Data],  C["Embed<br/>Documents"]
- Decision node:  D{{Quality OK?}},  E{{Approved?}}
- Connections:    A --> B,  C -->|Yes| D,  C -->|No| E

WRONG Examples (DO NOT USE):
- A[foo\\nbar]       ❌  (\\n in label — use <br/> inside quotes instead)
- A[foo → bar]      ❌  (Unicode arrow in label)
- A --> SubgraphID  ❌  (edge to subgraph name — target the first node inside)
- A[Start] -> B     ❌  (use --> not ->)

Generate ONLY the diagram code. No explanations. Follow the format exactly:

```mermaid
{style} TD
    A([Start]) --> B[Process Request]
    B --> C{{Quality Check?}}
    C -->|Pass| D[Approve]
    C -->|Fail| E[Reject]
    D --> F([End])
    E --> F
```"""

    if prompt_debug:
        click.echo("=" * 70)
        click.echo("LLM PROMPT:")
        click.echo("=" * 70)
        click.echo(prompt)
        return

    result = asyncio.run(llm.generate(prompt, **({"model": model} if model else {})))
    mermaid_text = result if isinstance(result, str) else getattr(result, "content", str(result))

    # Extract mermaid code from markdown if present
    if "```mermaid" in mermaid_text:
        mermaid_match = _re.search(r"```mermaid\s*\n(.*?)\n```", mermaid_text, _re.DOTALL)
        if mermaid_match:
            mermaid_text = mermaid_match.group(1).strip()

    # Apply rule-based post-processing to fix common LLM syntax errors
    mermaid_text = fix_mermaid_syntax(mermaid_text, style)

    # Validation: check for known bad patterns that survive post-processing
    if validate:
        validation_errors = []

        if not any(kw in mermaid_text for kw in ["flowchart", "graph", "sequenceDiagram"]):
            validation_errors.append("Missing diagram type declaration (flowchart/graph/sequenceDiagram)")

        for i, line in enumerate(mermaid_text.split('\n'), 1):
            s = line.strip()
            if not s or s.startswith(('flowchart', 'graph', 'sequenceDiagram', 'subgraph', 'end', 'direction', '%%')):
                continue
            # Raw \n in an unquoted label
            if r'\n' in s and '"' not in s:
                validation_errors.append(f"Line {i}: literal \\n in unquoted label — use quoted label with <br/>")
            # Unicode arrow in label
            if '→' in s:
                validation_errors.append(f"Line {i}: Unicode → in label — use -> instead")
            # Dotted edge with quoted label (wrong syntax)
            if _re.search(r'-\.\s+"', s):
                validation_errors.append(f"Line {i}: dotted edge with quoted label — use -.->|label| instead")

        if validation_errors:
            click.echo("Mermaid syntax warnings:", err=True)
            for error in validation_errors:
                click.echo("  - " + error, err=True)
            click.echo("Note: These may cause rendering issues in browsers", err=True)

    # Main .mmd output
    output_path = Path(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(mermaid_text, encoding="utf-8")
    click.echo("Mermaid diagram written to: " + str(output))
    base_name = output_path.stem
    output_dir = output_path.parent

    # Generate additional formats
    additional_files = []

    # All rendering formats via shared helper
    for desc in _save_mmd_formats(
        output_path,
        output_dir,
        save_md=save_markdown,
        save_html=(save_html or preview),
        save_png=save_png,
        save_pdf=False,
    ):
        label, _, path_str = desc.partition(": ")
        additional_files.append(f"{label} (Browser): {path_str}" if label == "HTML" else desc)

    html_path = output_dir / (base_name + ".html") if (save_html or preview) else None

    if preview and html_path and html_path.exists():
        import webbrowser
        webbrowser.open("file://" + str(html_path.absolute()))
        click.echo("Preview opened in browser: " + str(html_path))

    # Report additional files
    if additional_files:
        click.echo("Additional formats generated:")
        for file_desc in additional_files:
            click.echo("  - " + file_desc)

    # Summary
    click.echo("\nAll files saved to: " + str(output_dir))


# ------------------------------------------------------------------ #
# spl3 spl2mmd                                                        #
# ------------------------------------------------------------------ #

@cmd_util.command("spl2mmd", short_help="Generate a Mermaid flowchart for each .spl file.")
@click.argument("spl_files", nargs=-1, required=True, metavar="SPL_FILE...")
@click.option("--out-dir", default=None, metavar="DIR",
              help="Output directory for all generated files (default: mermaid/ subdir of each input's parent).")
@click.option("--preview/--no-preview", default=True, show_default=True,
              help="Open each diagram in the browser after generation.")
@click.option("--save-html/--no-save-html", default=True, show_default=True,
              help="Save an .html browser-viewable file alongside the .mmd.")
@click.option("--save-markdown/--no-save-markdown", "--save-md/--no-save-md",
              default=True, show_default=True,
              help="Save a .md file with a fenced mermaid code block.")
@click.option("--save-svg/--no-save-svg", default=True, show_default=True,
              help="Save a .svg vector image via mmdc.")
@click.option("--save-png/--no-save-png", default=True, show_default=True,
              help="Save a .png raster image via mmdc.")
@click.option("--save-pdf/--no-save-pdf", default=True, show_default=True,
              help="Save a print-ready .pdf via mmdc or Chrome headless.")
@click.option("--save-spl/--no-save-spl", default=True, show_default=True,
              help="Copy the source .spl file into --out-dir alongside the other outputs.")
@click.option("--remove-function-nodes/--keep-function-nodes", default=False, show_default=True,
              help="Strip FUNCTION definition nodes from the diagram (post-processor).")
def cmd_spl2mmd(spl_files, out_dir, preview, save_html, save_markdown, save_svg, save_png, save_pdf, save_spl, remove_function_nodes):
    """Generate a Mermaid flowchart for each .spl file (AST-direct, no LLM).

    Each .spl file is parsed and its workflow/procedure AST nodes are converted
    to a standalone Mermaid flowchart.  Multi-file projects (workflows that CALL
    each other) are rendered as one diagram per file — inter-file calls appear as
    CALL subroutine nodes, showing what is invoked without inlining the callee.

    By default saves .mmd + .html + .md and opens a browser preview.
    Use --no-preview / --no-save-html etc. to suppress individual outputs.

    Node shapes reflect statement types:
      parallelogram — GENERATE (LLM call)
      subroutine    — CALL (procedure dispatch)
      diamond       — WHILE / EVALUATE / exception handler
      cylinder      — STORE / storage-assign
      stadium       — Start / End / RETURN / RAISE
      flag          — LOGGING

    \b
    Examples:
      spl3 spl2mmd workflow.spl                   # → workflow/mermaid/{svg,png,pdf,html,md,mmd}
      spl3 spl2mmd *.spl --out-dir diagrams/      # → diagrams/{svg,png,pdf,...}
      spl3 spl2mmd workflow.spl --no-preview      # all formats, no browser open
      spl3 spl2mmd workflow.spl --no-save-pdf     # skip pdf only
    """
    import shutil
    import subprocess
    from pathlib import Path
    from spl3.spl2mmd import spl_to_mermaid, NoWorkflowError

    errors = 0
    for spl_file in spl_files:
        path = Path(spl_file).resolve()
        if not path.exists():
            click.echo(f"MISSING: {spl_file}", err=True)
            errors += 1
            continue

        source = path.read_text(encoding="utf-8")
        try:
            mermaid_text = spl_to_mermaid(source)
            if remove_function_nodes:
                from spl3.spl2mmd import remove_function_nodes as _remove_fn
                mermaid_text = _remove_fn(mermaid_text)
        except NoWorkflowError as exc:
            click.echo(f"WARN: {path.name} — {exc}", err=True)
            continue
        except Exception as exc:
            click.echo(f"FAILED: {spl_file} — {exc}", err=True)
            errors += 1
            continue

        output_dir = Path(out_dir).resolve() if out_dir else path.parent / "mermaid"
        output_dir.mkdir(parents=True, exist_ok=True)
        base_name = _make_out_stem("spl2mmd", path.stem) if out_dir else path.stem

        # ── .mmd ──────────────────────────────────────────────────────────
        mmd_path = output_dir / (base_name + ".mmd")
        mmd_path.write_text(mermaid_text, encoding="utf-8")
        click.echo(f"OK: {spl_file}")
        click.echo(f"  + MMD:      {mmd_path}")

        # ── .spl copy ─────────────────────────────────────────────────────
        if save_spl and path.parent != output_dir:
            spl_copy = output_dir / path.name
            shutil.copy2(path, spl_copy)
            click.echo(f"  + SPL:      {spl_copy}")

        # ── .md ───────────────────────────────────────────────────────────
        if save_markdown:
            title = base_name.replace("_", " ").replace("-", " ").title()
            md_content = (
                f"# {title} Workflow\n\n"
                f"Generated from `{path.name}` via `spl3 spl2mmd` (AST-direct, no LLM).\n\n"
                "## Mermaid Diagram\n\n"
                f"```mermaid\n{mermaid_text}\n```\n"
            )
            md_path = output_dir / (base_name + ".md")
            md_path.write_text(md_content, encoding="utf-8")
            click.echo(f"  + Markdown: {md_path}")

        # ── .html ─────────────────────────────────────────────────────────
        html_path = output_dir / (base_name + ".html")
        if save_html or preview or save_png or save_pdf:
            title = base_name.replace("_", " ").replace("-", " ").title()
            html_content = "\n".join([
                "<!DOCTYPE html>",
                "<html>",
                "<head>",
                '    <meta charset="UTF-8">',
                f"    <title>{title} — SPL Workflow</title>",
                '    <script src="https://cdn.jsdelivr.net/npm/mermaid/dist/mermaid.min.js"></script>',
                "    <style>",
                "        body{font-family:Arial,sans-serif;margin:30px;background:#f5f5f5}",
                "        .box{max-width:1200px;margin:0 auto;background:white;padding:24px;",
                "             border-radius:8px;box-shadow:0 2px 10px rgba(0,0,0,.1)}",
                "        h1{border-bottom:2px solid #eee;padding-bottom:8px}",
                "        .mermaid{text-align:center;margin:20px 0}",
                "        .meta{color:#666;font-size:.9em}",
                "    </style>",
                "</head>",
                "<body>",
                '    <div class="box">',
                f"        <h1>{title} Workflow</h1>",
                f'        <p class="meta">Source: <code>{path.name}</code> &nbsp;|&nbsp; '
                "Generated by <code>spl3 spl2mmd</code> (AST-direct)</p>",
                '        <div class="mermaid">',
                mermaid_text,
                "        </div>",
                "    </div>",
                "    <script>",
                "        mermaid.initialize({startOnLoad:true,theme:'default',securityLevel:'loose'});",
                "    </script>",
                "</body>",
                "</html>",
            ])
            html_path.write_text(html_content, encoding="utf-8")
            if save_html:
                click.echo(f"  + HTML:     {html_path}")
            if preview:
                import webbrowser
                webbrowser.open("file://" + str(html_path))

        # ── .svg ─────────────────────────────────────────────────────────
        if save_svg:
            svg_path = output_dir / (base_name + ".svg")
            import json as _json, tempfile as _tempfile
            _pup_cfg_svg = _json.dumps({"args": ["--no-sandbox", "--disable-setuid-sandbox"]})
            _pup_file_svg = _tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False)
            _pup_file_svg.write(_pup_cfg_svg)
            _pup_file_svg.close()
            svg_generated = False
            for mmdc_cmd in ["mmdc", "npx"]:
                try:
                    cmd_args = (
                        [mmdc_cmd, "-i", str(mmd_path), "-o", str(svg_path),
                         "-p", _pup_file_svg.name, "-t", "default", "-b", "white"]
                        if mmdc_cmd == "mmdc"
                        else ["npx", "--yes", "@mermaid-js/mermaid-cli",
                              "-i", str(mmd_path), "-o", str(svg_path),
                              "-p", _pup_file_svg.name, "-t", "default", "-b", "white"]
                    )
                    result = subprocess.run(cmd_args, capture_output=True, timeout=60)
                    if result.returncode == 0 and svg_path.exists():
                        click.echo(f"  + SVG:      {svg_path}")
                        svg_generated = True
                        break
                    if mmdc_cmd == "npx":
                        break
                except (subprocess.TimeoutExpired, FileNotFoundError):
                    if mmdc_cmd == "npx":
                        break
                    continue
            import os as _os
            _os.unlink(_pup_file_svg.name)
            if not svg_generated:
                click.echo("  ! SVG skipped: mmdc not found (install @mermaid-js/mermaid-cli)", err=True)

        # ── .png ─────────────────────────────────────────────────────────
        if save_png:
            png_path = output_dir / (base_name + ".png")
            png_generated = False

            # Build a puppeteer config for mmdc that enables --no-sandbox
            # (required on Linux when not running as root).
            import json as _json, tempfile as _tempfile
            _pup_cfg = _json.dumps({"args": ["--no-sandbox", "--disable-setuid-sandbox"]})
            _pup_file = _tempfile.NamedTemporaryFile(
                mode="w", suffix=".json", delete=False
            )
            _pup_file.write(_pup_cfg)
            _pup_file.close()

            # Try mmdc first — renders the full diagram at natural size.
            for mmdc_cmd in ["mmdc", "npx", "@mermaid-js/mermaid-cli"]:
                try:
                    cmd_args = (
                        [mmdc_cmd, "-i", str(mmd_path), "-o", str(png_path),
                         "-p", _pup_file.name, "-t", "default", "-b", "white"]
                        if mmdc_cmd == "mmdc"
                        else ["npx", "--yes", "@mermaid-js/mermaid-cli",
                              "-i", str(mmd_path), "-o", str(png_path),
                              "-p", _pup_file.name, "-t", "default", "-b", "white"]
                    )
                    result = subprocess.run(cmd_args, capture_output=True, timeout=60)
                    if result.returncode == 0 and png_path.exists():
                        click.echo(f"  + PNG:      {png_path}")
                        png_generated = True
                        break
                    if mmdc_cmd == "npx":
                        break
                except (subprocess.TimeoutExpired, FileNotFoundError):
                    if mmdc_cmd == "npx":
                        break
                    continue

            import os as _os
            _os.unlink(_pup_file.name)

            if not png_generated:
                click.echo("  ! PNG skipped: mmdc not found (install @mermaid-js/mermaid-cli)", err=True)

        # ── .pdf ─────────────────────────────────────────────────────────
        if save_pdf:
            pdf_path = output_dir / (base_name + ".pdf")
            pdf_generated = False

            # Build a print-optimised HTML page (A4 landscape, neutral theme,
            # no interactive chrome — suited for paper/publication).
            title = base_name.replace("_", " ").replace("-", " ").title()
            print_html = "\n".join([
                "<!DOCTYPE html>",
                "<html>",
                "<head>",
                '    <meta charset="UTF-8">',
                f"    <title>{title} — SPL Workflow</title>",
                '    <script src="https://cdn.jsdelivr.net/npm/mermaid/dist/mermaid.min.js"></script>',
                "    <style>",
                "        @page { size: A4 landscape; margin: 1.5cm; }",
                "        body { font-family: Arial, sans-serif; margin: 0; background: white; }",
                "        h2 { font-size: 14pt; margin: 0 0 4px 0; }",
                "        .meta { font-size: 9pt; color: #555; margin-bottom: 14px; }",
                "        .mermaid { text-align: center; }",
                "        svg { max-width: 100%; height: auto; }",
                "    </style>",
                "</head>",
                "<body>",
                f"    <h2>{title} Workflow</h2>",
                f'    <p class="meta">Source: {path.name} &nbsp;|&nbsp; '
                "Generated by spl3 spl2mmd (AST-direct)</p>",
                '    <div class="mermaid">',
                mermaid_text,
                "    </div>",
                "    <script>",
                "        mermaid.initialize({startOnLoad: true, theme: 'neutral', securityLevel: 'loose'});",
                "    </script>",
                "</body>",
                "</html>",
            ])
            print_html_path = output_dir / (base_name + "_print.html")
            print_html_path.write_text(print_html, encoding="utf-8")

            # 1. Try mmdc (mermaid-cli) — native vector PDF, best quality
            try:
                result = subprocess.run(
                    ["mmdc", "-i", str(mmd_path), "-o", str(pdf_path),
                     "-t", "neutral", "-b", "white"],
                    capture_output=True, timeout=60,
                )
                if result.returncode == 0 and pdf_path.exists():
                    click.echo(f"  + PDF:      {pdf_path}  (via mmdc)")
                    pdf_generated = True
            except (subprocess.TimeoutExpired, FileNotFoundError):
                pass

            # 2. Fall back to Chrome headless --print-to-pdf
            if not pdf_generated:
                for chrome_cmd in [
                    "google-chrome", "chromium-browser", "chromium",
                    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                ]:
                    try:
                        result = subprocess.run(
                            [chrome_cmd, "--headless", "--disable-gpu",
                             "--no-sandbox",
                             f"--print-to-pdf={pdf_path}",
                             "--print-to-pdf-no-header",
                             "--virtual-time-budget=8000",
                             "file://" + str(print_html_path)],
                            capture_output=True, timeout=60,
                        )
                        if result.returncode == 0 and pdf_path.exists():
                            click.echo(f"  + PDF:      {pdf_path}  (via Chrome)")
                            pdf_generated = True
                            break
                    except (subprocess.TimeoutExpired, FileNotFoundError):
                        continue

            # Clean up the temporary print HTML
            if print_html_path.exists():
                print_html_path.unlink()

            if not pdf_generated:
                click.echo(
                    "  ! PDF skipped: install mmdc (`npm i -g @mermaid-js/mermaid-cli`) "
                    "or Chrome/Chromium",
                    err=True,
                )

    if errors:
        raise SystemExit(errors)


# ------------------------------------------------------------------ #
# spl3 mmd2spl                                                    #
# ------------------------------------------------------------------ #

@cmd_util.command("mmd2spl")
@click.argument("mermaid_file")
@click.option("--output", "-o", default=None, metavar="FILE",
              help="Write generated SPL to FILE (overrides --out-dir).")
@click.option("--out-dir", default=None, metavar="DIR",
              help="Output directory; file named mmd2spl-<stem>-<datetime>.spl.")
@llm_options()
@click.option("--validate/--no-validate", default=True, show_default=True,
              help="Validate generated SPL syntax.")
@click.option("--template", default="workflow", show_default=True,
              type=click.Choice(["workflow", "function"]),
              help="Base SPL template type.")
@click.option("--pattern-hints", default=None, metavar="HINTS",
              help="Comma-separated hints for SPL patterns (e.g., 'linear,parallel').")
@click.option("--prompt", "prompt_debug", is_flag=True, default=False,
              help="Display the LLM prompt and exit.")
@click.option("--timeout", default=600, show_default=True, metavar="SECONDS",
              help="LLM call timeout in seconds.")
def cmd_mmd2spl(mermaid_file, output, out_dir, adapter, model, validate, template, pattern_hints, prompt_debug, timeout):
    """Generate SPL workflow from Mermaid flowchart diagram.

    Converts a Mermaid flowchart into executable SPL code, mapping visual
    elements to SPL constructs like GENERATE, EVALUATE, WHILE, and CALL PARALLEL.

    \b
    Examples:
      spl3 mmd2spl workflow.mmd -o workflow.spl
      spl3 mmd2spl diagram.mmd --template function --validate
      spl3 mmd2spl review.mmd --pattern-hints "iterative,quality-gate"
    """
    import re as _re
    from pathlib import Path

    # Read Mermaid file
    if not Path(mermaid_file).exists():
        raise click.ClickException(f"Mermaid file not found: {mermaid_file}")

    mermaid_content = Path(mermaid_file).read_text(encoding="utf-8")
    workflow_name = Path(mermaid_file).stem.replace("-", "_")

    if prompt_debug and not adapter:
        raise click.UsageError("--prompt requires --adapter to be specified.")

    if adapter:
        # LLM-powered generation
        try:
            from spl3.adapters import get_adapter
        except ImportError:
            raise click.ClickException("spl-llm 2.0 not installed: pip install spl-llm>=2.0.0")

        llm = get_adapter(adapter, timeout=timeout, **({"model": model} if model else {}))
        prompt_text = _MMD2SPL_PROMPT.format(mermaid=mermaid_content)

        # Inject available tools catalog (stdlib + registry) so the LLM knows
        # what already exists and reuses CALL instead of re-generating TOOL_API.
        try:
            from spl3.tool_api_registry import available_tools_prompt_block
            _tools_block = available_tools_prompt_block()
            if _tools_block:
                _TOOLS_ANCHOR = "== MANDATORY SPL 3.0 CONVENTIONS"
                if _TOOLS_ANCHOR in prompt_text:
                    prompt_text = prompt_text.replace(
                        _TOOLS_ANCHOR,
                        _tools_block + "\n" + _TOOLS_ANCHOR,
                        1,
                    )
        except Exception:
            pass   # non-fatal: generation proceeds without the catalog

        if prompt_debug:
            click.echo("=" * 70)
            click.echo("LLM PROMPT:")
            click.echo("=" * 70)
            click.echo(prompt_text)
            return

        click.echo(f"Generating SPL from {mermaid_file} using {adapter}...")
        result = asyncio.run(llm.generate(prompt_text, **({"model": model} if model else {})))
        spl_code = result if isinstance(result, str) else getattr(result, "content", str(result))
        
        # Extract SPL between custom markers (preferred) or markdown fences.
        # Custom markers are robust: no inner-fence ambiguity, no preamble bleed.
        lines = spl_code.splitlines()
        SPL_BEGIN = "___SPL_BEGIN___"
        SPL_END   = "___SPL_END___"
        begin_idx = next((i for i, l in enumerate(lines) if l.strip() == SPL_BEGIN), None)
        end_idx   = next((i for i, l in enumerate(lines) if l.strip() == SPL_END),   None)
        if begin_idx is not None and end_idx is not None and end_idx > begin_idx:
            lines = lines[begin_idx + 1:end_idx]
        # Always strip markdown fences — LLM sometimes wraps inside markers too
        open_idx = next(
            (i for i, l in enumerate(lines) if _re.match(r"^```(spl)?\s*$", l.strip())),
            None,
        )
        if open_idx is not None:
            lines = lines[open_idx + 1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        spl_code = "\n".join(lines).strip()
        spl_code = format_spl(spl_code)
    else:
        # Basic Mermaid parsing - extract nodes and connections
        nodes = {}
        edges = []

        # Parse flowchart nodes: A[Label] or A{Decision} or A(Process)
        node_pattern = r'(\\w+)(?:\\[(.*?)\\]|\\{(.*?)\\}|\\((.*?)\\))'
        for match in _re.finditer(node_pattern, mermaid_content):
            node_id = match.group(1)
            label = match.group(2) or match.group(3) or match.group(4) or node_id

            # Determine node type from syntax
            if match.group(3):  # {label} = decision
                node_type = "decision"
            elif any(keyword in label.lower() for keyword in ["start", "begin"]):
                node_type = "start"
            elif any(keyword in label.lower() for keyword in ["end", "finish", "return"]):
                node_type = "end"
            else:
                node_type = "process"

            nodes[node_id] = {"label": label, "type": node_type}

        # Parse edges: A --> B or A -->|label| B
        edge_pattern = r'(\\w+)\\s*(?:-->|->)\\s*(?:\\|([^|]*)\\|\\s*)?(\\w+)'
        for match in _re.finditer(edge_pattern, mermaid_content):
            from_node = match.group(1)
            edge_label = match.group(2)
            to_node = match.group(3)
            edges.append({"from": from_node, "to": to_node, "label": edge_label})

        # Generate SPL based on structure
        # Detect patterns
        has_loops = any(
            any(e2["from"] == edge["to"] and e2["to"] == edge["from"] for e2 in edges)
            for edge in edges
        )

        has_decisions = any(node["type"] == "decision" for node in nodes.values())
        has_parallel = len([n for n in nodes.values() if n["type"] == "process"]) > 3

        # Build SPL
        spl_lines = []

        if template == "workflow":
            spl_lines.extend([
                f"WORKFLOW {workflow_name}",
                "  INPUT @input TEXT",
                "  OUTPUT @result TEXT",
                "DO"
            ])

            # Add variables
            for node_id, node in nodes.items():
                if node["type"] == "process":
                    var_name = _re.sub(r'\W+', '_', node["label"].lower())
                    spl_lines.append(f'  @{var_name} := "";')

            # Add main logic
            process_nodes = [n for n in nodes.values() if n["type"] == "process"]
            decision_nodes = [n for n in nodes.values() if n["type"] == "decision"]

            if has_loops and decision_nodes:
                # Iterative pattern
                spl_lines.extend([
                    "  @iteration := 0;",
                    "  @max_iterations := 3;",
                    "",
                    "  WHILE @iteration < @max_iterations DO",
                    "    DO"
                ])

                for node in process_nodes[:2]:  # Main processes
                    var_name = _re.sub(r'\W+', '_', node["label"].lower())
                    func_name = _re.sub(r'\W+', '_', node["label"].lower()).strip('_')
                    # Avoid reserved keywords
                    if func_name in ['input', 'output', 'result', 'return', 'end', 'do', 'while', 'evaluate', 'when', 'then', 'else']:
                        func_name = f"process_{func_name}"
                    spl_lines.append(f"      GENERATE {func_name}(@input) INTO @{var_name};")

                # Add decision logic
                if decision_nodes:
                    decision = decision_nodes[0]
                    spl_lines.extend([
                        f"      EVALUATE @{var_name}",
                        f'        WHEN contains("complete") THEN',
                        f'          RETURN @{var_name} WITH status = "complete";',
                        f"        ELSE",
                        f"          @iteration := @iteration + 1;",
                        "      END;"
                    ])

                spl_lines.extend([
                    "    END;",
                    "  END;",
                ])

            elif has_decisions:
                # Conditional pattern
                for node in process_nodes:
                    var_name = _re.sub(r'\W+', '_', node["label"].lower())
                    func_name = _re.sub(r'\W+', '_', node["label"].lower()).strip('_')
                    # Avoid reserved keywords
                    if func_name in ['input', 'output', 'result', 'return', 'end', 'do', 'while', 'evaluate', 'when', 'then', 'else']:
                        func_name = f"process_{func_name}"
                    spl_lines.append(f"  GENERATE {func_name}(@input) INTO @{var_name};")

                if decision_nodes:
                    decision = decision_nodes[0]
                    spl_lines.extend([
                        f"  EVALUATE @{var_name}",
                        f'    WHEN contains("condition") THEN',
                        f'      @result := "path_a";',
                        f"    ELSE",
                        f'      @result := "path_b";',
                        "  END;"
                    ])

            elif has_parallel:
                # Parallel pattern
                spl_lines.append("  CALL PARALLEL")
                for i, node in enumerate(process_nodes[:3]):  # Limit to 3 parallel
                    var_name = _re.sub(r'\W+', '_', node["label"].lower())
                    func_name = _re.sub(r'\W+', '_', node["label"].lower()).strip('_')
                    # Avoid reserved keywords
                    if func_name in ['input', 'output', 'result', 'return', 'end', 'do', 'while', 'evaluate', 'when', 'then', 'else']:
                        func_name = f"process_{func_name}"
                    comma = "," if i < min(2, len(process_nodes) - 1) else ""
                    spl_lines.append(f"    {func_name}(@input) INTO @{var_name}{comma}")
                spl_lines.append("  END")

            else:
                # Linear pattern
                for node in process_nodes:
                    var_name = _re.sub(r'\W+', '_', node["label"].lower())
                    func_name = _re.sub(r'\W+', '_', node["label"].lower()).strip('_')
                    # Avoid reserved keywords
                    if func_name in ['input', 'output', 'result', 'return', 'end', 'do', 'while', 'evaluate', 'when', 'then', 'else']:
                        func_name = f"process_{func_name}"
                    spl_lines.append(f"  GENERATE {func_name}(@input) INTO @{var_name};")

            spl_lines.extend([
                "  RETURN @result;",
                "END;"
            ])

        else:  # function template
            func_name = workflow_name
            spl_lines.extend([
                f"CREATE FUNCTION {func_name}(input TEXT) RETURNS TEXT AS $$",
                f"Process the input through {workflow_name} workflow.",
                "$$;"
            ])

        spl_code = "\n".join(spl_lines)

    # Post-process: rewrite LLM-generated constructs not in SPL grammar
    spl_code = _rewrite_for_loops(spl_code)

    # Output
    if output:
        out_path = Path(output)
    elif out_dir:
        d = Path(out_dir).expanduser()
        d.mkdir(parents=True, exist_ok=True)
        stem = Path(mermaid_file).stem
        out_path = d / (_make_out_stem("mmd2spl", stem) + ".spl")
    else:
        out_path = None

    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(spl_code, encoding="utf-8")
        click.echo(f"SPL code written to: {out_path}")
        mmd_output = out_path.with_suffix(".mmd")
        mmd_output.write_text(mermaid_content, encoding="utf-8")
        click.echo(f"Mermaid reference saved to: {mmd_output}")
    else:
        click.echo(spl_code)

    # Always validate the generated SPL using the real parser
    try:
        from spl.lexer import Lexer
        from spl3.parser import SPL3Parser
        tokens = Lexer(spl_code).tokenize()
        SPL3Parser(tokens).parse()
        click.echo("Validation: OK")
    except Exception as exc:
        click.echo(f"Validation: FAILED — {exc}", err=True)
        click.echo("  Fix the .spl file or re-run mmd2spl.", err=True)


# ------------------------------------------------------------------ #
# spl3 util mmd2img                                                   #
# ------------------------------------------------------------------ #

@cmd_util.command("mmd2img", short_help="Convert a .mmd Mermaid file to PNG/SVG/PDF/HTML.")
@click.argument("mmd_files", nargs=-1, required=True, metavar="MMD_FILE...")
@click.option("--format", "-f", "fmt",
              default="png", show_default=True,
              type=click.Choice(["png", "svg", "pdf", "html"], case_sensitive=False),
              help="Output format.")
@click.option("--out", "-o", default=None, metavar="FILE",
              help="Output file path (single input only).")
@click.option("--out-dir", default=None, metavar="DIR",
              help="Output directory (default: same directory as each input file).")
@click.option("--background", default="white", show_default=True,
              help="Background colour for PNG/SVG (e.g. white, transparent).")
@click.option("--theme", default="default", show_default=True,
              type=click.Choice(["default", "forest", "dark", "neutral"]),
              help="Mermaid theme.")
@click.option("--width", "-w", default=None, type=int, metavar="PX",
              help="Output width in pixels (PNG/SVG only). mmdc default: 800.")
@click.option("--height", "-H", default=None, type=int, metavar="PX",
              help="Output height in pixels (PNG/SVG only). mmdc default: auto.")
def cmd_mmd2img(mmd_files, fmt, out, out_dir, background, theme, width, height):
    """Convert one or more Mermaid .mmd files to an image.

    Uses mmdc (Mermaid CLI) if installed; otherwise falls back to
    'npx --yes @mermaid-js/mermaid-cli' (requires Node.js).

    HTML output uses the built-in renderer (no mmdc required).

    \b
    Install mmdc once:
      npm install -g @mermaid-js/mermaid-cli

    \b
    Examples:
      spl3 util mmd2img diagram.mmd                      # → diagram.png
      spl3 util mmd2img diagram.mmd -f svg               # → diagram.svg
      spl3 util mmd2img diagram.mmd -o /tmp/out.png      # explicit path
      spl3 util mmd2img *.mmd --out-dir ./images         # batch convert
      spl3 util mmd2img diagram.mmd -f pdf --theme dark
      spl3 util mmd2img diagram.mmd -f html              # no mmdc needed
      spl3 util mmd2img diagram.mmd -w 1800 -H 900       # custom dimensions
    """
    import shutil, subprocess, json, tempfile
    from pathlib import Path

    if out and len(mmd_files) > 1:
        raise click.UsageError("--out/-o can only be used with a single input file.")

    mmdc = shutil.which("mmdc")
    mmdc_base = [mmdc] if mmdc else ["npx", "--yes", "@mermaid-js/mermaid-cli"]

    puppet_cfg = Path(tempfile.mktemp(suffix=".json"))
    puppet_cfg.write_text(json.dumps({"args": ["--no-sandbox"]}))

    try:
        for mmd_file in mmd_files:
            mmd_path = Path(mmd_file)
            if not mmd_path.exists():
                click.echo(f"Warning: {mmd_file} not found — skipped", err=True)
                continue

            if fmt == "html":
                mmd_text = mmd_path.read_text(encoding="utf-8")
                if out:
                    out_path = Path(out)
                elif out_dir:
                    out_path = Path(out_dir) / f"{mmd_path.stem}.html"
                else:
                    out_path = mmd_path.with_suffix(".html")
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(_mmd_single_html(mmd_text, mmd_path.stem), encoding="utf-8")
                click.echo(f"HTML: {out_path}")
                continue

            # PNG / SVG / PDF — via mmdc
            if out:
                out_path = Path(out)
            elif out_dir:
                out_path = Path(out_dir) / f"{mmd_path.stem}.{fmt}"
            else:
                out_path = mmd_path.with_suffix(f".{fmt}")
            out_path.parent.mkdir(parents=True, exist_ok=True)

            args = mmdc_base + [
                "-i", str(mmd_path),
                "-o", str(out_path),
                "-p", str(puppet_cfg),
                "--backgroundColor", background,
                "--theme", theme,
            ]
            if width is not None and fmt in ("png", "svg"):
                args += ["-w", str(width)]
            if height is not None and fmt in ("png", "svg"):
                args += ["-H", str(height)]
            if fmt == "pdf":
                args.append("--pdfFit")  # one page sized to the diagram, not paginated A4
            try:
                r = subprocess.run(args, capture_output=True, timeout=60)
                if r.returncode == 0:
                    click.echo(f"{fmt.upper()}: {out_path}")
                else:
                    stderr = r.stderr.decode(errors="replace").strip()
                    click.echo(f"Error rendering {mmd_path.name}:", err=True)
                    if stderr:
                        click.echo(f"  {stderr}", err=True)
                    click.echo("  Install mmdc: npm install -g @mermaid-js/mermaid-cli", err=True)
            except FileNotFoundError:
                raise click.ClickException(
                    "mmdc not found and npx is unavailable.\n"
                    "Install: npm install -g @mermaid-js/mermaid-cli"
                )
            except subprocess.TimeoutExpired:
                click.echo(f"Warning: mmdc timed out for {mmd_path.name}", err=True)
    finally:
        puppet_cfg.unlink(missing_ok=True)


# ------------------------------------------------------------------ #
# spl3 describe                                                       #
# ------------------------------------------------------------------ #

_MMD2SPL_PROMPT = """\
Convert the following Mermaid flowchart diagram into valid SPL 3.0 source code.

Mermaid Diagram:
```mermaid
{mermaid}
```

== REGIME CLASSIFICATION — DO THIS FIRST ==

Before writing any construct, classify each operation in the diagram:

  DETERMINISTIC (single correct answer expressible as code)?
    → CREATE TOOL_API ... AS PYTHON $$ ... $$  +  CALL
  PROBABILISTIC (requires reasoning, judgment, or generation)?
    → CREATE FUNCTION ... AS $$ <prompt> $$    +  GENERATE

Classical / deterministic indicators — ALWAYS use TOOL_API:
  external API call, HTTP request, data fetch, math/statistics, string split/join/index,
  data transformation, file I/O, sorting/filtering, format conversion, chart/plot rendering,
  any operation a developer could unit-test with an exact expected value.

Probabilistic indicators — use CREATE FUNCTION:
  summarization, interpretation, nuanced classification, text generation, quality judgment,
  any operation where "correct" depends on context requiring reasoning.

Using GENERATE for a deterministic operation is a category error — like solving
Schrödinger''s equation to predict a missile trajectory. Use the right regime.

== MANDATORY SPL 3.0 CONVENTIONS (FOLLOW EXACTLY) ==

1. WORKFLOW declaration — INPUT/OUTPUT before DO, no semicolons on those lines:
   WORKFLOW <name>
     INPUT @param1 TYPE, @param2 TYPE := default
     OUTPUT @result TYPE
   DO
     ... statements ...
   END;
   Do NOT put semicolons after INPUT or OUTPUT lines.
   Do NOT wrap the body in a nested DO...END; block.

2. Variable sigils: Use @ for workflow variables (@input, @result, @i).

3. Variable assignment: @var := "value";

4. Deterministic tool definition and call (classical regime):
   -- Define at the top of the file, before CREATE FUNCTION and WORKFLOW:
   CREATE TOOL_API <name>(<param> TEXT, ...) RETURNS TEXT AS PYTHON $$
   import needed_library   -- imports go inside the body
   def <name>(<param>: str, ...) -> str:
       try:
           # real implementation — not a stub
           return result_as_string
       except Exception as e:
           return f"error: {{e}}"
   $$;
   -- Call inside WORKFLOW:
   CALL <name>(@arg1, @arg2) INTO @var;
   RULES:
   - Every parameter and return value is str (SPL passes everything as strings).
   - The function name inside $$ MUST match the TOOL_API name exactly.
   - Return "error: <msg>" on failure — never raise unhandled exceptions.
   - Include all imports inside the $$ body.
   - Use '' (two single quotes) for apostrophes inside $$ string literals.

5. LLM function definition and call (probabilistic regime):
   CREATE FUNCTION <name>(<param> TYPE, ...) RETURNS TYPE AS $$
     <natural language prompt using {{param}} template slots>
   $$;
   GENERATE <name>(@arg) INTO @var;
   RULES:
   - Function parameters do NOT use @ prefix.
   - Use {{param}} (curly braces) inside $$ bodies for template slots.
   - Use '' (two single quotes) for apostrophes inside $$ bodies.

6. Branching: EVALUATE @<var> WHEN contains("token") THEN ... ELSE ... END;
   WHEN clauses use contains("...") for string matching — never comparison operators.

7. Parallel execution:
   CALL PARALLEL
     branch_one(@arg) INTO @var1,
     branch_two(@arg) INTO @var2
   END;
   No CALL/GENERATE prefix on branch lines. Comma-separated, no semicolon on last branch.

8. Looping:
   WHILE @i < @max_iterations DO ... END;
   Never hardcode iteration limits — declare INPUT @max_iterations INTEGER := N.
   Use = (single equals) for comparisons. SPL has no == operator.

9. Return (top-level only — never inside WHILE or EVALUATE):
   RETURN @var WITH status = "complete";
   For quality-gated loops, force-exit by setting @i := @max_iterations inside EVALUATE,
   then RETURN after the loop closes.

10. Score/numeric comparisons: extract a categorical token first.
    WRONG: EVALUATE @score WHEN contains("0.8") THEN ...
    RIGHT: GENERATE gate_fn(@score) INTO @gate  -- returns "done" or "continue"
           EVALUATE @gate WHEN contains("done") THEN ...

== FILE STRUCTURE ORDER ==

1. CREATE TOOL_API blocks   (deterministic Python tools — classical regime)
2. CREATE FUNCTION blocks   (LLM prompt templates — probabilistic regime)
3. WORKFLOW block

== EXAMPLE — mixed regime (stock data pipeline) ==

CREATE TOOL_API get_ticker(ticker_list TEXT, idx TEXT) RETURNS TEXT AS PYTHON $$
def get_ticker(ticker_list: str, idx: str) -> str:
    return [t.strip() for t in ticker_list.split(",")][int(idx)]
$$;

CREATE TOOL_API fetch_ohlcv(ticker TEXT, years TEXT) RETURNS TEXT AS PYTHON $$
import yfinance as yf, pandas as pd
def fetch_ohlcv(ticker: str, years: str) -> str:
    try:
        end = pd.Timestamp.today()
        start = end - pd.DateOffset(years=float(years))
        df = yf.download(ticker, start=start, end=end, auto_adjust=True)
        return "error: no data" if df.empty else df.to_csv()
    except Exception as e:
        return f"error: {{e}}"
$$;

CREATE FUNCTION interpret_metrics(ticker TEXT, csv_data TEXT) RETURNS TEXT AS $$
  Analyze the OHLCV data for {{ticker}} and write a 2-sentence investment summary
  covering trend direction, volatility, and key risk. Data: {{csv_data}}
$$;

WORKFLOW stock_report
  INPUT @tickers TEXT := "GOOG,META,MSFT"
  INPUT @years TEXT := "2"
  INPUT @max_tickers INTEGER := 3
  OUTPUT @report TEXT
DO
  @i := 0;
  @report := "";
  WHILE @i < @max_tickers DO
    CALL get_ticker(@tickers, @i) INTO @ticker;
    CALL fetch_ohlcv(@ticker, @years) INTO @data;
    GENERATE interpret_metrics(@ticker, @data) INTO @summary;
    @report := @report + @ticker + ": " + @summary + "\n";
    @i := @i + 1;
  END;
  RETURN @report WITH status = "complete";
END;

The generated SPL must be complete, executable, and follow the diagram logic exactly.

OUTPUT FORMAT — REQUIRED:
Wrap the SPL code between these exact markers (nothing outside them):
___SPL_BEGIN___
<spl code here>
___SPL_END___
"""
