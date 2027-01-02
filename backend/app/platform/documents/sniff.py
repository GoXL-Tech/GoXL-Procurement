"""Decide a file's type from its content (magic bytes), never from the client's name or
Content-Type header. Unknown or ambiguous content is refused by the caller."""

from __future__ import annotations

import io
import zipfile

CONTENT_TYPES = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpeg": "image/jpeg",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
    "zip": "application/zip",
}
EXTENSIONS = {
    "pdf": "pdf",
    "png": "png",
    "jpeg": "jpg",
    "docx": "docx",
    "xlsx": "xlsx",
    "csv": "csv",
    "txt": "txt",
    "zip": "zip",
}
TEXT = "text"  # plain UTF-8 text: acceptable as csv or txt


def _office(data: bytes) -> str | None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()  # reads the directory only; nothing is decompressed
    except (zipfile.BadZipFile, ValueError):
        return None
    if "[Content_Types].xml" not in names:
        return "zip"  # kept as it is and never unpacked here
    if any(n.startswith("word/") for n in names):
        return "docx"
    if any(n.startswith("xl/") for n in names):
        return "xlsx"
    return None


def detect(data: bytes) -> str | None:
    """pdf, png, jpeg, docx, xlsx, zip, TEXT, or None."""
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"PK\x03\x04"):
        return _office(data)
    if b"\x00" in data:
        return None
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return TEXT


def resolve(detected: str | None, allowed: tuple[str, ...]) -> str | None:
    """The allowed type the content matches, or None."""
    if detected is None:
        return None
    if detected == TEXT:
        return next((t for t in ("csv", "txt") if t in allowed), None)
    return detected if detected in allowed else None
