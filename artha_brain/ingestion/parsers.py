"""Text extraction for the supported document types.

Each parser returns a list of Sections: a piece of text plus where it came from
(heading for DOCX / Google Docs, page number for PDF). The chunker never merges text
across sections, so every chunk can cite a heading or a page.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass

MIME_PDF = "application/pdf"
MIME_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MIME_GDOC = "application/vnd.google-apps.document"
MIME_TXT = "text/plain"


@dataclass
class Section:
    text: str
    heading: str | None = None
    page: int | None = None


class UnsupportedDocument(Exception):
    pass


def clean_text(text: str) -> str:
    text = text.replace("\u00a0", " ").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def parse_pdf(data: bytes) -> list[Section]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    sections = []
    for number, page in enumerate(reader.pages, start=1):
        text = clean_text(page.extract_text() or "")
        if text:
            sections.append(Section(text=text, page=number))
    if not sections and len(reader.pages) > 0:
        raise UnsupportedDocument("PDF has no extractable text (scanned image?); OCR is out of scope")
    return sections


def parse_docx(data: bytes) -> list[Section]:
    """Paragraphs and tables in document order, grouped under the nearest heading."""
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(io.BytesIO(data))
    sections: list[Section] = []
    heading: str | None = None
    buffer: list[str] = []

    def flush() -> None:
        text = clean_text("\n\n".join(buffer))
        if text:
            sections.append(Section(text=text, heading=heading))
        buffer.clear()

    for block in doc.element.body.iterchildren():
        tag = block.tag.rsplit("}", 1)[-1]
        if tag == "p":
            para = Paragraph(block, doc)
            text = para.text.strip()
            style = (para.style.name if para.style is not None else "") or ""
            if style.startswith("Heading") or style == "Title":
                if text:
                    flush()
                    heading = text
                continue
            if text:
                buffer.append(text)
        elif tag == "tbl":
            rows = []
            for row in Table(block, doc).rows:
                cells = []
                for cell in row.cells:
                    value = " ".join(cell.text.split())
                    if not cells or cells[-1] != value:   # merged cells repeat their text
                        cells.append(value)
                if any(cells):
                    rows.append(" | ".join(cells))
            if rows:
                buffer.append("\n".join(rows))
    flush()
    return sections


def parse_txt(data: bytes) -> list[Section]:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    text = clean_text(text)
    return [Section(text=text)] if text else []


def parse(data: bytes, mime_type: str) -> list[Section]:
    """Google Docs are exported as DOCX by the Drive client, so they use the DOCX parser."""
    if mime_type == MIME_PDF:
        return parse_pdf(data)
    if mime_type in (MIME_DOCX, MIME_GDOC):
        return parse_docx(data)
    if mime_type == MIME_TXT:
        return parse_txt(data)
    raise UnsupportedDocument(f"unsupported type {mime_type}")
