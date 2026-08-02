from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any, Iterable, TYPE_CHECKING

from .pdf_renderer import property_text

if TYPE_CHECKING:
    from .exporter import PageDocument


class ChromiumUnavailable(RuntimeError):
    """Raised when Playwright or a Chromium browser is not ready."""


NOTION_COLORS = {
    "gray": "#787774",
    "brown": "#9F6B53",
    "orange": "#D9730D",
    "yellow": "#CB912F",
    "green": "#448361",
    "blue": "#337EA9",
    "purple": "#9065B0",
    "pink": "#C14C8A",
    "red": "#D44C47",
}

NOTION_BACKGROUNDS = {
    "gray": "#F1F1EF",
    "brown": "#F4EEEE",
    "orange": "#FAEBDD",
    "yellow": "#FBF3DB",
    "green": "#EDF3EC",
    "blue": "#E7F3F8",
    "purple": "#F4F0F7",
    "pink": "#F9EEF3",
    "red": "#FDEBEC",
}

NATIVE_ICON_COLORS = {
    "default": "#787774",
    "gray": "#787774",
    "brown": "#9F6B53",
    "orange": "#D9730D",
    "yellow": "#CB912F",
    "green": "#448361",
    "blue": "#337EA9",
    "purple": "#9065B0",
    "pink": "#C14C8A",
    "red": "#D44C47",
}

DEFAULT_FONT_STACK = (
    '-apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans CJK SC",'
    '"PingFang SC","Microsoft YaHei",Arial,sans-serif'
)
FONT_FAMILY_RE = re.compile(r"^[\w .-]{1,100}$", re.UNICODE)


def normalize_font_family(value: str | None) -> str | None:
    if not value:
        return None
    normalized = " ".join(value.split())
    if not FONT_FAMILY_RE.fullmatch(normalized):
        raise ValueError(
            "--font-family must be one installed font family name, for example: PingFang SC"
        )
    return normalized


def font_stack(value: str | None) -> str:
    normalized = normalize_font_family(value)
    return f'"{normalized}",{DEFAULT_FONT_STACK}' if normalized else DEFAULT_FONT_STACK


def file_object_url(value: dict[str, Any] | None) -> str:
    value = value or {}
    value_type = value.get("type")
    if value_type and isinstance(value.get(value_type), dict):
        return str(value[value_type].get("url", ""))
    return str(value.get("url", ""))


def icon_html(icon: dict[str, Any] | None, *, page_icon: bool = False) -> str:
    icon = icon or {}
    icon_type = icon.get("type")
    size_class = "page-icon" if page_icon else "inline-icon"
    if icon_type == "emoji":
        return f'<span class="{size_class} emoji-icon">{html.escape(str(icon.get("emoji", "")))}</span>'
    if icon_type == "custom_emoji":
        custom = icon.get("custom_emoji") or {}
        url = str(custom.get("url", ""))
        if url:
            return (
                f'<img class="{size_class} image-icon" src="{html.escape(url, quote=True)}" '
                f'alt="{html.escape(str(custom.get("name", "icon")), quote=True)}">'
            )
    if icon_type in {"external", "file", "file_upload"}:
        url = file_object_url(icon)
        if url:
            return f'<img class="{size_class} image-icon" src="{html.escape(url, quote=True)}" alt="icon">'
    if icon_type == "icon":
        native = icon.get("icon") or {}
        color = NATIVE_ICON_COLORS.get(str(native.get("color", "default")), "#787774")
        name = html.escape(str(native.get("name", "page")), quote=True)
        # The API exposes Notion's icon name and color, but not its SVG asset.
        # A restrained line icon preserves the native-icon feel and exact color.
        return (
            f'<span class="{size_class} native-icon" title="{name}" style="color:{color}">'
            '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6.5 3.5h7l4 4v13h-11z"/>'
            '<path d="M13.5 3.5v4h4M9 12h6M9 15.5h6"/></svg></span>'
        )
    return ""


