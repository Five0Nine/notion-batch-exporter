from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .api import NotionAPIError, NotionClient, SearchResult
from .html_renderer import ChromiumUnavailable
from .exporter import collect_documents, export_documents


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="notion-export",
        description="Batch export Notion pages and recursive subpages to local PDFs.",
    )
    parser.add_argument(
        "--token",
        help="Notion integration token (prefer the NOTION_TOKEN environment variable).",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    search = subparsers.add_parser("search", help="Search pages shared with the integration.")
    search.add_argument("query", nargs="?", default="")
    search.add_argument("--limit", type=int, default=50)

    export = subparsers.add_parser("export", help="Export one or more page IDs/URLs.")
    export.add_argument("pages", nargs="+", help="Notion page IDs or URLs")
    add_export_options(export)

    pick = subparsers.add_parser("pick", help="Search, interactively select, and export pages.")
    pick.add_argument("query", nargs="?", default="")
    pick.add_argument("--limit", type=int, default=50)
    add_export_options(pick)
    return parser


def add_export_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-r", "--recursive", action="store_true", help="Include all child pages recursively")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Output directory (default: ./notion-export-YYYYmmdd-HHMMSS)",
    )
    parser.add_argument(
        "--mode",
        choices=["separate", "merged", "both"],
        default="separate",
        help="Keep separate PDFs, create one merged PDF, or both",
    )
    parser.add_argument("--merged-name", default="notion-notes.pdf")
    parser.add_argument("--font", help="Optional .ttf/.otf/.ttc font path for the ReportLab renderer")
    parser.add_argument(
        "--font-family",
        help='Installed font family for Chromium, for example "PingFang SC"',
    )
    parser.add_argument("--no-properties", action="store_true", help="Do not include database properties")
    parser.add_argument("--max-pages", type=int, default=1000, help="Safety limit for recursive export")
    parser.add_argument(
        "--workers",
        type=int,
        default=3,
        metavar="N",
        help="Concurrent page readers (default: 3; requests remain rate-limited)",
    )
    parser.add_argument("--force", action="store_true", help="Overwrite output files that already exist")
    parser.add_argument(
        "--renderer",
        choices=["auto", "chromium", "reportlab"],
        default="auto",
        help="PDF renderer: prefer Chromium, require Chromium, or use the lightweight fallback",
    )
    parser.add_argument(
        "--theme",
        choices=["light", "dark"],
        default="light",
        help="Print in a Notion-like light or dark theme (Chromium renderer)",
    )


def parse_selection(value: str, count: int) -> list[int]:
    cleaned = value.strip().lower()
    if cleaned in {"a", "all", "全部"}:
        return list(range(count))
    selected: set[int] = set()
    for part in cleaned.replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start_text, end_text = part.split("-", 1)
            start, end = int(start_text), int(end_text)
            if start > end:
                start, end = end, start
            selected.update(range(start - 1, end))
        else:
            selected.add(int(part) - 1)
    invalid = [index + 1 for index in selected if index < 0 or index >= count]
    if invalid:
        raise ValueError(f"Selection is out of range: {invalid}")
    return sorted(selected)


def get_console(*, stderr: bool = False) -> Any | None:
    try:
        from rich.console import Console
    except ImportError:
        return None
    return Console(stderr=stderr)


def print_results(results: Sequence[SearchResult], console: Any | None = None) -> None:
    if not results:
        message = "No matching pages were found. Make sure they are shared with the integration."
        if console:
            console.print(f"[yellow]{message}[/yellow]")
        else:
            print(message)
        return
    if console:
        from rich.table import Table

        table = Table(title=f"Notion pages ({len(results)})", header_style="bold cyan")
        table.add_column("#", justify="right", style="cyan", no_wrap=True)
        table.add_column("Title", overflow="fold")
        table.add_column("Edited", style="dim", no_wrap=True)
        table.add_column("Page ID", style="dim", no_wrap=True)
        for index, item in enumerate(results, 1):
            edited = item.last_edited_time[:10] if item.last_edited_time else "unknown"
            table.add_row(str(index), item.title, edited, item.id)
        console.print(table)
        return
    for index, item in enumerate(results, 1):
        edited = item.last_edited_time[:10] if item.last_edited_time else "unknown"
        print(f"{index:>3}. {item.title}  [{edited}]  {item.id}")


def _new_progress(console: Any) -> Any:
    from rich.progress import (
        BarColumn,
        MofNCompleteColumn,
        Progress,
        SpinnerColumn,
        TaskProgressColumn,
        TextColumn,
        TimeElapsedColumn,
    )

    return Progress(
        SpinnerColumn(style="cyan"),
        TextColumn("{task.description}", markup=False),
        BarColumn(bar_width=None),
        TaskProgressColumn(),
        MofNCompleteColumn(),
        TimeElapsedColumn(),
        console=console,
    )


