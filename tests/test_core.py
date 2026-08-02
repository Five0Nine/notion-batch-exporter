from __future__ import annotations

import json
from pathlib import Path

from pypdf import PdfReader

from notion_batch_exporter.cli import parse_selection
from notion_batch_exporter.exporter import (
    PageDocument,
    export_documents,
    normalize_page_id,
    safe_filename,
)


PAGE_ID = "12345678-1234-1234-1234-1234567890ab"


def test_normalize_page_id_from_url() -> None:
    assert normalize_page_id(f"https://www.notion.so/My-page-{PAGE_ID.replace('-', '')}?pvs=4") == PAGE_ID


def test_safe_filename() -> None:
    assert safe_filename('  A/B: C?  ') == "A-B- C-"


def test_parse_selection() -> None:
    assert parse_selection("1,3-5", 6) == [0, 2, 3, 4]
    assert parse_selection("all", 3) == [0, 1, 2]


def test_render_and_merge_pdf(tmp_path: Path) -> None:
    page = {
        "id": PAGE_ID,
        "url": "https://www.notion.so/example",
        "last_edited_time": "2026-08-02T00:00:00.000Z",
        "properties": {
            "Name": {"type": "title", "title": [{"plain_text": "测试笔记"}]},
            "Status": {"type": "status", "status": {"name": "完成"}},
        },
    }
    blocks = [
        {"id": "1", "type": "heading_1", "heading_1": {"rich_text": [{"plain_text": "第一章", "annotations": {}}]}},
        {"id": "2", "type": "paragraph", "paragraph": {"rich_text": [{"plain_text": "中英文 mixed text.", "annotations": {"bold": True}}]}},
        {"id": "3", "type": "to_do", "to_do": {"checked": True, "rich_text": [{"plain_text": "已完成", "annotations": {}}]}},
        {"id": "4", "type": "code", "code": {"language": "python", "rich_text": [{"plain_text": "print('hello')", "annotations": {}}]}},
        {"id": "5", "type": "table", "table": {"has_column_header": True}, "_children": [
            {"id": "5a", "type": "table_row", "table_row": {"cells": [[{"plain_text": "列一", "annotations": {}}], [{"plain_text": "列二", "annotations": {}}]]}},
            {"id": "5b", "type": "table_row", "table_row": {"cells": [[{"plain_text": "A", "annotations": {}}], [{"plain_text": "B", "annotations": {}}]]}},
        ]},
    ]
    document = PageDocument(PAGE_ID, "测试笔记", page, blocks, PAGE_ID)
    result = export_documents([document], tmp_path, mode="both", renderer_name="reportlab")
    assert len(result.pdf_files) == 1
    assert result.pdf_files[0].exists()
    assert result.merged_pdf and result.merged_pdf.exists()
    assert len(PdfReader(str(result.pdf_files[0])).pages) >= 1
    manifest = json.loads(result.manifest.read_text(encoding="utf-8"))
    assert manifest["pages"][0]["title"] == "测试笔记"


def test_refuses_to_overwrite_existing_export(tmp_path: Path) -> None:
    page = {
        "id": PAGE_ID,
        "url": "https://www.notion.so/example",
        "properties": {"Name": {"type": "title", "title": [{"plain_text": "Existing"}]}},
    }
    document = PageDocument(PAGE_ID, "Existing", page, [], PAGE_ID)
    export_documents([document], tmp_path, mode="separate", renderer_name="reportlab")
    try:
        export_documents([document], tmp_path, mode="separate", renderer_name="reportlab")
    except FileExistsError:
        pass
    else:
        raise AssertionError("existing export should not be overwritten by default")
