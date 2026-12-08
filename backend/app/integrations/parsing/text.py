"""Text out of a PDF or a .docx, deterministically and without the network.

Each piece of text comes back as a `Fragment` with a kind and a number — a PDF page, a
DOCX paragraph — so an extraction can record *where* a value was found and a reviewer can
go and look. That is the whole reason the text is not returned as one string.

Two things this deliberately does not do:

* **No OCR.** A scanned PDF has no text layer, and no OCR provider has been chosen. Such a
  file comes back with no fragments and `note` saying so, so the caller falls back to
  manual entry (the AI hard rule: never a silent default). It is not an error, because a
  scan is a perfectly ordinary tender document.
* **No interpretation.** Which line is the liquidated-damages clause is a question for
  `ai_gateway` or a person. Here a paragraph is a paragraph.

A .docx is a zip of XML, so it is read with the standard library and the same guards as
`app.core.sheets`: an unpacked part that swells is refused, and a part carrying a document
type or entity declaration is refused before any parsing, because that is how an XML file
attacks the program reading it. Only `word/document.xml` is read; headers, footers,
footnotes, comments and tracked changes are not, and `note` says so when the file has them.

A PDF is read with `pypdf` (pure Python, no network). Hand-rolling this was the other
option and was rejected: real tender PDFs use subset-encoded fonts, and an extractor that
quietly returns mangled characters for them is worse than no extractor.
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree

from app.core.sheets import read_table

METHOD = "deterministic"

MAX_FRAGMENTS = 2000
MAX_CHARACTERS = 2_000_000
# A part of a .docx that swells on unpacking is refused, as in app.core.sheets.
MAX_UNPACKED_BYTES = 40 * 1024 * 1024
DOCTYPE = re.compile(rb"<!(?:DOCTYPE|ENTITY)", re.IGNORECASE)

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
DOCUMENT_PART = "word/document.xml"
# Parts whose text is not read; named in `note` so a reviewer knows what was skipped.
EXTRA_PARTS = {
    "header": "word/header",
    "footer": "word/footer",
    "footnote": "word/footnotes.xml",
    "endnote": "word/endnotes.xml",
    "comment": "word/comments.xml",
}

PDF_FORMAT = "pdf"
DOCX_FORMAT = "docx"
SHEET_FORMAT = "sheet"
NO_TEXT_NOTE = (
    "No text layer: this file holds images of text (a scan), so nothing could be read."
    " Someone has to enter the values by hand; no OCR provider is configured."
)


class InvalidDocument(ValueError):
    """The file cannot be read as a document of the format it claims."""


@dataclass(frozen=True)
class Fragment:
    """One addressable piece of a document.

    `kind` is "page" for a PDF and "paragraph" for a .docx, because a .docx has no pages
    until something renders it and inventing page numbers would make a source reference
    point at nothing.
    """

    kind: str
    number: int  # 1-based, in reading order
    text: str


@dataclass(frozen=True)
class ParsedText:
    """What a document says. `method` is always deterministic: no model was involved."""

    format: str
    fragments: tuple[Fragment, ...]
    truncated: bool = False
    note: str = ""
    method: str = METHOD

    @property
    def text(self) -> str:
        return "\n\n".join(f.text for f in self.fragments)

    @property
    def characters(self) -> int:
        return sum(len(f.text) for f in self.fragments)

    @property
    def has_text(self) -> bool:
        """False for a scan, an empty file, or a PDF whose pages hold only images."""
        return any(f.text.strip() for f in self.fragments)


def _collect(pieces: list[tuple[str, str]], fmt: str, notes: list[str]) -> ParsedText:
    """Build the result, dropping empty pieces but keeping each kept piece's own number."""
    fragments: list[Fragment] = []
    truncated = False
    characters = 0
    for number, (kind, text) in enumerate(pieces, start=1):
        cleaned = text.strip()
        if not cleaned:
            continue
        if len(fragments) >= MAX_FRAGMENTS or characters + len(cleaned) > MAX_CHARACTERS:
            truncated = True
            break
        characters += len(cleaned)
        fragments.append(Fragment(kind, number, cleaned))
    if truncated:
        notes.append(
            f"Only the first {len(fragments)} {pieces[0][0] if pieces else 'part'}s with text"
            " were read; the document is longer than this reader takes."
        )
    if not fragments and fmt == PDF_FORMAT:
        notes.append(NO_TEXT_NOTE)
    return ParsedText(fmt, tuple(fragments), truncated, " ".join(notes))


# -- .docx ------------------------------------------------------------------------------


def _unpack(archive: zipfile.ZipFile, name: str) -> bytes:
    if archive.getinfo(name).file_size > MAX_UNPACKED_BYTES:
        raise InvalidDocument("the document is too large when unpacked")
    return archive.read(name)


