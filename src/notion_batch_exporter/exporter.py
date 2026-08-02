from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from pypdf import PdfReader, PdfWriter

from .api import NotionClient, page_title
from .html_renderer import ChromiumRenderer, ChromiumUnavailable
from .pdf_renderer import PDFRenderer


PAGE_ID_RE = re.compile(
    r"(?i)([0-9a-f]{8})-?([0-9a-f]{4})-?([0-9a-f]{4})-?"
    r"([0-9a-f]{4})-?([0-9a-f]{12})"
)


@dataclass
class PageDocument:
    id: str
    title: str
    page: dict[str, Any]
    blocks: list[dict[str, Any]]
    root_id: str
    parent_id: str | None = None
    depth: int = 0
    child_ids: list[str] = field(default_factory=list)


@dataclass
class ExportResult:
    output_dir: Path
    pdf_files: list[Path]
    merged_pdf: Path | None
    manifest: Path
    warnings: list[str]


PageProgressCallback = Callable[[PageDocument, int, int], None]
RenderProgressCallback = Callable[[PageDocument, int, int], None]


def normalize_page_id(value: str) -> str:
    match = PAGE_ID_RE.search(value)
    if not match:
        raise ValueError(f"Cannot find a Notion page ID in: {value}")
    raw = "".join(match.groups()).lower()
    return f"{raw[:8]}-{raw[8:12]}-{raw[12:16]}-{raw[16:20]}-{raw[20:]}"


def safe_filename(value: str, *, max_length: int = 100) -> str:
    value = re.sub(r"[\\/:*?\"<>|\x00-\x1f]", "-", value).strip(" .")
    value = re.sub(r"\s+", " ", value)
    return (value or "Untitled")[:max_length].rstrip(" .")


def _read_block_tree(
    client: NotionClient,
    parent_id: str,
    child_page_ids: list[str],
    warnings: list[str],
) -> list[dict[str, Any]]:
    blocks = client.block_children(parent_id)
    for block in blocks:
        block_type = block.get("type", "unsupported")
        if block_type == "child_page":
            child_page_ids.append(block["id"])
            continue
        if block_type == "child_database":
            title = block.get("child_database", {}).get("title", "Untitled database")
            warnings.append(
                f"Database block '{title}' ({block.get('id')}) was not expanded; "
                "select its row pages explicitly if they are needed."
            )
            continue
        if block.get("has_children"):
            block["_children"] = _read_block_tree(
                client, block["id"], child_page_ids, warnings
            )
    return blocks


def collect_documents(
    client: NotionClient,
    page_refs: Iterable[str],
    *,
    recursive: bool,
    max_pages: int = 1000,
    workers: int = 3,
    on_page: PageProgressCallback | None = None,
) -> tuple[list[PageDocument], list[str]]:
    if workers < 1 or workers > 16:
        raise ValueError("--workers must be between 1 and 16")
    root_ids: list[str] = []
    discovered: set[str] = set()
    pending: list[tuple[str, str, str | None, int]] = []
    for ref in page_refs:
        page_id = normalize_page_id(ref)
        if page_id in discovered:
            continue
        discovered.add(page_id)
        root_ids.append(page_id)
        pending.append((page_id, page_id, None, 0))

    if len(discovered) > max_pages:
        raise RuntimeError(
            f"The {len(discovered)} selected root pages exceed --max-pages={max_pages}."
        )

    documents_by_id: dict[str, PageDocument] = {}
    warnings: list[str] = []
    completed = 0

    def fetch(info: tuple[str, str, str | None, int]) -> tuple[PageDocument, list[str]]:
        page_id, root_id, parent_id, depth = info
        page = client.retrieve_page(page_id)
        child_page_ids: list[str] = []
        page_warnings: list[str] = []
        blocks = _read_block_tree(client, page_id, child_page_ids, page_warnings)
        return (
            PageDocument(
                id=page_id,
                title=page_title(page),
                page=page,
                blocks=blocks,
                root_id=root_id,
                parent_id=parent_id,
                depth=depth,
                child_ids=child_page_ids,
            ),
            page_warnings,
        )

    def read_blocks(page_id: str) -> tuple[list[dict[str, Any]], list[str], list[str]]:
        child_page_ids: list[str] = []
        page_warnings: list[str] = []
        blocks = _read_block_tree(client, page_id, child_page_ids, page_warnings)
        return blocks, child_page_ids, page_warnings

    executor = ThreadPoolExecutor(max_workers=workers) if workers > 1 else None
    try:
        while pending:
            batch = pending
            pending = []
            if executor:
                futures = [
                    (
                        executor.submit(client.retrieve_page, info[0]),
                        executor.submit(read_blocks, info[0]),
                    )
                    for info in batch
                ]
                results = []
                for info, (page_future, blocks_future) in zip(batch, futures):
                    page_id, root_id, parent_id, depth = info
                    page = page_future.result()
                    blocks, child_page_ids, page_warnings = blocks_future.result()
                    results.append(
                        (
                            PageDocument(
                                id=page_id,
                                title=page_title(page),
                                page=page,
                                blocks=blocks,
                                root_id=root_id,
                                parent_id=parent_id,
                                depth=depth,
                                child_ids=child_page_ids,
                            ),
                            page_warnings,
                        )
                    )
            else:
                results = [fetch(info) for info in batch]

            for info, (document, page_warnings) in zip(batch, results):
                documents_by_id[document.id] = document
                warnings.extend(page_warnings)
                if recursive:
                    for child_id in document.child_ids:
                        if child_id in discovered:
                            continue
                        if len(discovered) >= max_pages:
                            raise RuntimeError(
                                f"Stopped at --max-pages={max_pages}. Increase it if this export is expected."
                            )
                        discovered.add(child_id)
                        pending.append(
                            (child_id, info[1], document.id, document.depth + 1)
                        )
                completed += 1
                if on_page:
                    on_page(document, completed, len(discovered))
    finally:
        if executor:
            executor.shutdown(wait=True, cancel_futures=True)

    documents: list[PageDocument] = []
    ordered: set[str] = set()

    def append_tree(page_id: str) -> None:
        if page_id in ordered or page_id not in documents_by_id:
            return
        ordered.add(page_id)
        document = documents_by_id[page_id]
        documents.append(document)
        for child_id in document.child_ids:
            append_tree(child_id)

    for root_id in root_ids:
        append_tree(root_id)
    return documents, warnings


