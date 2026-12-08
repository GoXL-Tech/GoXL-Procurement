"""Deterministic parsing: what a document says, with no model involved (ADR-0009, Y5).

The founder's rule of 22 Nov 2026 splits document handling in two, and this is the half
that is **not** AI:

| | here | `ai_gateway` |
|---|---|---|
| What | CSV / XLSX rows, text from PDF and DOCX | interpreting that text |
| Label | `method = "deterministic"` | `method = "ai"`, plus `simulated` |
| May fill a field directly | yes, as parsed (still reviewable) | never — only a suggestion |

Nothing here reaches the network, loads a template, or guesses. A number comes out as the
file spelled it; text comes out as the file stored it. Where a file holds nothing to read —
a scanned PDF with no text layer is the common case — that is said in the result rather
than returned as an empty string for a caller to misread as "the document is blank".

Two readers:

* `read_table` — CSV and the first worksheet of an .xlsx, from `app.core.sheets`, which
  already serves the BOQ import, the Material Master and the GSTR-2B upload. It is
  re-exported here so a caller has one place to look, not two implementations.
* `read_text` — text from a PDF or a .docx, with each piece addressable (a PDF page, a
  DOCX paragraph) so an extraction can say where a value came from.

`read_sheet` renders a table's rows as addressable text as well, and `read_any` dispatches
on the file name over all four types — which is what `ai_gateway` uses, because a vendor's
quotation arrives as a PDF about as often as as a spreadsheet.
"""

from __future__ import annotations

from app.core.sheets import InvalidSheet, read_table
from app.integrations.parsing.text import (
    MAX_CHARACTERS,
    MAX_FRAGMENTS,
    METHOD,
    Fragment,
    InvalidDocument,
    ParsedText,
    read_any,
    read_docx,
    read_pdf,
    read_sheet,
    read_text,
)

__all__ = [
    "MAX_CHARACTERS",
    "MAX_FRAGMENTS",
    "METHOD",
    "Fragment",
    "InvalidDocument",
    "InvalidSheet",
    "ParsedText",
    "read_any",
    "read_docx",
    "read_pdf",
    "read_sheet",
    "read_table",
    "read_text",
]
