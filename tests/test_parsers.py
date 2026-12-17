import io

import pytest
from docx import Document

from artha_brain.ingestion.parsers import MIME_DOCX, MIME_PDF, MIME_TXT, clean_text, parse


def make_docx() -> bytes:
    doc = Document()
    doc.add_paragraph("Intro paragraph before any heading.")
    doc.add_heading("Architecture", level=1)
    doc.add_paragraph("Qlik Replicate publishes changes to Kafka.")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Component", "Version"
    table.cell(1, 0).text, table.cell(1, 1).text = "Kafka", "3.9"
    doc.add_heading("Issues", level=1)
    doc.add_paragraph("Latency grew during month-end.")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def make_pdf() -> bytes:
    fpdf = pytest.importorskip("fpdf")  # dev-only dependency
    pdf = fpdf.FPDF()
    for text in ("Page one: Tableau dashboard.", "Page two: refresh schedule."):
        pdf.add_page()
        pdf.set_font("Helvetica", size=12)
        pdf.cell(0, 10, text)
    return bytes(pdf.output())


def test_docx_sections_follow_headings_and_keep_tables_in_order():
    sections = parse(make_docx(), MIME_DOCX)
    assert [s.heading for s in sections] == [None, "Architecture", "Issues"]
    arch = sections[1].text
    assert "Qlik Replicate" in arch
    assert "Component | Version" in arch and "Kafka | 3.9" in arch
    assert arch.index("Qlik") < arch.index("Component")


def test_pdf_sections_are_pages():
    sections = parse(make_pdf(), MIME_PDF)
    assert [s.page for s in sections] == [1, 2]
    assert "Tableau" in sections[0].text


def test_txt_and_cleaning():
    sections = parse("Line\u00a0one  \r\n\r\n\r\n\r\nLine two".encode("utf-8"), MIME_TXT)
    assert sections[0].text == "Line one\n\nLine two"
    assert clean_text("a \n\n\n\n b") == "a\n\nb"
