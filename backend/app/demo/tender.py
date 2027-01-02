"""The tender pack of each of the prototype's projects, and the review of its conditions.

The files are small but real, and they state the conditions, so that a connected AI has
something to read. No AI was asked for the comments shown: they are the prototype's own, given
by a stand-in that says it is one, and every screen marks them as simulated.
"""

from __future__ import annotations

import io
import re
import zipfile
from typing import TYPE_CHECKING, Any

from app.core.sheets import write_workbook
from app.integrations import ai

if TYPE_CHECKING:
    from app.demo.seed import Filler

# Name, kind, and whether somebody has reviewed it.
PAPERS = (
    ("NIT & Instructions to Bidders.pdf", "notice", True),
    ("Bill of Quantities Rev-B.xlsx", "boq", True),
    ("General Conditions of Contract.pdf", "commercial", True),
    ("Special Conditions of Contract.pdf", "commercial", True),
    ("Technical Specifications Vol-1.pdf", "technical", False),
    ("Drawings Set Rev-C.zip", "drawings", False),
    ("Addendum 01.pdf", "addendum", True),
    ("Approved Vendor List.pdf", "vendor_list", False),
)
PLANT = (  # a manufacturer buys for its own plant: it approves the money instead of bidding
    ("Capex Approval Note.pdf", "approval", True),
    ("Equipment Specification Book.pdf", "technical", True),
)
SAMPLE = "Sample document, invented for the demonstration."


class Prototype:
    """Answers with the prototype's own review of one tender."""

    name = "prototype"
    model = "prototype"
    simulated = True

    def __init__(self, conditions: list[dict[str, Any]]) -> None:
        self.conditions = [
            {
                "kind": re.sub("[^a-z]+", "_", c["clause"].lower()).strip("_"),
                "quoted_text": c["term"],
                "risk": c["risk"].lower(),
                "comment": c["ai"],
                "action": c["action"],
            }
            for c in conditions
        ]

    def run(self, call: ai.AiCall) -> ai.ProviderOutput:
        return ai.ProviderOutput({"conditions": self.conditions}, note="Sample review, not AI.")


def fill(f: Filler, code: str) -> None:
    from app.demo.seed import alter

    p = f.projects[code]
    at = f"capex/projects/{f.ids[code]}/tender"
    papers = list(PAPERS)
    if f.firm.model not in ("epc", "general_contractor"):
        papers[2:4] = PLANT
    terms = [f"{c['clause']}: {c['term']}." for c in p["conditions"]]
    half = len(terms) // 2 + 1
    # A contractor's two contract papers state them; a manufacturer's notice and approval do.
    stated_in = (papers[0], papers[2]) if papers[2] in PLANT else (papers[2], papers[3])
    states = {stated_in[0][0]: terms[:half], stated_in[1][0]: terms[half:]}
    lines = [i for i in f.boq.values() if i["project"] == code]
    for n, (name, kind, reviewed) in enumerate(papers):
        made = f.call(
            "admin",
            "POST",
            f"{at}/documents",
            data={"purpose": kind},
            files={"file": (name, _file(name, [p["name"], *states.get(name, [])], lines))},
        )
        if reviewed:
            f.post("admin", f"{at}/documents/{made['document_id']}/reviewed")
        when = {"added_at": -60 + n * 3} | ({"reviewed_at": -58 + n * 3} if reviewed else {})
        alter("capex_tender_documents", made["id"], **when)
    ai.set_provider(Prototype(p["conditions"]))
    try:
        read = f.post("admin", f"{at}/extract")
    finally:
        ai.set_provider(None)
    for c in read["conditions"]:
        f.call("admin", "PATCH", f"{at}/conditions/{c['id']}", json={"decision": "accepted"})


def _file(name: str, words: list[str], lines: list[dict[str, Any]]) -> bytes:
    out = io.BytesIO()
    if name.endswith(".xlsx"):
        rows = [[i["code"], i["desc"], i["uom"], i["approved"], i["tender"]] for i in lines]
        return write_workbook([("BOQ", [["Item", "Description", "Unit", "Qty", "Rate"], *rows])])
    if name.endswith(".zip"):
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("Drawing list.pdf", _pdf(["Drawing list", *words]))
        return out.getvalue()
    return _pdf([name.removesuffix(".pdf"), *words])


def _pdf(lines: list[str]) -> bytes:
    """One page of plain text."""
    shown = " T* ".join(f"({_plain(line)}) Tj" for line in [*lines, "", SAMPLE])
    stream = f"BT /F1 11 Tf 18 TL 50 780 Td {shown} ET".encode("cp1252")
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 3 0 R >> >>"
        b" /MediaBox [0 0 595 842] /Contents 5 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    )
    out = bytearray(b"%PDF-1.7\n")
    starts = []
    for n, body in enumerate(objects, 1):
        starts.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    table = len(out)
    size = len(objects) + 1
    out += b"xref\n0 %d\n0000000000 65535 f \n" % size
    out += b"".join(b"%010d 00000 n \n" % start for start in starts)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (size, table)
    return bytes(out)


def _plain(line: str) -> str:
    line = line.replace("₹", "Rs ").encode("cp1252", "replace").decode("cp1252")
    return re.sub(r"([\\()])", r"\\\1", line)