def rich_text_html(items: Iterable[dict[str, Any]]) -> str:
    chunks: list[str] = []
    for item in items:
        mention = item.get("mention") or {}
        if item.get("type") == "mention" and mention.get("type") == "custom_emoji":
            custom = mention.get("custom_emoji") or {}
            url = str(custom.get("url", ""))
            if url:
                chunks.append(
                    f'<img class="rich-emoji" src="{html.escape(url, quote=True)}" '
                    f'alt=":{html.escape(str(custom.get("name", "emoji")), quote=True)}:">'
                )
                continue
        text = html.escape(str(item.get("plain_text", ""))).replace("\n", "<br>")
        annotations = item.get("annotations") or {}
        classes: list[str] = []
        color = str(annotations.get("color", "default"))
        if color != "default":
            classes.append(f"rt-{color.replace('_background', '-bg')}")
        if annotations.get("code"):
            classes.append("inline-code")
        if annotations.get("bold"):
            text = f"<strong>{text}</strong>"
        if annotations.get("italic"):
            text = f"<em>{text}</em>"
        if annotations.get("underline"):
            text = f"<u>{text}</u>"
        if annotations.get("strikethrough"):
            text = f"<s>{text}</s>"
        if classes:
            text = f'<span class="{" ".join(classes)}">{text}</span>'
        href = item.get("href")
        if href:
            text = f'<a href="{html.escape(str(href), quote=True)}">{text}</a>'
        chunks.append(text)
    return "".join(chunks)


def block_color_class(data: dict[str, Any]) -> str:
    color = str(data.get("color", "default"))
    if color == "default":
        return ""
    return f"block-{color.replace('_background', '-bg')}"


def caption_html(items: Iterable[dict[str, Any]]) -> str:
    content = rich_text_html(items)
    return f'<figcaption>{content}</figcaption>' if content else ""


