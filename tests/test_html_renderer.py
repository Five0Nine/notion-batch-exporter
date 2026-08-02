from __future__ import annotations

from notion_batch_exporter.exporter import PageDocument
from notion_batch_exporter.html_renderer import (
    NotionHTMLBuilder,
    build_css,
    normalize_font_family,
    rich_text_html,
)


PAGE_ID = "99999999-9999-9999-9999-999999999999"


def rt(text: str, color: str = "default") -> list[dict]:
    return [{"plain_text": text, "annotations": {"color": color}}]


def test_builds_notion_like_html_with_visual_fields() -> None:
    page = {
        "id": PAGE_ID,
        "url": "https://www.notion.so/example",
        "cover": {
            "type": "external",
            "external": {"url": "data:image/svg+xml,%3Csvg%20xmlns='http://www.w3.org/2000/svg'/%3E"},
        },
        "icon": {"type": "emoji", "emoji": "🎨"},
        "properties": {
            "Name": {"type": "title", "title": rt("彩色笔记")},
            "Status": {"type": "status", "status": {"name": "完成"}},
        },
    }
    blocks = [
        {
            "id": "p",
            "type": "paragraph",
            "paragraph": {"color": "yellow_background", "rich_text": rt("黄色背景")},
        },
        {
            "id": "c",
            "type": "callout",
            "callout": {
                "color": "blue_background",
                "icon": {"type": "emoji", "emoji": "💡"},
                "rich_text": rt("蓝色提示"),
            },
        },
        {
            "id": "columns",
            "type": "column_list",
            "column_list": {},
            "_children": [
                {
                    "id": "left",
                    "type": "column",
                    "column": {"width_ratio": 0.4},
                    "_children": [{"id": "lp", "type": "paragraph", "paragraph": {"rich_text": rt("左栏")}}],
                },
                {
                    "id": "right",
                    "type": "column",
                    "column": {"width_ratio": 0.6},
                    "_children": [{"id": "rp", "type": "paragraph", "paragraph": {"rich_text": rt("右栏")}}],
                },
            ],
        },
    ]
    document = PageDocument(PAGE_ID, "彩色笔记", page, blocks, PAGE_ID)
    source = NotionHTMLBuilder(document, include_properties=True, theme="light").build()
    assert "page-cover" in source
    assert "🎨" in source
    assert "block-yellow-bg" in source
    assert "block-blue-bg" in source
    assert 'class="columns"' in source
    assert "print-color-adjust:exact" in source


def test_custom_emoji_rich_text_uses_image() -> None:
    source = rich_text_html(
        [
            {
                "type": "mention",
                "mention": {
                    "type": "custom_emoji",
                    "custom_emoji": {"name": "party", "url": "https://example.com/party.png"},
                },
                "plain_text": ":party:",
                "annotations": {},
            }
        ]
    )
    assert 'class="rich-emoji"' in source
    assert "party.png" in source


def test_custom_chromium_font_is_first_in_notion_like_stack() -> None:
    css = build_css("PingFang SC")
    assert 'font-family:"PingFang SC",-apple-system' in css
    assert normalize_font_family("  PingFang   SC ") == "PingFang SC"


def test_custom_chromium_font_rejects_css_injection() -> None:
    try:
        build_css("Arial; color: red")
    except ValueError as exc:
        assert "--font-family" in str(exc)
    else:
        raise AssertionError("unsafe font family should be rejected")
