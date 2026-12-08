"""The capability registry: what a module may ask for, and the shape of the answer.

A module names a **capability and a version**, never a provider and never a prompt
(ADR-0010 R-301). Each entry here declares four things:

* `requires` — the entitlement capability of the module that asks. A platform module
  declares no capabilities of its own, so the gate is the asking module's: a company that
  has not licensed Quotations cannot have `comparison.advise.v1` run in its name. The
  gateway checks it at submit and again before the provider is called.
* `prompt_version` — recorded on every request, so a result can be read back against the
  wording that produced it.
* `inputs` — a pydantic model. The module's inputs are validated before anything is sent.
* `output` — a pydantic model. **Whatever a provider returns is validated against this
  before it is stored**, which is what makes a provider interchangeable and an adversarial
  document harmless: text in a tender cannot talk its way into a field that does not exist.

Two rules show up in the shapes themselves rather than in a comment:

1. **Every extracted figure is a string, exactly as the document spelled it.** The gateway
   never produces a number that is stored as authoritative (AI hard rule 2). The landed
   rate, the ranking, the match and the totals are deterministic code in the owning
   modules, and they parse these strings themselves — or a person types the value.
2. **Nothing here chooses.** `comparison.advise.v1` returns a narrative and the things
   worth weighing; it has no "recommended vendor" field, because AI never awards (hard
   rule 1), and the deterministic L1 ranking already exists in `quotations`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

MAX_ITEMS = 200
MAX_TEXT = 4000


class _Model(BaseModel):
    """Extra fields are refused: a provider that invents a key is a rejected result, not a
    silently widened record."""

    model_config = ConfigDict(extra="forbid", frozen=True)


# -- tender.extract_conditions.v1 -------------------------------------------------------

CONDITION_KINDS = (
    "completion_period",
    "liquidated_damages",
    "defect_liability",
    "price_variation",
    "earnest_money_deposit",
)


class TenderInputs(_Model):
    project_id: str | None = None


class TenderCondition(_Model):
    kind: str = Field(pattern=r"^[a-z_]{3,40}$")
    quoted_text: str = Field(min_length=1, max_length=MAX_TEXT)


class TenderConditions(_Model):
    """The five conditions the founder's brief names, quoted from the document.

    `quoted_text` is the tender's own wording, not a paraphrase: a person has to read the
    clause before relying on it, and a paraphrase of a penalty clause is a liability.
    """

    conditions: tuple[TenderCondition, ...] = Field(default=(), max_length=len(CONDITION_KINDS))


# -- quotation.extract.v1 ---------------------------------------------------------------


class QuotationInputs(_Model):
    rfq_id: str


class QuotationLine(_Model):
    description: str = Field(min_length=1, max_length=MAX_TEXT)
    quantity: str | None = Field(default=None, max_length=40)
    uom: str | None = Field(default=None, max_length=40)
    basic_rate: str | None = Field(default=None, max_length=40)
    gst_percent: str | None = Field(default=None, max_length=40)
    make_brand: str | None = Field(default=None, max_length=200)


class QuotationExtract(_Model):
    lines: tuple[QuotationLine, ...] = Field(default=(), max_length=MAX_ITEMS)


# -- invoice.extract.v1 -----------------------------------------------------------------


class InvoiceInputs(_Model):
    purchase_order_id: str | None = None


class InvoiceExtract(_Model):
    invoice_number: str | None = Field(default=None, max_length=100)
    invoice_date: str | None = Field(default=None, max_length=40)
    gstin: str | None = Field(default=None, max_length=20)
    taxable_value: str | None = Field(default=None, max_length=40)
    gst_amount: str | None = Field(default=None, max_length=40)
    total: str | None = Field(default=None, max_length=40)


# -- rfq.match_vendors.v1 ---------------------------------------------------------------


class MatchInputs(_Model):
    """The eligibility filter has already been applied by `rfq`: only vendors this company
    has approved are in `vendor_org_ids`. The gateway never widens that list."""

    category: str
    vendor_org_ids: tuple[str, ...] = Field(max_length=MAX_ITEMS)


class VendorSuggestion(_Model):
    vendor_org_id: str
    reason: str = Field(min_length=1, max_length=MAX_TEXT)


class VendorMatches(_Model):
    """Ranked by position in the tuple. No score: a number here would read as a measure,
    and nothing in this installation measures vendor performance yet."""

    suggestions: tuple[VendorSuggestion, ...] = Field(default=(), max_length=MAX_ITEMS)


# -- comparison.advise.v1 ---------------------------------------------------------------


class AdviseInputs(_Model):
    rfq_id: str


class ComparisonAdvice(_Model):
    narrative: str = Field(default="", max_length=MAX_TEXT)
    considerations: tuple[str, ...] = Field(default=(), max_length=20)


# -- the registry -----------------------------------------------------------------------


@dataclass(frozen=True)
class Capability:
    id: str
    requires: str
    prompt_version: str
    inputs: type[BaseModel]
    output: type[BaseModel]
    description: str

    def output_schema(self) -> dict[str, Any]:
        return self.output.model_json_schema()


REGISTRY: dict[str, Capability] = {
    c.id: c
    for c in (
        Capability(
            "tender.extract_conditions.v1",
            requires="capex.setup",
            prompt_version="v1",
            inputs=TenderInputs,
            output=TenderConditions,
            description="Quote the completion period, LD, defect liability, price variation"
            " and EMD clauses from a tender document.",
        ),
        Capability(
            "quotation.extract.v1",
            requires="quotations.core",
            prompt_version="v1",
            inputs=QuotationInputs,
            output=QuotationExtract,
            description="Read the lines of a vendor's quotation document, as written.",
        ),
        Capability(
            "invoice.extract.v1",
            requires="payables.ledger",
            prompt_version="v1",
            inputs=InvoiceInputs,
            output=InvoiceExtract,
            description="Read an invoice's header fields, as written.",
        ),
        Capability(
            "rfq.match_vendors.v1",
            requires="rfq.core",
            prompt_version="v1",
            inputs=MatchInputs,
            output=VendorMatches,
            description="Rank the already-eligible vendors for an RFQ, with a reason each.",
        ),
        Capability(
            "comparison.advise.v1",
            requires="quotations.core",
            prompt_version="v1",
            inputs=AdviseInputs,
            output=ComparisonAdvice,
            description="Describe what is worth weighing in a comparative statement."
            " Chooses nothing.",
        ),
    )
}


class UnknownCapability(LookupError):
    """A module asked for a capability this gateway does not have."""


def get(capability: str) -> Capability:
    try:
        return REGISTRY[capability]
    except KeyError as exc:
        raise UnknownCapability(f"unknown AI capability {capability!r}") from exc