class NotionHTMLBuilder:
    def __init__(
        self,
        document: "PageDocument",
        *,
        include_properties: bool,
        theme: str,
        font_family: str | None = None,
    ):
        self.document = document
        self.include_properties = include_properties
        self.theme = theme
        self.font_family = normalize_font_family(font_family)
        self.warnings: list[str] = []

    def build(self) -> str:
        page = self.document.page
        cover_url = file_object_url(page.get("cover"))
        cover = ""
        if cover_url:
            cover = (
                '<div class="page-cover">'
                f'<img src="{html.escape(cover_url, quote=True)}" alt="page cover">'
                "</div>"
            )
        icon = icon_html(page.get("icon"), page_icon=True)
        icon_wrap = f'<div class="page-icon-wrap">{icon}</div>' if icon else ""
        properties = self._properties_html(page.get("properties", {}))
        meta: list[str] = []
        edited = page.get("last_edited_time")
        if edited:
            meta.append(f"Last edited {html.escape(str(edited))}")
        notion_url = page.get("url")
        if notion_url:
            meta.append(
                f'<a href="{html.escape(str(notion_url), quote=True)}">Open in Notion ↗</a>'
            )
        meta_html = f'<div class="page-meta">{"<span>·</span>".join(meta)}</div>' if meta else ""
        body = self._render_blocks(self.document.blocks)
        cover_class = " has-cover" if cover else ""
        return f"""<!doctype html>
<html lang="zh-CN" data-theme="{html.escape(self.theme, quote=True)}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(self.document.title)}</title>
<style>{build_css(self.font_family)}</style>
</head>
<body>
{cover}
<main class="notion-page{cover_class}">
  {icon_wrap}
  <h1 class="page-title">{html.escape(self.document.title)}</h1>
  {meta_html}
  {properties}
  <article class="page-content">{body or '<p class="empty-page">This page has no content blocks.</p>'}</article>
</main>
</body>
</html>"""

    def _properties_html(self, properties: dict[str, Any]) -> str:
        if not self.include_properties:
            return ""
        rows: list[str] = []
        for name, prop in properties.items():
            if prop.get("type") == "title":
                continue
            value = property_text(prop)
            if not value:
                continue
            rows.append(
                '<div class="property-row">'
                f'<div class="property-name">{html.escape(name)}</div>'
                f'<div class="property-value">{html.escape(value).replace(chr(10), "<br>")}</div>'
                "</div>"
            )
        return f'<section class="properties">{"".join(rows)}</section>' if rows else ""

    def _render_blocks(self, blocks: list[dict[str, Any]]) -> str:
        output: list[str] = []
        index = 0
        while index < len(blocks):
            block = blocks[index]
            block_type = block.get("type", "unsupported")
            if block_type in {"bulleted_list_item", "numbered_list_item"}:
                list_type = block_type
                group: list[dict[str, Any]] = []
                while index < len(blocks) and blocks[index].get("type") == list_type:
                    group.append(blocks[index])
                    index += 1
                tag = "ul" if list_type == "bulleted_list_item" else "ol"
                items = []
                for item in group:
                    data = item.get(list_type, {}) or {}
                    children = self._render_blocks(item.get("_children", []))
                    color = block_color_class(data)
                    items.append(
                        f'<li class="{color}"><span>{rich_text_html(data.get("rich_text", []))}</span>{children}</li>'
                    )
                output.append(f'<{tag} class="notion-list">{"".join(items)}</{tag}>')
                continue
            output.append(self._render_block(block))
            index += 1
        return "".join(output)

    def _render_block(self, block: dict[str, Any]) -> str:
        block_type = block.get("type", "unsupported")
        data = block.get(block_type, {}) or {}
        rich = rich_text_html(data.get("rich_text", []))
        children = block.get("_children", [])
        children_html = self._render_blocks(children) if children else ""
        color = block_color_class(data)
        block_id = html.escape(str(block.get("id", "")), quote=True)

        if block_type == "paragraph":
            content = rich or "&nbsp;"
            return f'<p class="notion-block {color}" id="b-{block_id}">{content}</p>{children_html}'
        if block_type in {"heading_1", "heading_2", "heading_3", "heading_4"}:
            level = {"heading_1": 2, "heading_2": 3, "heading_3": 4, "heading_4": 4}[block_type]
            heading = f'<h{level} class="notion-heading {color}" id="b-{block_id}">{rich}</h{level}>'
            if data.get("is_toggleable"):
                return f'<details class="heading-toggle" open><summary>{heading}</summary>{children_html}</details>'
            return heading + children_html
        if block_type == "to_do":
            checked = bool(data.get("checked"))
            state = " checked" if checked else ""
            done = " done" if checked else ""
            return (
                f'<div class="todo {color}{done}"><span class="checkbox{state}">✓</span>'
                f'<span>{rich}</span></div>{children_html}'
            )
        if block_type == "quote":
            return f'<blockquote class="{color}">{rich}{children_html}</blockquote>'
        if block_type == "callout":
            icon = icon_html(data.get("icon"))
            if not color:
                color = "block-gray-bg"
            return (
                f'<aside class="callout {color}"><div class="callout-icon">{icon}</div>'
                f'<div class="callout-content">{rich}{children_html}</div></aside>'
            )
        if block_type == "divider":
            return "<hr>"
        if block_type == "code":
            language = html.escape(str(data.get("language", "")))
            code = html.escape("".join(str(item.get("plain_text", "")) for item in data.get("rich_text", [])))
            label = f'<div class="code-language">{language}</div>' if language and language != "plain text" else ""
            return f'<div class="code-block {color}">{label}<pre><code>{code}</code></pre></div>'
        if block_type == "equation":
            return f'<div class="equation">{html.escape(str(data.get("expression", "")))}</div>'
        if block_type == "image":
            url = file_object_url(data)
            if not url:
                self.warnings.append(f"Image block has no URL ({block.get('id', '?')})")
                return '<div class="missing-asset">Image unavailable</div>'
            return (
                '<figure class="notion-image">'
                f'<img src="{html.escape(url, quote=True)}" alt="">'
                f'{caption_html(data.get("caption", []))}</figure>'
            )
        if block_type == "table":
            rows = []
            has_column_header = bool(data.get("has_column_header"))
            has_row_header = bool(data.get("has_row_header"))
            for row_index, row in enumerate(children):
                if row.get("type") != "table_row":
                    continue
                cells = []
                for cell_index, cell in enumerate((row.get("table_row") or {}).get("cells", [])):
                    tag = "th" if (has_column_header and row_index == 0) or (has_row_header and cell_index == 0) else "td"
                    cells.append(f'<{tag}>{rich_text_html(cell)}</{tag}>')
                rows.append(f'<tr>{"".join(cells)}</tr>')
            return f'<div class="table-wrap"><table>{"".join(rows)}</table></div>'
        if block_type == "column_list":
            columns = []
            for column in children:
                if column.get("type") != "column":
                    continue
                column_data = column.get("column") or {}
                ratio = float(column_data.get("width_ratio") or 1)
                content = self._render_blocks(column.get("_children", []))
                columns.append(f'<div class="column" style="flex:{ratio}">{content}</div>')
            return f'<div class="columns">{"".join(columns)}</div>'
        if block_type == "column":
            return f'<div class="column">{children_html}</div>'
        if block_type == "toggle":
            return f'<details class="toggle" open><summary>{rich}</summary>{children_html}</details>'
        if block_type in {"synced_block", "template"}:
            return f'<div class="notion-block {color}">{rich}{children_html}</div>'
        if block_type == "child_page":
            title = html.escape(str(data.get("title", "Untitled")))
            return f'<div class="child-page"><span class="child-page-icon">↳</span>{title}</div>'
        if block_type == "child_database":
            title = html.escape(str(data.get("title", "Untitled database")))
            return f'<div class="child-page"><span class="child-page-icon">▦</span>{title}</div>'
        if block_type in {"bookmark", "embed", "video", "audio", "pdf", "file", "link_preview"}:
            url = file_object_url(data) or str(data.get("url", ""))
            caption = rich_text_html(data.get("caption", []))
            label = caption or html.escape(url or block_type)
            return (
                f'<a class="bookmark" href="{html.escape(url, quote=True)}">'
                f'<span class="bookmark-icon">↗</span><span>{label}</span></a>'
            )
        if block_type == "breadcrumb":
            return ""
        if block_type == "table_of_contents":
            return '<div class="toc-label">Table of contents</div>'
        if block_type == "meeting_notes":
            title = rich_text_html(data.get("title", [])) or "Meeting notes"
            return f'<section class="meeting-notes"><h3>{title}</h3>{children_html}</section>'
        if block_type == "table_row":
            return ""

        underlying = (data or {}).get("block_type") if block_type == "unsupported" else None
        label = underlying or block_type
        self.warnings.append(f"Unsupported block type '{label}' ({block.get('id', '?')})")
        return f'<div class="unsupported">Unsupported block: {html.escape(str(label))}</div>{children_html}'


