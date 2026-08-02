from __future__ import annotations

import html
import io
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterable, TYPE_CHECKING

from PIL import Image as PILImage
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    HRFlowable,
    Image,
    KeepTogether,
    LongTable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
    XPreformatted,
)

if TYPE_CHECKING:
    from .exporter import PageDocument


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


class PDFRenderer:
    def __init__(self, *, font_path: str | None = None, include_properties: bool = True):
        self.include_properties = include_properties
        self.font_name = self._register_font(font_path)
        self.styles = self._make_styles()
        self.page_width = A4[0] - 40 * mm
        self._warnings: list[str] = []

    @staticmethod
    def _register_font(font_path: str | None) -> str:
        candidates = [Path(font_path).expanduser()] if font_path else [
            # macOS
            Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
            Path("/System/Library/Fonts/Hiragino Sans GB.ttc"),
            Path("/System/Library/Fonts/STHeiti Medium.ttc"),
            # Linux distributions with Noto CJK installed
            Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
            Path("/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf"),
            Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
            # Windows
            Path("C:/Windows/Fonts/msyh.ttc"),
            Path("C:/Windows/Fonts/simhei.ttf"),
        ]
        if font_path and not candidates[0].exists():
            raise FileNotFoundError(f"Font file not found: {candidates[0]}")
        for path in candidates:
            if not path.exists():
                continue
            try:
                pdfmetrics.registerFont(
                    TTFont("NotionExportFont", str(path), subfontIndex=0)
                )
                # Reuse the regular face for markup variants when only one CJK
                # font file is available. This keeps every glyph embedded.
                pdfmetrics.registerFontFamily(
                    "NotionExportFont",
                    normal="NotionExportFont",
                    bold="NotionExportFont",
                    italic="NotionExportFont",
                    boldItalic="NotionExportFont",
                )
                return "NotionExportFont"
            except Exception:
                if font_path:
                    raise
        name = "STSong-Light"
        try:
            pdfmetrics.getFont(name)
        except KeyError:
            pdfmetrics.registerFont(UnicodeCIDFont(name))
        return name

    def _make_styles(self) -> dict[str, ParagraphStyle]:
        base = getSampleStyleSheet()
        body = ParagraphStyle(
            "NotionBody",
            parent=base["BodyText"],
            fontName=self.font_name,
            fontSize=10.5,
            leading=17,
            textColor=colors.HexColor("#37352F"),
            spaceAfter=3 * mm,
            splitLongWords=True,
        )
        return {
            "body": body,
            "title": ParagraphStyle(
                "NotionTitle",
                parent=body,
                fontSize=25,
                leading=32,
                spaceAfter=5 * mm,
                keepWithNext=True,
            ),
            "meta": ParagraphStyle(
                "NotionMeta",
                parent=body,
                fontSize=8,
                leading=11,
                textColor=colors.HexColor("#787774"),
                spaceAfter=5 * mm,
            ),
            "h1": ParagraphStyle(
                "NotionH1", parent=body, fontSize=19, leading=25, spaceBefore=6 * mm,
                spaceAfter=2.5 * mm, keepWithNext=True,
            ),
            "h2": ParagraphStyle(
                "NotionH2", parent=body, fontSize=15, leading=21, spaceBefore=5 * mm,
                spaceAfter=2 * mm, keepWithNext=True,
            ),
            "h3": ParagraphStyle(
                "NotionH3", parent=body, fontSize=12.5, leading=18, spaceBefore=4 * mm,
                spaceAfter=1.5 * mm, keepWithNext=True,
            ),
            "small": ParagraphStyle(
                "NotionSmall", parent=body, fontSize=8.5, leading=12,
                textColor=colors.HexColor("#787774"),
            ),
            "code": ParagraphStyle(
                "NotionCode", parent=body, fontSize=8.5, leading=12,
                leftIndent=4 * mm, rightIndent=4 * mm, borderPadding=4 * mm,
                borderColor=colors.HexColor("#E9E9E7"), borderWidth=0.5,
                backColor=colors.HexColor("#F7F6F3"), spaceBefore=2 * mm,
                spaceAfter=4 * mm,
            ),
        }

    def render(self, document: "PageDocument", destination: Path) -> list[str]:
        self._warnings = []
        story: list[Any] = []
        icon = document.page.get("icon") or {}
        title_prefix = icon.get("emoji", "") if icon.get("type") == "emoji" else ""
        title = f"{title_prefix} {document.title}".strip()
        story.append(Paragraph(html.escape(title), self.styles["title"]))
        meta_parts = []
        if document.page.get("last_edited_time"):
            meta_parts.append(f"Last edited: {html.escape(document.page['last_edited_time'])}")
        if document.page.get("url"):
            url = html.escape(document.page["url"], quote=True)
            meta_parts.append(f'<link href="{url}" color="#337EA9">Open in Notion</link>')
        if meta_parts:
            story.append(Paragraph(" &nbsp;|&nbsp; ".join(meta_parts), self.styles["meta"]))

        if self.include_properties:
            property_table = self._properties_table(document.page.get("properties", {}))
            if property_table:
                story.extend([property_table, Spacer(1, 5 * mm)])

        story.extend(self._render_blocks(document.blocks, depth=0))
        if not document.blocks:
            story.append(Paragraph("(This page has no content blocks.)", self.styles["small"]))

        def footer(canvas: Any, doc: Any) -> None:
            canvas.saveState()
            canvas.setFont(self.font_name, 8)
            canvas.setFillColor(colors.HexColor("#9B9A97"))
            canvas.drawString(20 * mm, 12 * mm, document.title[:60])
            canvas.drawRightString(A4[0] - 20 * mm, 12 * mm, str(doc.page))
            canvas.restoreState()

        pdf = SimpleDocTemplate(
            str(destination),
            pagesize=A4,
            leftMargin=20 * mm,
            rightMargin=20 * mm,
            topMargin=20 * mm,
            bottomMargin=20 * mm,
            title=document.title,
            author="Notion batch exporter",
            subject=document.page.get("url", ""),
        )
        pdf.build(story, onFirstPage=footer, onLaterPages=footer)
        return list(self._warnings)

    def _properties_table(self, properties: dict[str, Any]) -> Table | None:
        rows: list[list[Any]] = []
        for name, prop in properties.items():
            if prop.get("type") == "title":
                continue
            value = property_text(prop)
            if value:
                rows.append(
                    [
                        Paragraph(html.escape(name), self.styles["small"]),
                        Paragraph(html.escape(value).replace("\n", "<br/>"), self.styles["small"]),
                    ]
                )
        if not rows:
            return None
        table = Table(rows, colWidths=[42 * mm, self.page_width - 42 * mm], hAlign="LEFT")
        table.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F7F6F3")),
                    ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#E9E9E7")),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        return table

    def _render_blocks(self, blocks: Iterable[dict[str, Any]], *, depth: int) -> list[Any]:
        flowables: list[Any] = []
        number = 0
        for block in blocks:
            block_type = block.get("type", "unsupported")
            data = block.get(block_type, {}) or {}
            rich_text = data.get("rich_text", [])
            children = block.get("_children", [])
            if block_type == "numbered_list_item":
                number += 1
            else:
                number = 0

            if block_type == "paragraph":
                markup = rich_text_markup(rich_text)
                if markup:
                    flowables.append(Paragraph(markup, self._indented_style(depth)))
            elif block_type in {"heading_1", "heading_2", "heading_3", "heading_4"}:
                key = {"heading_1": "h1", "heading_2": "h2", "heading_3": "h3", "heading_4": "h3"}[block_type]
                flowables.append(Paragraph(rich_text_markup(rich_text) or " ", self.styles[key]))
            elif block_type in {"bulleted_list_item", "numbered_list_item", "to_do"}:
                if block_type == "bulleted_list_item":
                    marker = "•"
                elif block_type == "numbered_list_item":
                    marker = f"{number}."
                else:
                    marker = "[x]" if data.get("checked") else "[ ]"
                style = self._indented_style(depth + 1)
                flowables.append(Paragraph(rich_text_markup(rich_text) or " ", style, bulletText=marker))
            elif block_type == "quote":
                content = Paragraph(rich_text_markup(rich_text) or " ", self.styles["body"])
                table = Table([[content]], colWidths=[self.page_width - depth * 7 * mm])
                table.setStyle(TableStyle([
                    ("LINEBEFORE", (0, 0), (0, -1), 2, colors.HexColor("#37352F")),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]))
                flowables.extend([table, Spacer(1, 3 * mm)])
            elif block_type == "callout":
                icon = data.get("icon") or {}
                prefix = icon.get("emoji", "") if icon.get("type") == "emoji" else ""
                content = Paragraph(
                    html.escape(prefix + " ") + (rich_text_markup(rich_text) or " "),
                    self.styles["body"],
                )
                table = Table([[content]], colWidths=[self.page_width - depth * 7 * mm])
                table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F7F6F3")),
                    ("BOX", (0, 0), (-1, -1), 0.35, colors.HexColor("#E9E9E7")),
                    ("LEFTPADDING", (0, 0), (-1, -1), 9),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 9),
                    ("TOPPADDING", (0, 0), (-1, -1), 7),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                ]))
                flowables.extend([table, Spacer(1, 3 * mm)])
            elif block_type == "divider":
                flowables.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#E9E9E7"), spaceBefore=3 * mm, spaceAfter=4 * mm))
            elif block_type == "code":
                code = "".join(item.get("plain_text", "") for item in rich_text)
                language = data.get("language")
                chunk: list[Any] = []
                if language and language != "plain text":
                    chunk.append(Paragraph(html.escape(language), self.styles["small"]))
                chunk.append(XPreformatted(html.escape(code), self.styles["code"]))
                flowables.append(KeepTogether(chunk))
            elif block_type == "equation":
                expression = data.get("expression", "")
                flowables.append(Paragraph(f"<i>{html.escape(expression)}</i>", self._indented_style(depth)))
            elif block_type == "image":
                image_flowables = self._image(data, rich_text)
                flowables.extend(image_flowables)
            elif block_type == "table":
                rendered = self._table(children, bool(data.get("has_column_header")))
                if rendered:
                    flowables.extend([rendered, Spacer(1, 4 * mm)])
                children = []
            elif block_type == "child_page":
                child_title = data.get("title", "Untitled")
                flowables.append(Paragraph(f"↳ {html.escape(child_title)}", self.styles["body"]))
            elif block_type in {"bookmark", "embed", "video", "audio", "pdf", "file", "link_preview"}:
                url = extract_url(data)
                caption = rich_text_markup(data.get("caption", []))
                label = caption or html.escape(url or f"[{block_type}]")
                if url:
                    safe_url = html.escape(url, quote=True)
                    label = f'<link href="{safe_url}" color="#337EA9">{label}</link>'
                flowables.append(Paragraph(label, self.styles["body"]))
            elif block_type in {"column", "column_list", "toggle", "synced_block", "template"}:
                if rich_text:
                    flowables.append(Paragraph(rich_text_markup(rich_text), self.styles["body"]))
            elif block_type in {"breadcrumb", "table_of_contents"}:
                pass
            elif block_type == "table_row":
                pass
            else:
                self._warnings.append(f"Unsupported block type '{block_type}' ({block.get('id', '?')})")
                flowables.append(Paragraph(f"[{html.escape(block_type)}]", self.styles["small"]))

            if children:
                flowables.extend(self._render_blocks(children, depth=min(depth + 1, 6)))
        return flowables

    def _indented_style(self, depth: int) -> ParagraphStyle:
        return ParagraphStyle(
            f"NotionIndented{depth}",
            parent=self.styles["body"],
            leftIndent=min(depth, 6) * 7 * mm,
            firstLineIndent=0,
        )

    def _image(self, data: dict[str, Any], rich_text: list[dict[str, Any]]) -> list[Any]:
        url = extract_url(data)
        if not url:
            return [Paragraph("[image without URL]", self.styles["small"])]
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "notion-batch-exporter/0.1"})
            with urllib.request.urlopen(request, timeout=45) as response:
                payload = response.read()
            with PILImage.open(io.BytesIO(payload)) as source:
                width, height = source.size
            ratio = min(self.page_width / width, 118 * mm / height, 1.0)
            picture = Image(io.BytesIO(payload), width=width * ratio, height=height * ratio)
            picture.hAlign = "LEFT"
            result: list[Any] = [picture]
            caption = rich_text_markup(data.get("caption", rich_text))
            if caption:
                caption_style = ParagraphStyle("ImageCaption", parent=self.styles["small"], alignment=TA_CENTER)
                result.append(Paragraph(caption, caption_style))
            result.append(Spacer(1, 4 * mm))
            return result
        except (OSError, urllib.error.URLError) as exc:
            self._warnings.append(f"Could not download image {url}: {exc}")
            safe_url = html.escape(url, quote=True)
            return [Paragraph(f'<link href="{safe_url}">[image]</link>', self.styles["small"])]

    def _table(self, rows: list[dict[str, Any]], has_header: bool) -> LongTable | None:
        cells: list[list[Any]] = []
        for row in rows:
            if row.get("type") != "table_row":
                continue
            raw_cells = row.get("table_row", {}).get("cells", [])
            cells.append([
                Paragraph(rich_text_markup(cell) or " ", self.styles["small"])
                for cell in raw_cells
            ])
        if not cells:
            return None
        column_count = max(len(row) for row in cells)
        for row in cells:
            row.extend([Paragraph(" ", self.styles["small"])] * (column_count - len(row)))
        table = LongTable(
            cells,
            colWidths=[self.page_width / column_count] * column_count,
            repeatRows=1 if has_header else 0,
            hAlign="LEFT",
        )
        commands: list[tuple[Any, ...]] = [
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D3D1CB")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]
        if has_header:
            commands.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F1F1EF")))
        table.setStyle(TableStyle(commands))
        return table


def rich_text_markup(items: Iterable[dict[str, Any]]) -> str:
    chunks: list[str] = []
    for item in items:
        text = html.escape(str(item.get("plain_text", ""))).replace("\n", "<br/>")
        annotations = item.get("annotations", {}) or {}
        color = annotations.get("color", "default")
        if color.endswith("_background"):
            text = f'<font backColor="#F1F1EF">{text}</font>'
        elif color in NOTION_COLORS:
            text = f'<font color="{NOTION_COLORS[color]}">{text}</font>'
        if annotations.get("code"):
            text = f'<font backColor="#F1F1EF">{text}</font>'
        if annotations.get("bold"):
            text = f"<b>{text}</b>"
        if annotations.get("italic"):
            text = f"<i>{text}</i>"
        if annotations.get("underline"):
            text = f"<u>{text}</u>"
        if annotations.get("strikethrough"):
            text = f"<strike>{text}</strike>"
        href = item.get("href")
        if href:
            text = f'<link href="{html.escape(href, quote=True)}" color="#337EA9">{text}</link>'
        chunks.append(text)
    return "".join(chunks)


def extract_url(data: dict[str, Any]) -> str:
    block_type = data.get("type")
    if block_type in {"file", "external"}:
        return str((data.get(block_type) or {}).get("url", ""))
    return str(data.get("url", ""))


def property_text(prop: dict[str, Any]) -> str:
    prop_type = prop.get("type", "")
    value = prop.get(prop_type)
    if value is None:
        return ""
    if prop_type in {"rich_text", "title"}:
        return "".join(item.get("plain_text", "") for item in value)
    if prop_type in {"number", "url", "email", "phone_number", "created_time", "last_edited_time"}:
        return str(value)
    if prop_type == "checkbox":
        return "Yes" if value else "No"
    if prop_type in {"select", "status"}:
        return str((value or {}).get("name", ""))
    if prop_type == "multi_select":
        return ", ".join(item.get("name", "") for item in value)
    if prop_type == "date":
        if not value:
            return ""
        start, end = value.get("start", ""), value.get("end")
        return f"{start} - {end}" if end else start
    if prop_type == "people":
        return ", ".join(person.get("name") or person.get("id", "") for person in value)
    if prop_type == "relation":
        return ", ".join(item.get("id", "") for item in value)
    if prop_type == "files":
        return ", ".join(item.get("name", "") for item in value)
    if prop_type == "unique_id":
        prefix = value.get("prefix") or ""
        number = value.get("number")
        return f"{prefix}-{number}" if prefix else str(number)
    if prop_type == "formula":
        formula_type = (value or {}).get("type")
        return str((value or {}).get(formula_type, "")) if formula_type else ""
    if prop_type == "rollup":
        rollup_type = (value or {}).get("type")
        return str((value or {}).get(rollup_type, "")) if rollup_type else ""
    return ""
