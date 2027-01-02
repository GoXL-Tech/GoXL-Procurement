"""Reading an uploaded sheet: CSV, or the first worksheet of an Excel .xlsx file (shared).

A shared copy of the reader written for the Material Master (materials/sheets.py), so
every module reads uploads the same safe way.

Deterministic and dependency-free. An .xlsx file is a zip of XML, so the first worksheet is
read with the standard library; no formulas are worked out, only the value Excel already
saved in the cell. Everything comes back as text, and the caller decides what each column
means, so a number never changes on the way in.

Limits: the first worksheet only, a header row on the first line, and `MAX_ROWS` rows.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from urllib.parse import quote
from xml.etree import ElementTree
from xml.sax.saxutils import escape

from fastapi.responses import Response

MAX_ROWS = 2000
MAX_COLUMNS = 40
# An uploaded file is at most 5 MB, but a zip can swell when it is unpacked, so each part
# of the workbook is also limited once unpacked.
MAX_UNPACKED_BYTES = 40 * 1024 * 1024
DOCTYPE = re.compile(rb"<!(?:DOCTYPE|ENTITY)", re.IGNORECASE)
SHEET_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
LINK_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
CELL_REF = re.compile(r"^([A-Z]+)")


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


def _rows_to_table(rows: list[list[str]]) -> list[dict[str, str]]:
    if not rows:
        raise InvalidSheet("the file is empty")
    header = [_header_key(c) for c in rows[0]]
    if not any(header):
        raise InvalidSheet("the first line must name the columns")
    if len(header) > MAX_COLUMNS:
        raise InvalidSheet(f"at most {MAX_COLUMNS} columns")
    body = rows[1:]
    if len(body) > MAX_ROWS:
        raise InvalidSheet(f"at most {MAX_ROWS} rows in one sheet")
    table: list[dict[str, str]] = []
    for row in body:
        if not any(cell.strip() for cell in row):
            continue  # skip a blank line
        table.append(
            {
                name: (row[i].strip() if i < len(row) else "")
                for i, name in enumerate(header)
                if name
            }
        )
    if not table:
        raise InvalidSheet("the file has no rows under the column names")
    return table


def _read_csv(data: bytes, *, max_rows: int | None = None) -> list[list[str]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InvalidSheet("the file must be saved as UTF-8 text") from exc
    rows = [list(row) for row in csv.reader(io.StringIO(text))]
    if max_rows is not None and len(rows) > max_rows:
        raise InvalidSheet("the file has too many rows to read at once")
    return rows


def _column_index(reference: str) -> int:
    letters = CELL_REF.match(reference)
    if letters is None:
        return 0
    index = 0
    for char in letters.group(1):
        index = index * 26 + (ord(char) - 64)
    return index - 1


def _read_xlsx(data: bytes) -> list[list[str]]:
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
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise InvalidSheet("the file is not a readable Excel workbook") from exc

    rows: list[list[str]] = []
    for row in sheet.iter(f"{SHEET_NS}row"):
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
            rows.append([cells.get(i, "") for i in range(width)])
        if len(rows) > MAX_ROWS + 1:
            raise InvalidSheet(f"at most {MAX_ROWS} rows in one sheet")
    return rows


def read_workbook(data: bytes, *, max_rows: int = 20_000) -> list[tuple[str, list[list[str]]]]:
    """Every sheet of a file as (name, rows), blank rows kept so that a row's number is the
    one the person sees. A CSV file is one sheet."""
    if not data:
        raise InvalidSheet("the file is empty")
    if data[:2] != b"PK":
        return [("Sheet", _read_csv(data, max_rows=max_rows))]
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        names = archive.namelist()
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            strings = _parse_xml(_unpack(archive, "xl/sharedStrings.xml"))
            shared = ["".join(t.text or "" for t in si.iter(f"{SHEET_NS}t")) for si in strings]
        book = _parse_xml(_unpack(archive, "xl/workbook.xml"))
        links = {
            link.get("Id", ""): link.get("Target", "")
            for link in _parse_xml(_unpack(archive, "xl/_rels/workbook.xml.rels"))
        }
        out = []
        left = max_rows
        for sheet in book.iter(f"{SHEET_NS}sheet"):
            target = links.get(sheet.get(f"{LINK_NS}id", ""), "").lstrip("/")
            path = target if target.startswith("xl/") else f"xl/{target}"
            if path not in names or "worksheets" not in path:
                continue  # a chart sheet has no rows
            rows = _sheet_rows(_parse_xml(_unpack(archive, path)), shared, left)
            left -= len(rows)
            out.append((sheet.get("name", "Sheet").strip(), rows))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise InvalidSheet("the file is not a readable Excel workbook") from exc
    return out


def _sheet_rows(sheet: ElementTree.Element, shared: list[str], limit: int) -> list[list[str]]:
    rows: list[list[str]] = []
    for row in sheet.iter(f"{SHEET_NS}row"):
        number = row.get("r", "")
        cells: dict[int, str] = {}
        for cell in row.iter(f"{SHEET_NS}c"):
            value = _cell_text(cell, shared)
            if value:
                cells[_column_index(cell.get("r", ""))] = value
        if not cells:
            continue
        at = int(number) if number.isdigit() else len(rows) + 1
        if max(at, len(rows)) > limit:
            raise InvalidSheet("the workbook has too many rows to read at once")
        rows += [[] for _ in range(at - len(rows) - 1)]
        rows.append([cells.get(i, "") for i in range(min(max(cells) + 1, 200))])
    return rows


def _cell_text(cell: ElementTree.Element, shared: list[str]) -> str:
    kind = cell.get("t")
    if kind == "inlineStr":
        return "".join(t.text or "" for t in cell.iter(f"{SHEET_NS}t"))
    raw = cell.find(f"{SHEET_NS}v")
    value = raw.text or "" if raw is not None else ""
    if kind == "e":
        return ""  # #REF! and the like: nothing that can be read
    if kind == "s" and value.isdigit() and int(value) < len(shared):
        return shared[int(value)]
    return value


def read_xlsx_rows(data: bytes) -> list[list[str]]:
    """The first worksheet's rows as text, for a file with its own fixed layout."""
    return _read_xlsx(data)


