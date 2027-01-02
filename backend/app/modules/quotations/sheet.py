"""The comparative statement as an Excel file: one sheet per item, and for items sent out
together a first sheet with every vendor's rate side by side."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.core.sheets import write_workbook


def _rs(paise: Any) -> Decimal | None:
    return None if paise is None else Decimal(int(paise)) / 100


def _pct(bp: Any) -> Decimal | None:
    return None if bp is None else Decimal(int(bp)) / 100


def _item(c: dict[str, Any], names: dict[str, str]) -> list[list[Any]]:
    awarded = str((c["award"] or {}).get("quotation_id"))
    rows: list[list[Any]] = [
        [
            "Rank",
            "Vendor",
            "Basic rate",
            "Freight",
            "Other charges",
            "Landed rate",
            "Landed value",
            "GST %",
            "Total with GST",
            "Delivery (days)",
            "Valid (days)",
            "Credit (days)",
            "Advance %",
            "Technical",
            "Make",
            "Remarks",
            "Award",
        ]
    ]
    for q in c["quotes"]:
        rows.append(
            [
                f"L{q['rank']}" if q["rank"] else "-",
                names.get(str(q["vendor_org_id"]), ""),
                _rs(q["basic_rate_paise"]),
                _rs(q["freight_paise"]),
                _rs(q["other_charges_paise"]),
                _rs(q["landed_rate_paise"]),
                _rs(q["landed_value_paise"]),
                _pct(q["gst_bp"]),
                _rs(q["total_paise"]),
                q["delivery_days"],
                q["validity_days"],
                q["credit_days"],
                _pct(q["advance_bp"]),
                str(q["technical_compliance"]).replace("_", " "),
                q["make_brand"],
                q["remarks"],
                c["award"]["status"].replace("_", " ") if str(q["id"]) == awarded else None,
            ]
        )
    rows.append([])
    rows.append(["", "Quantity", Decimal(c["rfq"]["quantity"]), c["rfq"]["uom"]])
    for name, key in (
        ("Tender rate", "tender"),
        ("CAPEX rate", "capex"),
        ("Market rate", "market"),
    ):
        rows.append(["", name, _rs(c["references"][f"{key}_rate_paise"])])
    return rows


def workbook(items: list[dict[str, Any]], names: dict[str, str]) -> bytes:
    sheets = [(c["rfq"]["number"], _item(c, names)) for c in items]
    if len(items) > 1:
        vendors = sorted({str(q["vendor_org_id"]) for c in items for q in c["quotes"]})
        rows: list[list[Any]] = [
            ["RFQ", "Item", "Quantity", "Unit", *(names.get(v, "") for v in vendors), "Lowest"]
        ]
        for c in items:
            rates = {str(q["vendor_org_id"]): q for q in c["quotes"] if q["status"] == "submitted"}
            first = next((v for v, q in rates.items() if q["rank"] == 1), None)
            rows.append(
                [
                    c["rfq"]["number"],
                    c["rfq"]["description"],
                    Decimal(c["rfq"]["quantity"]),
                    c["rfq"]["uom"],
                    *(_rs(rates[v]["landed_rate_paise"]) if v in rates else None for v in vendors),
                    names.get(first or "", ""),
                ]
            )
        sheets.insert(0, ("All items", rows))
    return write_workbook(sheets)