class ChromiumRenderer:
    def __init__(
        self,
        *,
        include_properties: bool = True,
        theme: str = "light",
        font_family: str | None = None,
    ):
        if theme not in {"light", "dark"}:
            raise ValueError(f"Unknown theme: {theme}")
        self.include_properties = include_properties
        self.theme = theme
        self.font_family = normalize_font_family(font_family)
        self._playwright: Any = None
        self._browser: Any = None
        self._start_browser()

    def _start_browser(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise ChromiumUnavailable(
                "Chromium renderer needs Playwright. Install this package again or run: pip install playwright"
            ) from exc
        self._playwright = sync_playwright().start()
        errors: list[str] = []
        launch_attempts = [
            ({"headless": True}, "Playwright Chromium"),
            ({"headless": True, "channel": "chrome"}, "Google Chrome"),
            ({"headless": True, "channel": "msedge"}, "Microsoft Edge"),
        ]
        for options, label in launch_attempts:
            try:
                self._browser = self._playwright.chromium.launch(**options)
                return
            except Exception as exc:
                errors.append(f"{label}: {str(exc).splitlines()[0]}")
        self._playwright.stop()
        self._playwright = None
        raise ChromiumUnavailable(
            "No usable Chromium browser was found. Run: python -m playwright install chromium. "
            + " | ".join(errors)
        )

    def render(self, document: "PageDocument", destination: Path) -> list[str]:
        if self._browser is None:
            raise ChromiumUnavailable("Chromium browser is closed")
        builder = NotionHTMLBuilder(
            document,
            include_properties=self.include_properties,
            theme=self.theme,
            font_family=self.font_family,
        )
        source = builder.build()
        page = self._browser.new_page(viewport={"width": 1280, "height": 900})
        warnings = list(builder.warnings)
        try:
            page.set_content(source, wait_until="domcontentloaded", timeout=60_000)
            try:
                page.wait_for_function(
                    "Array.from(document.images).every((image) => image.complete)",
                    timeout=45_000,
                )
            except Exception:
                warnings.append("Timed out while waiting for all images; the PDF may contain placeholders.")
            failed_images = page.eval_on_selector_all(
                "img", "images => images.filter(image => !image.naturalWidth).map(image => image.src)"
            )
            for url in failed_images:
                warnings.append(f"Could not render image: {url}")
            safe_title = html.escape(document.title[:80])
            footer_stack = font_stack(self.font_family)
            footer = (
                f'<div style="box-sizing:border-box;width:100%;font:8px {footer_stack};'
                'color:#9b9a97;padding:0 14mm;display:flex;justify-content:space-between">'
                f'<span>{safe_title}</span><span><span class="pageNumber"></span> / '
                '<span class="totalPages"></span></span></div>'
            )
            page.pdf(
                path=str(destination),
                format="A4",
                print_background=True,
                prefer_css_page_size=True,
                display_header_footer=True,
                header_template="<span></span>",
                footer_template=footer,
            )
        finally:
            page.close()
        return warnings

    def close(self) -> None:
        if self._browser is not None:
            self._browser.close()
            self._browser = None
        if self._playwright is not None:
            self._playwright.stop()
            self._playwright = None


def build_css(font_family: str | None = None) -> str:
    color_rules = []
    for name, color in NOTION_COLORS.items():
        color_rules.append(f".rt-{name}, .block-{name} {{ color: {color}; }}")
    for name, color in NOTION_BACKGROUNDS.items():
        color_rules.append(
            f".rt-{name}-bg {{ background:{color}; border-radius:3px; padding:0 2px; }}"
        )
        color_rules.append(
            f".block-{name}-bg {{ background:{color}; border-radius:4px; padding:3px 6px; }}"
        )
    page_font_stack = font_stack(font_family)
    return """
@page { size: A4; margin: 13mm 14mm 18mm; }
* { box-sizing: border-box; }
:root {
  --page:#ffffff; --text:#37352f; --secondary:#787774; --muted:#9b9a97;
  --surface:#f7f6f3; --surface-strong:#f1f1ef; --border:#e9e9e7; --link:#337ea9;
}
html[data-theme="dark"] {
  --page:#191919; --text:#d4d4d4; --secondary:#a5a5a5; --muted:#777;
  --surface:#252525; --surface-strong:#2f2f2f; --border:#3f3f3f; --link:#529cca;
}
html, body { margin:0; padding:0; background:var(--page); color:var(--text); }
body {
  font-family:__PAGE_FONT_STACK__;
  font-size:15px; line-height:1.55; -webkit-print-color-adjust:exact; print-color-adjust:exact;
}
a { color:var(--link); text-decoration:none; }
.page-cover { width:calc(100% + 28mm); height:46mm; margin:-13mm -14mm 0; overflow:hidden; }
.page-cover img { width:100%; height:100%; display:block; object-fit:cover; object-position:center 50%; }
.notion-page { width:100%; max-width:860px; margin:0 auto; }
.notion-page.has-cover { padding-top:0; }
.page-icon-wrap { height:66px; display:flex; align-items:flex-end; margin-top:10mm; }
.has-cover .page-icon-wrap { margin-top:-27px; position:relative; }
.page-icon { width:64px; height:64px; display:inline-flex; align-items:center; justify-content:center;
  font-size:54px; line-height:1; border-radius:10px; background:var(--page); }
.page-icon.image-icon { object-fit:cover; padding:3px; }
.inline-icon { width:24px; height:24px; display:inline-flex; align-items:center; justify-content:center;
  font-size:22px; line-height:1; vertical-align:middle; }
.inline-icon.image-icon { object-fit:contain; }
.native-icon svg { width:82%; height:82%; fill:none; stroke:currentColor; stroke-width:1.7;
  stroke-linecap:round; stroke-linejoin:round; }
.page-title { font-size:39px; line-height:1.18; letter-spacing:-0.02em; margin:5mm 0 2mm; font-weight:700; }
.page-meta { display:flex; gap:8px; align-items:center; color:var(--muted); font-size:11px; margin-bottom:6mm; }
.properties { margin:0 0 7mm; border-top:1px solid var(--border); }
.property-row { display:grid; grid-template-columns:40mm 1fr; min-height:30px; border-bottom:1px solid var(--border); }
.property-name,.property-value { padding:5px 7px; }
.property-name { color:var(--secondary); background:var(--surface); }
.page-content { padding-bottom:8mm; }
.notion-block { margin:2px 0; min-height:1.5em; }
.notion-heading { break-after:avoid; margin:0; }
h2.notion-heading { font-size:1.75em; line-height:1.25; margin-top:9mm; margin-bottom:2mm; }
h3.notion-heading { font-size:1.35em; line-height:1.3; margin-top:7mm; margin-bottom:1.5mm; }
h4.notion-heading { font-size:1.08em; line-height:1.4; margin-top:5mm; margin-bottom:1mm; }
.notion-list { margin:2px 0 3px; padding-left:28px; }
.notion-list li { padding-left:2px; margin:1px 0; }
.notion-list .notion-list { margin-top:2px; }
.todo { display:grid; grid-template-columns:20px 1fr; gap:5px; align-items:start; margin:2px 0; }
.checkbox { width:16px; height:16px; margin-top:3px; border:1.5px solid var(--secondary); border-radius:2px;
  display:inline-flex; align-items:center; justify-content:center; color:transparent; font-size:12px; line-height:1; }
.checkbox.checked { background:#2383e2; border-color:#2383e2; color:white; }
.todo.done > span:last-child { color:var(--secondary); text-decoration:line-through; }
blockquote { margin:4mm 0; border-left:3px solid var(--text); padding:1px 10px; break-inside:avoid; }
.callout { display:grid; grid-template-columns:28px 1fr; gap:8px; padding:10px 12px !important;
  margin:4mm 0; break-inside:avoid; }
.callout-icon { padding-top:1px; }
.callout-content > :first-child { margin-top:0; }
.callout-content > :last-child { margin-bottom:0; }
hr { border:0; border-top:1px solid var(--border); margin:6mm 0; }
.code-block { position:relative; margin:4mm 0; background:var(--surface); border-radius:4px;
  padding:10px 12px; break-inside:avoid; }
.code-language { color:var(--muted); font-size:10px; text-align:right; margin-bottom:4px; }
pre { margin:0; white-space:pre-wrap; overflow-wrap:anywhere; }
code,.inline-code { font-family:"SFMono-Regular",Consolas,"Liberation Mono",monospace; }
.inline-code { color:#eb5757; background:var(--surface-strong); border-radius:3px; padding:1px 4px; font-size:.9em; }
.equation { margin:4mm 0; text-align:center; font-family:"Times New Roman",serif; font-style:italic; }
.notion-image { margin:5mm 0; break-inside:avoid; }
.notion-image img { display:block; max-width:100%; max-height:175mm; object-fit:contain; margin:auto; border-radius:2px; }
figcaption { color:var(--secondary); font-size:11px; text-align:center; margin-top:4px; }
.table-wrap { width:100%; overflow:hidden; margin:4mm 0; }
table { width:100%; border-collapse:collapse; font-size:12px; break-inside:auto; }
tr { break-inside:avoid; }
th,td { border:1px solid var(--border); padding:6px 8px; text-align:left; vertical-align:top; }
th { background:var(--surface-strong); font-weight:600; }
.columns { display:flex; gap:16px; align-items:flex-start; margin:3mm 0; }
.column { min-width:0; flex:1; }
.toggle { margin:2px 0; }
.toggle > summary { cursor:default; list-style-position:outside; margin-left:18px; }
.heading-toggle > summary { list-style:none; }
.heading-toggle > summary::-webkit-details-marker { display:none; }
.child-page { display:flex; gap:7px; align-items:center; padding:5px 4px; margin:2px 0; font-weight:500; }
.child-page-icon { color:var(--secondary); }
.bookmark { display:grid; grid-template-columns:24px 1fr; gap:7px; align-items:center; border:1px solid var(--border);
  border-radius:4px; padding:9px 11px; margin:4mm 0; color:var(--text); break-inside:avoid; }
.bookmark-icon { color:var(--secondary); }
.rich-emoji { width:1.2em; height:1.2em; object-fit:contain; vertical-align:-.22em; }
.unsupported,.missing-asset,.toc-label { color:var(--secondary); background:var(--surface); border-radius:4px;
  padding:7px 9px; margin:3mm 0; font-size:12px; }
.meeting-notes { border:1px solid var(--border); border-radius:6px; padding:10px 12px; margin:4mm 0; }
.empty-page { color:var(--muted); font-style:italic; }
html[data-theme="dark"] .block-gray-bg, html[data-theme="dark"] .rt-gray-bg { background:#2f2f2f; }
html[data-theme="dark"] .block-brown-bg, html[data-theme="dark"] .rt-brown-bg { background:#4a3228; }
html[data-theme="dark"] .block-orange-bg, html[data-theme="dark"] .rt-orange-bg { background:#5c3b23; }
html[data-theme="dark"] .block-yellow-bg, html[data-theme="dark"] .rt-yellow-bg { background:#564b30; }
html[data-theme="dark"] .block-green-bg, html[data-theme="dark"] .rt-green-bg { background:#243d30; }
html[data-theme="dark"] .block-blue-bg, html[data-theme="dark"] .rt-blue-bg { background:#143a4e; }
html[data-theme="dark"] .block-purple-bg, html[data-theme="dark"] .rt-purple-bg { background:#3c2d49; }
html[data-theme="dark"] .block-pink-bg, html[data-theme="dark"] .rt-pink-bg { background:#4e2c3c; }
html[data-theme="dark"] .block-red-bg, html[data-theme="dark"] .rt-red-bg { background:#522e2a; }
""".replace("__PAGE_FONT_STACK__", page_font_stack) + "\n".join(color_rules)