def run_export(client: NotionClient, refs: Sequence[str], args: argparse.Namespace) -> int:
    output = args.output or Path.cwd() / f"notion-export-{datetime.now():%Y%m%d-%H%M%S}"
    console = get_console()
    started_at = time.perf_counter()

    if console:
        with _new_progress(console) as progress:
            task = progress.add_task("Reading Notion pages", total=max(len(refs), 1))

            def page_progress(document: Any, completed: int, total: int) -> None:
                progress.update(
                    task,
                    completed=completed,
                    total=max(total, 1),
                    description=f"Reading: {document.title[:46]}",
                )

            documents, warnings = collect_documents(
                client,
                refs,
                recursive=args.recursive,
                max_pages=args.max_pages,
                workers=args.workers,
                on_page=page_progress,
            )
    else:
        print(f"Reading {len(refs)} root page(s) from Notion...")
        documents, warnings = collect_documents(
            client,
            refs,
            recursive=args.recursive,
            max_pages=args.max_pages,
            workers=args.workers,
        )

    if console:
        with _new_progress(console) as progress:
            task = progress.add_task("Starting PDF renderer", total=max(len(documents), 1))

            def render_progress(document: Any, completed: int, total: int) -> None:
                progress.update(
                    task,
                    completed=completed,
                    total=max(total, 1),
                    description=f"Rendering: {document.title[:44]}",
                )

            result = export_documents(
                documents,
                output.resolve(),
                mode=args.mode,
                merged_name=args.merged_name,
                font_path=args.font,
                font_family=args.font_family,
                include_properties=not args.no_properties,
                initial_warnings=warnings,
                overwrite=args.force,
                renderer_name=args.renderer,
                theme=args.theme,
                on_render=render_progress,
            )
    else:
        print(f"Rendering {len(documents)} page(s) to PDF...")
        result = export_documents(
            documents,
            output.resolve(),
            mode=args.mode,
            merged_name=args.merged_name,
            font_path=args.font,
            font_family=args.font_family,
            include_properties=not args.no_properties,
            initial_warnings=warnings,
            overwrite=args.force,
            renderer_name=args.renderer,
            theme=args.theme,
        )

    elapsed = time.perf_counter() - started_at
    if console:
        from rich.panel import Panel
        from rich.table import Table

        summary = Table.grid(padding=(0, 1))
        summary.add_column(style="bold cyan", no_wrap=True)
        summary.add_column(overflow="fold")
        summary.add_row("Pages", str(len(documents)))
        summary.add_row("Elapsed", f"{elapsed:.1f}s")
        summary.add_row("Output", str(result.output_dir))
        if result.merged_pdf:
            summary.add_row("Merged PDF", str(result.merged_pdf))
        summary.add_row("Manifest", str(result.manifest))
        console.print(Panel(summary, title="Export complete", border_style="green"))
        if result.warnings:
            console.print(f"[bold yellow]Warnings ({len(result.warnings)})[/bold yellow]")
            for warning in result.warnings:
                console.print("  •", warning, style="yellow")
    else:
        print(f"Done in {elapsed:.1f}s: {result.output_dir}")
        if result.merged_pdf:
            print(f"Merged PDF: {result.merged_pdf}")
        print(f"Manifest: {result.manifest}")
        if result.warnings:
            print(f"Warnings ({len(result.warnings)}):")
            for warning in result.warnings:
                print(f"  - {warning}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    token = args.token or os.environ.get("NOTION_TOKEN", "")
    if not token:
        parser.error("Set NOTION_TOKEN or pass --token. The environment variable is safer.")
    client = NotionClient(token)
    console = get_console()
    try:
        if args.command == "search":
            if console:
                with console.status("[cyan]Searching Notion pages...[/cyan]"):
                    results = client.search_pages(args.query, limit=args.limit)
            else:
                results = client.search_pages(args.query, limit=args.limit)
            print_results(results, console)
            return 0
        if args.command == "export":
            return run_export(client, args.pages, args)
        if args.command == "pick":
            if console:
                with console.status("[cyan]Searching Notion pages...[/cyan]"):
                    results = client.search_pages(args.query, limit=args.limit)
            else:
                results = client.search_pages(args.query, limit=args.limit)
            print_results(results, console)
            if not results:
                return 1
            if console:
                raw = console.input(
                    "[bold cyan]Select page numbers[/bold cyan] "
                    "(for example 1,3-5) or [bold]all[/bold]: "
                )
            else:
                raw = input("Select page numbers (for example 1,3-5) or 'all': ")
            indexes = parse_selection(raw, len(results))
            if not indexes:
                if console:
                    console.print("[yellow]Nothing selected.[/yellow]")
                else:
                    print("Nothing selected.")
                return 1
            return run_export(client, [results[index].id for index in indexes], args)
    except (
        NotionAPIError,
        ChromiumUnavailable,
        RuntimeError,
        ValueError,
        FileNotFoundError,
        FileExistsError,
    ) as exc:
        error_console = get_console(stderr=True)
        if error_console:
            error_console.print("[bold red]Error:[/bold red]", str(exc))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