def _parse_xml(raw: bytes) -> ElementTree.Element:
    if DOCTYPE.search(raw):
        raise InvalidDocument("the document contains XML declarations that are not allowed")
    return ElementTree.fromstring(raw)  # noqa: S314 - declarations refused above


def _paragraph_text(paragraph: ElementTree.Element) -> str:
    """The text of one paragraph, with tabs and line breaks kept as spacing.

    A run can be split anywhere by spell-check state or formatting, so the pieces are
    joined with nothing between them; Word's own text is in the `w:t` elements.
    """
    out: list[str] = []
    for node in paragraph.iter():
        if node.tag == f"{W}t":
            out.append(node.text or "")
        elif node.tag == f"{W}tab":
            out.append("\t")
        elif node.tag in (f"{W}br", f"{W}cr"):
            out.append("\n")
    return "".join(out)


def read_docx(data: bytes) -> ParsedText:
    """Paragraphs of a .docx, in reading order. Table cells are paragraphs too, because
    `w:p` inside a `w:tbl` is what Word stores; a clause in a table is still a clause."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError) as exc:
        raise InvalidDocument("the file is not a .docx (it is not a zip)") from exc
    with archive:
        names = set(archive.namelist())
        if DOCUMENT_PART not in names:
            raise InvalidDocument("the file is not a .docx (no word/document.xml)")
        root = _parse_xml(_unpack(archive, DOCUMENT_PART))
        skipped = sorted(
            label
            for label, prefix in EXTRA_PARTS.items()
            if any(n.startswith(prefix) for n in names)
        )
    pieces = [("paragraph", _paragraph_text(p)) for p in root.iter(f"{W}p")]
    notes: list[str] = []
    if skipped:
        notes.append(
            "Not read: " + ", ".join(f"{s}s" for s in skipped) + " — only the body text is."
        )
    return _collect(pieces, DOCX_FORMAT, notes)


# -- PDF --------------------------------------------------------------------------------


def read_pdf(data: bytes) -> ParsedText:
    """Text per page of a PDF. A page with no text layer is left out, and a file with no
    text at all says so in `note` rather than coming back as an empty string."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
    except (PdfReadError, OSError, ValueError) as exc:
        raise InvalidDocument("the file cannot be read as a PDF") from exc
    if reader.is_encrypted:
        # An owner password with an empty user password is the common "printing locked"
        # case and opens; a real password is not ours to break.
        try:
            opened = reader.decrypt("")
        except (NotImplementedError, PdfReadError) as exc:
            raise InvalidDocument("this PDF is encrypted with a method we cannot open") from exc
        if not opened:
            raise InvalidDocument("this PDF needs a password")
    pieces: list[tuple[str, str]] = []
    failed = 0
    for page in reader.pages:
        try:
            pieces.append(("page", page.extract_text() or ""))
        except Exception:  # one bad page must not lose the whole document
            pieces.append(("page", ""))
            failed += 1
    notes: list[str] = []
    if failed:
        notes.append(f"{failed} page(s) could not be read and were left out.")
    return _collect(pieces, PDF_FORMAT, notes)


def read_text(data: bytes, filename: str) -> ParsedText:
    """Read a document by what its name says it is. The caller holds the bytes already —
    `documents.public.read_bytes` — so nothing is fetched here."""
    lowered = filename.strip().lower()
    if lowered.endswith(".pdf"):
        return read_pdf(data)
    if lowered.endswith(".docx"):
        return read_docx(data)
    raise InvalidDocument(f"{filename!r} is not a PDF or a .docx")


# -- CSV and .xlsx ----------------------------------------------------------------------


def read_sheet(data: bytes, filename: str) -> ParsedText:
    """A CSV or .xlsx as addressable text: one fragment per row, `kind = "row"`.

    The rows themselves come from `app.core.sheets.read_table`, the same reader the BOQ
    import and the Material Master use, so a spreadsheet is parsed one way in this system.

    A caller that wants the *values* should use `read_table` and keep the columns. This
    exists because a quotation often arrives as a spreadsheet, and a reader that only took
    PDFs would silently ignore it. Each row is rendered `column: value; column: value`,
    empty cells left out, which keeps the column names next to the figures they belong to.
    """
    rows = read_table(data, filename)
    pieces = [
        ("row", "; ".join(f"{name}: {value}" for name, value in row.items() if value.strip()))
        for row in rows
    ]
    notes: list[str] = []
    if not pieces:
        notes.append("The sheet has column names but no rows.")
    return _collect(pieces, SHEET_FORMAT, notes)


def read_any(data: bytes, filename: str) -> ParsedText:
    """Whatever this system accepts as a readable document: PDF, .docx, CSV or .xlsx.

    `read_text` is the narrower door (PDF and .docx only) and stays, because a caller that
    wants prose should not be handed a spreadsheet by accident.
    """
    lowered = filename.strip().lower()
    if lowered.endswith((".csv", ".xlsx")):
        return read_sheet(data, filename)
    return read_text(data, filename)
