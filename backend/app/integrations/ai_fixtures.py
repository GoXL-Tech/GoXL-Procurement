"""Fixtures the simulated provider returns when an installation switches them on.

These are **not** readings of anything. They are one fixed example per capability, so a
demo can show the shape of an AI suggestion and the review flow around it. Three things
keep them from being mistaken for real output:

* they are off unless `GOXL_AI_FIXTURES=true`, which production refuses;
* every result they produce carries `simulated = true`, and the screen says
  "Simulated — not AI";
* the gateway validates them against the capability's output model like any provider's
  output, so a fixture that drifts from the schema is rejected rather than shown. A test
  holds that.

The wording deliberately says it is an example. A demo audience reading "18 months" off a
screen must not be able to think a model read it out of their tender.
"""

from __future__ import annotations

from typing import Any

from app.integrations.ai import AiCall, ProviderOutput, Source

EXAMPLE = "Simulated example — not read from any document."

_FIXTURES: dict[str, dict[str, Any]] = {
    "tender.extract_conditions.v1": {
        "conditions": [
            {"kind": "completion_period", "quoted_text": f"18 (eighteen) months. {EXAMPLE}"},
            {
                "kind": "liquidated_damages",
                "quoted_text": f"0.5% of contract value per week, capped at 5%. {EXAMPLE}",
            },
            {"kind": "defect_liability", "quoted_text": f"12 months from handover. {EXAMPLE}"},
        ]
    },
    "quotation.extract.v1": {
        "lines": [
            {
                "description": f"OPC 53 grade cement, 50 kg bag. {EXAMPLE}",
                "quantity": "4000",
                "uom": "bag",
                "basic_rate": "405.00",
                "gst_percent": "18",
                "make_brand": "Example Brand",
            }
        ]
    },
    "invoice.extract.v1": {
        "invoice_number": "EXAMPLE-0001",
        "invoice_date": "2026-12-01",
        "taxable_value": "1620000.00",
        "gst_amount": "291600.00",
        "total": "1911600.00",
    },
    "comparison.advise.v1": {
        "narrative": f"The lowest landed rate also carries the longest credit period. {EXAMPLE}",
        "considerations": [
            "Delivery promised in 12 days against a requirement of 20.",
            "One vendor did not state a validity period.",
            EXAMPLE,
        ],
    },
}


def fixture_for(call: AiCall) -> ProviderOutput:
    """The fixture for this capability, or "no values" where there is none.

    `rfq.match_vendors.v1` has no fixture on purpose: a suggestion names real vendor
    organisations of the company looking at the screen, and inventing an order over real
    vendors — even in a demo — is a statement about those companies. So the vendors are
    returned in the order the caller already had them, each with a reason that says plainly
    that nothing was matched.
    """
    if call.capability == "rfq.match_vendors.v1":
        ids = call.inputs.get("vendor_org_ids") or []
        return ProviderOutput(
            {
                "suggestions": [
                    {"vendor_org_id": str(v), "reason": f"No ranking was performed. {EXAMPLE}"}
                    for v in ids
                ]
            },
            note="Simulated: the eligible vendors in the order they were given.",
        )
    payload = _FIXTURES.get(call.capability)
    if payload is None:
        return ProviderOutput(None, note=f"Simulated: no fixture for {call.capability}.")
    sources: dict[str, Source] = {}
    if call.documents:
        first = call.documents[0]
        if first.fragments:
            kind, number, _ = first.fragments[0]
            sources["*"] = Source(first.document_id, kind, number)
    return ProviderOutput(
        payload,
        confidences=dict.fromkeys(payload, 0.5),
        sources=sources,
        note="Simulated result: every value is an example, not a reading.",
    )
