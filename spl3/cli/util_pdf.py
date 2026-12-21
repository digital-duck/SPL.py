"""spl3 util: PDF converters (html2pdf, md2pdf)."""

import click

from spl3.cli._groups import cmd_util


# ------------------------------------------------------------------ #
# spl3 util html2pdf                                                  #
# ------------------------------------------------------------------ #

@cmd_util.command("html2pdf", short_help="Convert an .html slide deck (or page) to .pdf with headless Chromium.")
@click.argument("html_file", metavar="HTML_FILE")
@click.option("-o", "--output", default=None, metavar="PDF",
              help="Output file (default: next to the input, same name, .pdf).")
@click.option("--browser", default=None, metavar="NAME",
              help="Chromium or Chrome to use: a name on PATH or a path (default: $CHROME, else the first found).")
@click.option("--timeout", default=120, show_default=True, help="Seconds to wait for the browser.")
def cmd_html2pdf(html_file, output, browser, timeout):
    """Convert an .html slide deck to a .pdf (no LLM).

    Uses the page's own print stylesheet (@page size, one slide per page, backgrounds kept), so the
    result matches the deck's browser Print > Save as PDF with Background graphics on.

    \b
    Examples:
      spl3 util html2pdf docs/DEMO/graflang-intro.html
      spl3 util html2pdf deck.html -o deck-20261103.pdf
    """
    from pathlib import Path

    try:
        from dd_format.html_pdf import HtmlToPdfError, count_pages, html_to_pdf
    except ImportError as e:
        raise click.ClickException(f"this command is dd-format's ({e}): pip install \"spl-llm[format]\" (or: pip install dd-format)")
    try:
        out = html_to_pdf(Path(html_file), Path(output) if output else None, browser=browser, timeout=timeout)
    except HtmlToPdfError as exc:
        click.echo(f"FAILED: {exc}", err=True)
        raise SystemExit(1)
    click.echo(f"{out.resolve()}  ({count_pages(out)} pages)")


# ------------------------------------------------------------------ #
# spl3 util md2pdf                                                    #
# ------------------------------------------------------------------ #

@cmd_util.command("md2pdf", short_help="Convert a Markdown file to PDF via pandoc + XeLaTeX.")
@click.argument("md_file", metavar="MD_FILE")
@click.option("--output", "-o", default=None, metavar="FILE",
              help="Output PDF path (default: same directory as input, same stem).")
@click.option("--font", default="DejaVu Serif", show_default=True,
              help="Body font name (must be installed on the system).")
@click.option("--mono-font", default="DejaVu Sans Mono", show_default=True,
              help="Monospace font for code blocks.")
@click.option("--font-size", default="11pt", show_default=True,
              help="Base font size (e.g. 10pt, 12pt).")
@click.option("--margin", default="0.75in", show_default=True,
              help="Page margin (e.g. 1in, 2cm).")
@click.option("--toc/--no-toc", default=True, show_default=True,
              help="Include a table of contents.")
@click.option("--toc-depth", default=2, show_default=True, type=int,
              help="TOC depth (number of heading levels to include).")
@click.option("--h-lines/--no-h-lines", default=True, show_default=True,
              help="Draw horizontal grid lines between every table row.")
@click.option("--v-lines/--no-v-lines", default=True, show_default=True,
              help="Draw vertical grid lines between every table column.")
def cmd_md2pdf(md_file, output, font, mono_font, font_size, margin, toc, toc_depth,
               h_lines, v_lines):
    """Convert a Markdown file to PDF using pandoc + XeLaTeX.

    Handles Unicode, box-drawing characters, and local image paths.
    Tables get full grid lines (horizontal + vertical) by default; use
    --no-h-lines / --no-v-lines to drop either axis.
    Requires pandoc and a XeLaTeX installation (e.g. texlive-xetex).

    \b
    Examples:
      spl3 util md2pdf docs/solver-guide.md
      spl3 util md2pdf report.md -o /tmp/report.pdf --no-toc
      spl3 util md2pdf spec.md --font "Liberation Serif" --font-size 12pt
      spl3 util md2pdf big-table.md --no-v-lines
    """
    from pathlib import Path

    try:
        from dd_format.pandoc_pdf import PandocError, markdown_to_pdf_pandoc
    except ImportError as e:
        raise click.ClickException(f"this command is dd-format's ({e}): pip install \"spl-llm[format]\" (or: pip install dd-format)")
    try:
        markdown_to_pdf_pandoc(Path(md_file), output, font=font, mono_font=mono_font, font_size=font_size, margin=margin, toc=toc,
                               toc_depth=toc_depth, h_lines=h_lines, v_lines=v_lines, log=lambda m: click.echo(m, err=True))
    except PandocError as e:
        raise click.ClickException(str(e))
