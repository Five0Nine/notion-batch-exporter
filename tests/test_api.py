from __future__ import annotations

from notion_batch_exporter.api import page_title, rich_text_plain


def test_page_title() -> None:
    page = {
        "properties": {
            "Name": {
                "type": "title",
                "title": [{"plain_text": "Weekly "}, {"plain_text": "Notes"}],
            }
        }
    }
    assert page_title(page) == "Weekly Notes"
    assert rich_text_plain(page["properties"]["Name"]["title"]) == "Weekly Notes"

