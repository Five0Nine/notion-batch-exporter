from __future__ import annotations

import threading
import time

from notion_batch_exporter.exporter import collect_documents


ROOT = "11111111-1111-1111-1111-111111111111"
CHILD = "22222222-2222-2222-2222-222222222222"
GRANDCHILD = "33333333-3333-3333-3333-333333333333"


def _page(page_id: str, title: str) -> dict:
    return {
        "id": page_id,
        "url": f"https://www.notion.so/{page_id}",
        "properties": {"title": {"type": "title", "title": [{"plain_text": title}]}},
    }


class FakeClient:
    pages = {
        ROOT: _page(ROOT, "Root"),
        CHILD: _page(CHILD, "Child"),
        GRANDCHILD: _page(GRANDCHILD, "Grandchild"),
    }
    blocks = {
        ROOT: [
            {"id": "toggle", "type": "toggle", "has_children": True, "toggle": {"rich_text": []}},
            {"id": CHILD, "type": "child_page", "has_children": True, "child_page": {"title": "Child"}},
        ],
        "toggle": [
            {"id": GRANDCHILD, "type": "child_page", "has_children": True, "child_page": {"title": "Grandchild"}}
        ],
        CHILD: [],
        GRANDCHILD: [],
    }

    def retrieve_page(self, page_id: str) -> dict:
        return self.pages[page_id]

    def block_children(self, block_id: str) -> list[dict]:
        return [dict(block) for block in self.blocks[block_id]]


def test_collect_recursive_pages_including_nested_child_page_blocks() -> None:
    documents, warnings = collect_documents(FakeClient(), [ROOT], recursive=True)
    assert [document.id for document in documents] == [ROOT, GRANDCHILD, CHILD]
    assert documents[1].parent_id == ROOT
    assert documents[2].parent_id == ROOT
    assert warnings == []


def test_reads_sibling_pages_concurrently_and_keeps_tree_order() -> None:
    child_ids = [
        "44444444-4444-4444-4444-444444444441",
        "44444444-4444-4444-4444-444444444442",
        "44444444-4444-4444-4444-444444444443",
        "44444444-4444-4444-4444-444444444444",
    ]

    class SlowClient:
        def __init__(self) -> None:
            self.lock = threading.Lock()
            self.active = 0
            self.max_active = 0

        def _pause(self) -> None:
            with self.lock:
                self.active += 1
                self.max_active = max(self.max_active, self.active)
            time.sleep(0.02)
            with self.lock:
                self.active -= 1

        def retrieve_page(self, page_id: str) -> dict:
            self._pause()
            title = "Root" if page_id == ROOT else f"Child {page_id[-1]}"
            return _page(page_id, title)

        def block_children(self, block_id: str) -> list[dict]:
            self._pause()
            if block_id != ROOT:
                return []
            return [
                {
                    "id": child_id,
                    "type": "child_page",
                    "has_children": True,
                    "child_page": {"title": f"Child {index}"},
                }
                for index, child_id in enumerate(child_ids, 1)
            ]

    client = SlowClient()
    progress: list[tuple[int, int]] = []
    documents, warnings = collect_documents(
        client,
        [ROOT],
        recursive=True,
        workers=3,
        on_page=lambda _document, completed, total: progress.append((completed, total)),
    )

    assert [document.id for document in documents] == [ROOT, *child_ids]
    assert client.max_active >= 2
    assert progress[-1] == (5, 5)
    assert warnings == []