def read_table(data: bytes, filename: str) -> list[dict[str, str]]:
    """One dictionary per row, keyed by the column names on the first line.

    The file type is decided by what the file **is**, not by its name: an .xlsx file always
    starts with the zip marker `PK`.
    """
    if not data:
        raise InvalidSheet("the file is empty")
    if data[:2] == b"PK":
        return _rows_to_table(_read_xlsx(data))
    return _rows_to_table(_read_csv(data))


# -- writing ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Formula:
    """A cell Excel works out when the file is opened. Only ever written by our own code:
    words from a person go in as text, which Excel does not run."""

    text: str


_BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
_MAIN = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
_RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


def _letters(at: int) -> str:
    name = ""
    at += 1
    while at:
        at, left = divmod(at - 1, 26)
        name = chr(65 + left) + name
    return name


def _written(value: object, reference: str, bold: bool) -> str:
    style = ' s="1"' if bold else ""
    if value is None or value == "":
        return ""
    if isinstance(value, Formula):
        return f'<c r="{reference}"{style}><f>{escape(value.text)}</f></c>'
    if isinstance(value, int | float | Decimal) and not isinstance(value, bool):
        return f'<c r="{reference}"{style}><v>{value}</v></c>'
    words = escape(_BAD_XML.sub("", str(value))[:32_767])
    return (
        f'<c r="{reference}"{style} t="inlineStr"><is><t xml:space="preserve">{words}</t></is></c>'
    )


def write_workbook(sheets: list[tuple[str, list[list[Any]]]]) -> bytes:
    """An Excel file: each sheet's rows, the first one in bold. Numbers stay numbers, and
    text is text even when it starts like a formula."""
    parts: dict[str, str] = {}
    names, links, kinds = [], [], []
    for n, (name, rows) in enumerate(sheets, start=1):
        widths = [
            max([9, *(min(70, len(str(r[i])) + 2) for r in rows[:200] if i < len(r))])
            for i in range(max((len(r) for r in rows), default=0))
        ]
        columns = "".join(
            f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>'
            for i, w in enumerate(widths, start=1)
        )
        body = "".join(
            f'<row r="{y}">'
            + "".join(_written(v, f"{_letters(x)}{y}", y == 1) for x, v in enumerate(row))
            + "</row>"
            for y, row in enumerate(rows, start=1)
        )
        cols = f"<cols>{columns}</cols>" if columns else ""
        parts[f"xl/worksheets/sheet{n}.xml"] = (
            f"{_HEAD}<worksheet {_MAIN}>{cols}<sheetData>{body}</sheetData></worksheet>"
        )
        title = escape(re.sub(r"[\[\]:*?/\\]", " ", name)[:31], {'"': "&quot;"})
        names.append(f'<sheet name="{title}" sheetId="{n}" r:id="rId{n}"/>')
        links.append(
            f'<Relationship Id="rId{n}" Type="{_RELS}/worksheet" Target="worksheets/sheet{n}.xml"/>'
        )
        kinds.append(
            f'<Override PartName="/xl/worksheets/sheet{n}.xml" ContentType="application/'
            'vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )
    package = "http://schemas.openxmlformats.org/package/2006"
    book = "application/vnd.openxmlformats-officedocument.spreadsheetml"
    parts["xl/styles.xml"] = (
        f'{_HEAD}<styleSheet {_MAIN}><fonts count="2"><font/><font><b/></font></fonts>'
        '<fills count="2"><fill><patternFill patternType="none"/></fill><fill>'
        '<patternFill patternType="gray125"/></fill></fills><borders count="1"><border/></borders>'
        '<cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="2"><xf/>'
        '<xf fontId="1" applyFont="1"/></cellXfs></styleSheet>'
    )
    parts["xl/workbook.xml"] = (
        f'{_HEAD}<workbook {_MAIN} xmlns:r="{_RELS}"><sheets>{"".join(names)}</sheets></workbook>'
    )
    parts["xl/_rels/workbook.xml.rels"] = (
        f'{_HEAD}<Relationships xmlns="{package}/relationships">{"".join(links)}'
        f'<Relationship Id="rId{len(sheets) + 1}" Type="{_RELS}/styles" Target="styles.xml"/>'
        "</Relationships>"
    )
    parts["_rels/.rels"] = (
        f'{_HEAD}<Relationships xmlns="{package}/relationships"><Relationship Id="rId1"'
        f' Type="{_RELS}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
    )
    parts["[Content_Types].xml"] = (
        f'{_HEAD}<Types xmlns="{package}/content-types"><Default Extension="rels"'
        f' ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f'<Override PartName="/xl/workbook.xml" ContentType="{book}.sheet.main+xml"/>'
        f'<Override PartName="/xl/styles.xml" ContentType="{book}.styles+xml"/>'
        f"{''.join(kinds)}</Types>"
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in ("[Content_Types].xml", *(p for p in parts if p != "[Content_Types].xml")):
            archive.writestr(path, parts[path])
    return out.getvalue()


def xlsx_reply(filename: str, data: bytes) -> Response:
    """An Excel file as a download."""
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )
