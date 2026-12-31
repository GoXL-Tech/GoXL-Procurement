"""Reading an uploaded sheet: CSV, or the first worksheet of an Excel .xlsx file.

Deterministic and dependency-free. An .xlsx file is a zip of XML, so the first worksheet is
read with the standard library; no formulas are worked out, only the value Excel already
saved in the cell. Everything comes back as text, and the caller decides what each column
means, so a number never changes on the way in.

This module keeps its own copy of the reader on purpose: a module may use another module's
code only through that module's public interface (ADR-0007), and a sheet reader is not part
of any module's public interface. Moving one shared reader to the platform is a change to
shared code and is for the platform owner to decide, so it is left alone here.

Limits: the first worksheet only, a header row on the first line, and `MAX_ROWS` rows.

Every row keeps the number a spreadsheet program shows beside it, blank rows included, so a
problem can be found in the file.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
import zlib
from xml.etree import ElementTree

MAX_ROWS = 2000
MAX_COLUMNS = 40
# An uploaded file is at most 5 MB, but a zip can swell when it is unpacked, so each part
# of the workbook is also limited once unpacked.
MAX_UNPACKED_BYTES = 40 * 1024 * 1024
DOCTYPE = re.compile(rb"<!(?:DOCTYPE|ENTITY)", re.IGNORECASE)
SHEET_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
CELL_REF = re.compile(r"^([A-Z]+)")
LAST_EXCEL_ROW = 1_048_576

Row = tuple[int, list[str]]  # its number in the file, and its cells


class InvalidSheet(ValueError):
    """The file cannot be read as a table."""


def _unpack(archive: zipfile.ZipFile, name: str) -> bytes:
    """Read one part of the workbook, refusing a part that swells when unpacked."""
    if archive.getinfo(name).file_size > MAX_UNPACKED_BYTES:
        raise InvalidSheet("the workbook is too large when unpacked")
    return archive.read(name)


def _parse_xml(raw: bytes) -> ElementTree.Element:
    """Parse one part of the workbook.

    A spreadsheet never needs a document type or entity declaration, and those are how an
    XML file attacks the program reading it, so a file carrying one is refused before any
    parsing happens. Nothing outside the file is ever fetched.
    """
    if DOCTYPE.search(raw):
        raise InvalidSheet("the workbook contains XML declarations that are not allowed")
    return ElementTree.fromstring(raw)  # noqa: S314 - declarations refused above


def _header_key(value: str) -> str:
    return "_".join(value.strip().lower().split())


def _rows_to_table(rows: list[Row]) -> list[tuple[int, dict[str, str]]]:
    if not rows:
        raise InvalidSheet("the file is empty")
    header = [_header_key(c) for c in rows[0][1]]
    if not any(header):
        raise InvalidSheet("the first line must name the columns")
    if len(header) > MAX_COLUMNS:
        raise InvalidSheet(f"at most {MAX_COLUMNS} columns")
    body = rows[1:]
    if len(body) > MAX_ROWS:
        raise InvalidSheet(f"at most {MAX_ROWS} rows in one sheet")
    table: list[tuple[int, dict[str, str]]] = []
    for number, row in body:
        if not any(cell.strip() for cell in row):
            continue  # skip a blank line
        cells = {
            name: (row[i].strip() if i < len(row) else "") for i, name in enumerate(header) if name
        }
        table.append((number, cells))
    if not table:
        raise InvalidSheet("the file has no rows under the column names")
    return table


def _read_csv(data: bytes) -> list[Row]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InvalidSheet("the file must be saved as UTF-8 text") from exc
    if "\0" in text:  # not text at all, and the database refuses it
        raise InvalidSheet("the file must be saved as UTF-8 text")
    try:
        # newline="" leaves every kind of line ending to the csv reader.
        return list(enumerate(csv.reader(io.StringIO(text, newline="")), start=1))
    except csv.Error as exc:
        raise InvalidSheet("the file is not a readable CSV file") from exc


def _column_index(reference: str) -> int:
    letters = CELL_REF.match(reference)
    if letters is None:
        return 0
    index = 0
    for char in letters.group(1):
        index = index * 26 + (ord(char) - 64)
    return index - 1


def _row_number(written: str | None, previous: int) -> int:
    """The number Excel shows. It leaves out rows nobody touched, so they cannot be counted."""
    if written and written.isascii() and written.isdigit() and len(written) <= 7:
        number = int(written)
        if previous < number <= LAST_EXCEL_ROW:
            return number
    return previous + 1


def _read_xlsx(data: bytes) -> list[Row]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        names = archive.namelist()
        sheet_name = next(
            (
                n
                for n in sorted(names)
                if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
            ),
            None,
        )
        if sheet_name is None:
            raise InvalidSheet("the workbook has no worksheet")
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            strings = _parse_xml(_unpack(archive, "xl/sharedStrings.xml"))
            shared = ["".join(t.text or "" for t in si.iter(f"{SHEET_NS}t")) for si in strings]
        sheet = _parse_xml(_unpack(archive, sheet_name))
    except InvalidSheet:
        raise
    except (
        zipfile.BadZipFile,
        zlib.error,
        KeyError,
        EOFError,
        RuntimeError,  # a password, or a way of packing Python does not know
        ElementTree.ParseError,
    ) as exc:
        raise InvalidSheet("the file is not a readable Excel workbook") from exc

    rows: list[Row] = []
    number = 0
    for row in sheet.iter(f"{SHEET_NS}row"):
        number = _row_number(row.get("r"), number)
        cells: dict[int, str] = {}
        for cell in row.iter(f"{SHEET_NS}c"):
            index = _column_index(cell.get("r", ""))
            kind = cell.get("t")
            if kind == "inlineStr":
                value = "".join(t.text or "" for t in cell.iter(f"{SHEET_NS}t"))
            else:
                raw = cell.find(f"{SHEET_NS}v")
                value = raw.text or "" if raw is not None else ""
                if kind == "s" and value.isdigit() and int(value) < len(shared):
                    value = shared[int(value)]
            cells[index] = value
        if cells:
            width = max(cells) + 1
            rows.append((number, [cells.get(i, "") for i in range(width)]))
        if len(rows) > MAX_ROWS + 1:
            raise InvalidSheet(f"at most {MAX_ROWS} rows in one sheet")
    return rows


def read_table(data: bytes) -> list[tuple[int, dict[str, str]]]:
    """Each row's number in the file, and its cells keyed by the column names on the first line.

    The file type is decided by what the file **is**, not by its name: an .xlsx file always
    starts with the zip marker `PK`.
    """
    if not data:
        raise InvalidSheet("the file is empty")
    if data[:2] == b"PK":
        return _rows_to_table(_read_xlsx(data))
    return _rows_to_table(_read_csv(data))