def _paths_for_documents(documents: list[PageDocument], output_dir: Path) -> dict[str, Path]:
    by_id = {document.id: document for document in documents}
    paths: dict[str, Path] = {}
    for document in documents:
        parent_parts: list[str] = []
        parent_id = document.parent_id
        while parent_id and parent_id in by_id:
            parent = by_id[parent_id]
            parent_parts.append(f"{safe_filename(parent.title)}--{parent.id[:8]}")
            parent_id = parent.parent_id
        parent_parts.reverse()
        folder = output_dir.joinpath(*parent_parts)
        filename = f"{safe_filename(document.title)}--{document.id[:8]}.pdf"
        paths[document.id] = folder / filename
    return paths


def merge_pdfs(pdf_files: Iterable[Path], destination: Path) -> None:
    writer = PdfWriter()
    for pdf_file in pdf_files:
        reader = PdfReader(str(pdf_file))
        for page in reader.pages:
            writer.add_page(page)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("wb") as stream:
        writer.write(stream)


def export_documents(
    documents: list[PageDocument],
    output_dir: Path,
    *,
    mode: str = "separate",
    merged_name: str = "notion-notes.pdf",
    font_path: str | None = None,
    include_properties: bool = True,
    initial_warnings: list[str] | None = None,
    overwrite: bool = False,
    renderer_name: str = "auto",
    theme: str = "light",
    font_family: str | None = None,
    on_render: RenderProgressCallback | None = None,
) -> ExportResult:
    if mode not in {"separate", "merged", "both"}:
        raise ValueError(f"Unknown export mode: {mode}")
    output_dir.mkdir(parents=True, exist_ok=True)
    if renderer_name not in {"auto", "chromium", "reportlab"}:
        raise ValueError(f"Unknown renderer: {renderer_name}")
    paths = _paths_for_documents(documents, output_dir)
    manifest_path = output_dir / "manifest.json"
    merged_pdf: Path | None = None
    if mode in {"merged", "both"}:
        merged_pdf = output_dir / safe_filename(merged_name, max_length=140)
        if merged_pdf.suffix.lower() != ".pdf":
            merged_pdf = merged_pdf.with_suffix(".pdf")
    planned_files = list(paths.values()) + [manifest_path]
    if merged_pdf:
        planned_files.append(merged_pdf)
    existing = [path for path in planned_files if path.exists()]
    if existing and not overwrite:
        preview = ", ".join(str(path) for path in existing[:3])
        more = f" (+{len(existing) - 3} more)" if len(existing) > 3 else ""
        raise FileExistsError(
            f"Refusing to overwrite existing output: {preview}{more}. Use --force to replace it."
        )

    renderer_warning: str | None = None
    if renderer_name in {"auto", "chromium"}:
        try:
            renderer: Any = ChromiumRenderer(
                include_properties=include_properties,
                theme=theme,
                font_family=font_family,
            )
        except ChromiumUnavailable as exc:
            if renderer_name == "chromium":
                raise
            renderer = PDFRenderer(font_path=font_path, include_properties=include_properties)
            renderer_warning = f"Chromium renderer unavailable; used ReportLab fallback: {exc}"
    else:
        renderer = PDFRenderer(font_path=font_path, include_properties=include_properties)

    pdf_files: list[Path] = []
    warnings = list(initial_warnings or [])
    if renderer_warning:
        warnings.append(renderer_warning)
    try:
        for index, document in enumerate(documents, 1):
            destination = paths[document.id]
            destination.parent.mkdir(parents=True, exist_ok=True)
            warnings.extend(renderer.render(document, destination))
            pdf_files.append(destination)
            if on_render:
                on_render(document, index, len(documents))
    finally:
        close = getattr(renderer, "close", None)
        if close:
            close()

    if mode in {"merged", "both"}:
        assert merged_pdf is not None
        merge_pdfs(pdf_files, merged_pdf)

    if mode == "merged":
        for pdf_file in pdf_files:
            pdf_file.unlink()
        # Remove now-empty page hierarchy folders, deepest first.
        for folder in sorted(
            (path for path in output_dir.rglob("*") if path.is_dir()),
            key=lambda path: len(path.parts),
            reverse=True,
        ):
            try:
                folder.rmdir()
            except OSError:
                pass
        pdf_files = []

    manifest = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "api_version": "2026-03-11",
        "mode": mode,
        "renderer": "chromium" if isinstance(renderer, ChromiumRenderer) else "reportlab",
        "theme": theme,
        "pages": [
            {
                "id": document.id,
                "title": document.title,
                "url": document.page.get("url", ""),
                "root_id": document.root_id,
                "parent_id": document.parent_id,
                "depth": document.depth,
                "children": document.child_ids,
                "pdf": str(paths[document.id].relative_to(output_dir))
                if mode != "merged"
                else None,
            }
            for document in documents
        ],
        "merged_pdf": merged_pdf.name if merged_pdf else None,
        "warnings": warnings,
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return ExportResult(output_dir, pdf_files, merged_pdf, manifest_path, warnings)
