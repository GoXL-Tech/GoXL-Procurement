"""Deterministic parsing (Y5): what a document says, with no model involved.

The point of every test here is that nothing is guessed. A figure comes out as the file
spelled it, a page keeps its number so an extraction can say where a value came from, and a
file with nothing to read says so instead of returning an empty string that a caller could
read as "the document is blank".
"""

from __future__ import annotations

import io
import zipfile

import pytest

from app.integrations import parsing

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def pdf(pages: list[str]) -> bytes:
    """A small, real PDF: one page per string, each with that text in Helvetica.

    Built here rather than kept as a fixture file so a test can say exactly what is on which
    page, and so the xref offsets are right - pypdf is lenient, but a broken file would make
    a failure here mean nothing.
    """
    objs: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(len(pages)))}]"
        f" /Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, body in enumerate(pages):
        objs.append(
            b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 3 0 R >> >>"
            b" /MediaBox [0 0 595 842] /Contents " + f"{5 + 2 * i} 0 R >>".encode()
        )
        stream = f"BT /F1 12 Tf 72 700 Td ({body}) Tj ET".encode()
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    out = bytearray(b"%PDF-1.7\n")
    offsets: list[int] = []
    for n, obj in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n".encode()
    out += f"startxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def docx(paragraphs: list[str], *, extra_parts: tuple[str, ...] = ()) -> bytes:
    body = "".join(
        "<w:p>" + "".join(f'<w:r><w:t xml:space="preserve">{p}</w:t></w:r>') + "</w:p>"
        for p in paragraphs
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr(
            "word/document.xml",
            f'<?xml version="1.0"?><w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>',
        )
        for part in extra_parts:
            z.writestr(part, f'<?xml version="1.0"?><w:p xmlns:w="{W}"/>')
    return buf.getvalue()


# -- PDF --------------------------------------------------------------------------------


def test_pdf_text_keeps_its_page_number() -> None:
    parsed = parsing.read_pdf(pdf(["Completion period: 18 months", "LD 0.5% per week"]))
    assert parsed.format == "pdf"
    assert parsed.method == "deterministic"
    assert [(f.kind, f.number) for f in parsed.fragments] == [("page", 1), ("page", 2)]
    assert "18 months" in parsed.fragments[0].text
    assert parsed.has_text and not parsed.truncated and parsed.note == ""
    assert parsed.characters == sum(len(f.text) for f in parsed.fragments)


def test_a_page_with_no_text_is_left_out_but_the_others_keep_their_numbers() -> None:
    """A tender pack where page 2 is a scanned drawing: pages 1 and 3 are still addressable
    by their real numbers, because a source reference that pointed at "page 2" when it meant
    the third page would send a reviewer to the wrong clause."""
    parsed = parsing.read_pdf(pdf(["Clause 1", "", "Clause 3"]))
    assert [(f.number, f.text) for f in parsed.fragments] == [(1, "Clause 1"), (3, "Clause 3")]


def test_a_scan_says_so_rather_than_returning_nothing() -> None:
    parsed = parsing.read_pdf(pdf(["", ""]))
    assert parsed.fragments == ()
    assert not parsed.has_text
    assert "no text layer" in parsed.note.lower()
    assert "by hand" in parsed.note


def test_a_file_that_is_not_a_pdf_is_refused() -> None:
    with pytest.raises(parsing.InvalidDocument):
        parsing.read_pdf(b"not a pdf at all")


# -- .docx ------------------------------------------------------------------------------


def test_docx_paragraphs_are_numbered() -> None:
    parsed = parsing.read_docx(docx(["Scope of work", "", "Payment terms: 30 days"]))
    assert parsed.format == "docx"
    assert [(f.kind, f.number, f.text) for f in parsed.fragments] == [
        ("paragraph", 1, "Scope of work"),
        ("paragraph", 3, "Payment terms: 30 days"),
    ]


def test_docx_names_the_parts_it_did_not_read() -> None:
    """Headers and footnotes often carry the page-wise conditions. They are not read, so the
    result says which parts exist and were skipped rather than letting a reviewer assume the
    whole file was covered."""
    parsed = parsing.read_docx(
        docx(["Body"], extra_parts=("word/header1.xml", "word/footnotes.xml"))
    )
    assert "header" in parsed.note and "footnote" in parsed.note


def test_docx_with_a_document_type_declaration_is_refused_before_parsing() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr(
            "word/document.xml",
            '<!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>'
            f'<w:document xmlns:w="{W}"><w:body><w:p><w:r><w:t>&e;</w:t></w:r>'
            "</w:p></w:body></w:document>",
        )
    with pytest.raises(parsing.InvalidDocument, match="XML declarations that are not allowed"):
        parsing.read_docx(buf.getvalue())


def test_a_docx_without_a_document_part_is_refused() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
    with pytest.raises(parsing.InvalidDocument):
        parsing.read_docx(buf.getvalue())


# -- CSV and .xlsx ----------------------------------------------------------------------


def test_a_sheet_becomes_one_fragment_per_row_with_its_column_names() -> None:
    """A quotation arrives as a spreadsheet as often as a PDF. The column name stays next to
    the figure, so "405.00" is not handed on as a bare number with no idea what it is."""
    data = b"item,qty,rate\ncement,4000,405.00\nsteel,,\n"
    parsed = parsing.read_sheet(data, "quote.csv")
    assert parsed.format == "sheet"
    assert [(f.kind, f.number) for f in parsed.fragments] == [("row", 1), ("row", 2)]
    assert parsed.fragments[0].text == "item: cement; qty: 4000; rate: 405.00"
    # The empty cells of the second row are left out, not reported as zero or "".
    assert parsed.fragments[1].text == "item: steel"


def test_read_any_dispatches_on_the_file_name() -> None:
    assert parsing.read_any(pdf(["a"]), "tender.PDF").format == "pdf"
    assert parsing.read_any(docx(["a"]), "scope.docx").format == "docx"
    assert parsing.read_any(b"a,b\n1,2\n", "boq.csv").format == "sheet"
    with pytest.raises(parsing.InvalidDocument):
        parsing.read_any(b"\x00\x01", "photo.png")


def test_read_table_is_the_same_reader_the_imports_use() -> None:
    """Re-exported, not reimplemented: a caller that wants the values keeps the columns."""
    assert parsing.read_table(b"item,qty\ncement,10\n", "boq.csv") == [
        {"item": "cement", "qty": "10"}
    ]


# -- limits -----------------------------------------------------------------------------


def test_a_document_longer_than_the_reader_takes_says_it_was_cut() -> None:
    long_file = docx([f"Clause {i}" for i in range(parsing.MAX_FRAGMENTS + 50)])
    parsed = parsing.read_docx(long_file)
    assert len(parsed.fragments) == parsing.MAX_FRAGMENTS
    assert parsed.truncated
    assert "were read" in parsed.note


def test_a_sheet_with_more_rows_than_the_sheet_reader_takes_is_refused() -> None:
    """`read_table` caps a sheet at 2000 rows and refuses a longer one, the same rule the
    BOQ import has always had. `read_sheet` does not loosen it: a half-read price list is
    worse than a refused one."""
    rows = b"n\n" + b"".join(b"%d\n" % i for i in range(3000))
    with pytest.raises(parsing.InvalidSheet, match="rows in one sheet"):
        parsing.read_sheet(rows, "long.csv")
