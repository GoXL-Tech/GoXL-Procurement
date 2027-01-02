"""Party Ledger and Payments (screen 22) and the vendor's "My statement"."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field

from app.core.db import set_tenant_context
from app.core.errors import Forbidden
from app.core.http import ContextDep, RequestContext
from app.core.principal import OrgKind
from app.modules.payables import bank, bills, gst, gst_proofs, gst_settings, service
from app.modules.vendors.public import companies_of_vendor
from app.platform.entitlements.public import ensure_available, requires

router = APIRouter(tags=["payables"])

ViewCtx = Annotated[RequestContext, Depends(requires(service.CAPABILITY, "payables.view"))]
PayCtx = Annotated[RequestContext, Depends(requires(service.CAPABILITY, "payables.pay"))]
ManageCtx = Annotated[RequestContext, Depends(requires(service.CAPABILITY, "payables.manage"))]
GstViewCtx = Annotated[RequestContext, Depends(requires(service.CAPABILITY, "payables.gst.view"))]
Mode = Literal["neft", "rtgs", "imps", "upi", "cheque", "demand_draft"]
Note = Annotated[str | None, Field(default=None, max_length=500)]
Amount = Annotated[int, Field(gt=0, le=10**15)]


def _invalid(exc: Exception) -> HTTPException:
    return HTTPException(422, str(exc))


class OpeningIn(BaseModel):
    model_config = {"extra": "forbid"}
    vendor_org_id: uuid.UUID
    amount_paise: Amount
    direction: Literal["we_owe", "advance"]
    as_on: date
    note: Note = None


class PaymentIn(BaseModel):
    model_config = {"extra": "forbid"}
    vendor_org_id: uuid.UUID
    amount_paise: Amount
    project_id: uuid.UUID | None = None
    purpose: Annotated[str | None, Field(default=None, max_length=300)] = None


class ReleaseIn(BaseModel):
    model_config = {"extra": "forbid"}
    paid_on: date
    mode: Mode
    utr: Annotated[str | None, Field(default=None, max_length=40)] = None


class UtrIn(BaseModel):
    model_config = {"extra": "forbid"}
    utr: Annotated[str, Field(min_length=1, max_length=40)]


class PaidFromIn(BaseModel):
    model_config = {"extra": "forbid"}
    paid_from: Annotated[str, Field(min_length=1, max_length=80)]


class ReasonIn(BaseModel):
    model_config = {"extra": "forbid"}
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class CancelIn(BaseModel):
    model_config = {"extra": "forbid"}
    reason: Note = None


def _run(fn: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
    try:
        result: dict[str, Any] = fn(*args, **kwargs)
        return result
    except service.InvalidPayment as exc:
        raise _invalid(exc) from exc


# -- company side ----------------------------------------------------------------------------


@router.get("/payables/summary")
def summary(ctx: ViewCtx, project_id: uuid.UUID | None = None) -> dict[str, int]:
    """Count boxes: total payable, advances, payments recorded, without UTR, waiting."""
    return service.summary(ctx.db, ctx.principal, project_id)


@router.get("/payables/parties")
def parties(ctx: ViewCtx, project_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    """Party-wise summary."""
    return service.parties(ctx.db, ctx.principal, project_id)


@router.get("/payables/parties.csv")
def parties_csv(ctx: ViewCtx, project_id: uuid.UUID | None = None) -> Response:
    """Party-wise summary export: billed, paid, TDS, advance, balance, retention held."""
    return Response(
        content=service.parties_csv(ctx.db, ctx.principal, project_id),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="party-summary.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/payables/parties/{vendor_org_id}/ledger")
def ledger(
    vendor_org_id: uuid.UUID,
    ctx: ViewCtx,
    date_from: date | None = None,
    date_to: date | None = None,
    project_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    return service.party_ledger(
        ctx.db,
        ctx.principal,
        vendor_org_id,
        date_from=date_from,
        date_to=date_to,
        project_id=project_id,
    )


@router.get("/payables/parties/{vendor_org_id}/ledger.csv")
def ledger_csv(
    vendor_org_id: uuid.UUID,
    ctx: ViewCtx,
    date_from: date | None = None,
    date_to: date | None = None,
    project_id: uuid.UUID | None = None,
) -> Response:
    body = service.ledger_csv(
        ctx.db,
        ctx.principal,
        vendor_org_id,
        date_from=date_from,
        date_to=date_to,
        project_id=project_id,
    )
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="party-ledger.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/payables/opening-balances", status_code=201)
def opening_balance(body: OpeningIn, ctx: ManageCtx) -> dict[str, Any]:
    return _run(service.set_opening_balance, ctx.db, ctx.principal, **body.model_dump())


@router.post("/payables/entries/{entry_id}/reverse", status_code=201)
def reverse_entry(entry_id: uuid.UUID, body: ReasonIn, ctx: ManageCtx) -> dict[str, Any]:
    return _run(service.reverse_entry, ctx.db, ctx.principal, entry_id, body.reason)


@router.get("/payables/payments")
def payments(
    ctx: ViewCtx,
    status: str | None = None,
    vendor_org_id: uuid.UUID | None = None,
    without_utr: bool = False,
    bank_match: Literal["matched", "unmatched"] | None = None,
    project_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    return service.list_payments(
        ctx.db,
        status=status,
        vendor_org_id=vendor_org_id,
        without_utr=without_utr,
        bank_match=bank_match,
        project_id=project_id,
    )


@router.post("/payables/payments", status_code=201)
def record_payment(body: PaymentIn, ctx: PayCtx) -> dict[str, Any]:
    """An on-account / advance payment; it goes to the payment approval ladder."""
    return _run(service.record_payment, ctx.db, ctx.principal, **body.model_dump())


@router.get("/payables/payments.csv")
def payments_csv(
    ctx: ViewCtx,
    status: str | None = None,
    vendor_org_id: uuid.UUID | None = None,
    without_utr: bool = False,
    bank_match: Literal["matched", "unmatched"] | None = None,
) -> Response:
    """The payment register, with the same filters as the list."""
    body = service.payments_csv(
        ctx.db,
        ctx.principal,
        status=status,
        vendor_org_id=vendor_org_id,
        without_utr=without_utr,
        bank_match=bank_match,
    )
    return Response(
        body,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="payments.csv"'},
    )


@router.get("/payables/own-accounts")
def own_accounts(ctx: ViewCtx) -> list[str]:
    """The company's own bank accounts, as named so far."""
    return service.own_accounts(ctx.db)


@router.post("/payables/payments/{payment_id}/paid-from")
def set_paid_from(payment_id: uuid.UUID, body: PaidFromIn, ctx: PayCtx) -> dict[str, Any]:
    return _run(service.set_paid_from, ctx.db, ctx.principal, payment_id, body.paid_from)


@router.get("/payables/payments/{payment_id}")
def payment(payment_id: uuid.UUID, ctx: ViewCtx) -> dict[str, Any]:
    return service.payment_view(ctx.db, payment_id)


@router.post("/payables/payments/{payment_id}/release")
def release(payment_id: uuid.UUID, body: ReleaseIn, ctx: PayCtx) -> dict[str, Any]:
    """Record that the approved payment was made (it is never sent from here)."""
    return _run(service.release, ctx.db, ctx.principal, payment_id, **body.model_dump())


@router.post("/payables/payments/{payment_id}/utr")
def add_utr(payment_id: uuid.UUID, body: UtrIn, ctx: PayCtx) -> dict[str, Any]:
    return _run(service.add_utr, ctx.db, ctx.principal, payment_id, body.utr)


@router.post("/payables/payments/{payment_id}/cancel")
def cancel(payment_id: uuid.UUID, body: CancelIn, ctx: PayCtx) -> dict[str, Any]:
    return _run(service.cancel, ctx.db, ctx.principal, payment_id, body.reason)


@router.post("/payables/payments/{payment_id}/reverse")
def reverse_payment(payment_id: uuid.UUID, body: ReasonIn, ctx: ManageCtx) -> dict[str, Any]:
    """A released payment that did not go through (e.g. a bounced cheque)."""
    return _run(service.reverse_payment, ctx.db, ctx.principal, payment_id, body.reason)


# -- matching with the bank (part 2) ----------------------------------------------------------

MAX_STATEMENT_BYTES = 5 * 1024 * 1024


class MatchIn(BaseModel):
    model_config = {"extra": "forbid"}
    payment_id: uuid.UUID
    note: Note = None


class NoteIn(BaseModel):
    model_config = {"extra": "forbid"}
    note: Annotated[str, Field(min_length=1, max_length=500)]


@router.post("/payables/bank-statements", status_code=201)
async def upload_statement(
    ctx: PayCtx,
    file: Annotated[UploadFile, File()],
    bank_label: Annotated[str | None, Form(max_length=120)] = None,
) -> dict[str, Any]:
    """Upload a bank statement (Excel .xlsx or CSV with a date, a debit amount and the UTR
    / reference). Money-out lines are kept and matched with released payments at once."""
    data = await file.read(MAX_STATEMENT_BYTES + 1)
    if len(data) > MAX_STATEMENT_BYTES:
        raise HTTPException(413, "the statement is larger than 5 MB")
    return _run(
        bank.upload,
        ctx.db,
        ctx.principal,
        filename=file.filename or "statement.csv",
        data=data,
        bank_label=bank_label,
    )


@router.get("/payables/bank-statements")
def list_statements(ctx: ViewCtx) -> list[dict[str, Any]]:
    return bank.statements(ctx.db)


@router.get("/payables/bank-statements/{statement_id}")
def get_statement(statement_id: uuid.UUID, ctx: ViewCtx) -> dict[str, Any]:
    return {
        **bank.statement(ctx.db, statement_id),
        "lines": bank.lines(ctx.db, statement_id=statement_id),
    }


@router.get("/payables/bank-lines")
def bank_lines(
    ctx: ViewCtx, status: Literal["unmatched", "matched", "ignored"] | None = None
) -> list[dict[str, Any]]:
    return bank.lines(ctx.db, status=status)


@router.post("/payables/bank-match/run")
def run_matching(ctx: PayCtx) -> dict[str, int]:
    """Match payments again (e.g. after UTRs were added)."""
    return bank.auto_match(ctx.db, ctx.principal)


@router.post("/payables/bank-lines/{line_id}/match")
def match_line(line_id: uuid.UUID, body: MatchIn, ctx: PayCtx) -> dict[str, Any]:
    return _run(bank.match_by_hand, ctx.db, ctx.principal, line_id, body.payment_id, body.note)


@router.post("/payables/bank-lines/{line_id}/unmatch")
def unmatch_line(line_id: uuid.UUID, body: ReasonIn, ctx: PayCtx) -> dict[str, Any]:
    return _run(bank.unmatch, ctx.db, ctx.principal, line_id, body.reason)


@router.post("/payables/bank-lines/{line_id}/ignore")
def ignore_line(line_id: uuid.UUID, body: ReasonIn, ctx: PayCtx) -> dict[str, Any]:
    """Not a vendor payment (salary, tax, bank charges)."""
    return _run(bank.ignore, ctx.db, ctx.principal, line_id, body.reason)


@router.post("/payables/payments/{payment_id}/mark-matched")
def mark_matched(payment_id: uuid.UUID, body: NoteIn, ctx: PayCtx) -> dict[str, Any]:
    """Confirmed with the bank another way, without a statement line."""
    return _run(bank.mark_matched, ctx.db, ctx.principal, payment_id, body.note)


@router.post("/payables/payments/{payment_id}/unmark")
def unmark(payment_id: uuid.UUID, body: ReasonIn, ctx: PayCtx) -> dict[str, Any]:
    return _run(bank.unmark, ctx.db, ctx.principal, payment_id, body.reason)


# -- Bills & Payables (screen 21) -----------------------------------------------------------


class BillIn(BaseModel):
    model_config = {"extra": "forbid"}
    vendor_org_id: uuid.UUID
    invoice_no: Annotated[str, Field(min_length=1, max_length=40)]
    invoice_date: date
    amount_paise: Amount
    description: Annotated[str, Field(min_length=1, max_length=300)]
    due_date: date | None = None
    credit_days: Annotated[int | None, Field(default=None, ge=0, le=365)] = None
    hsn_sac: Annotated[str | None, Field(default=None, max_length=8)] = None
    gst_rate_bp: Annotated[int, Field(ge=0, le=2800)] = 1800
    project_id: uuid.UUID | None = None
    note: Note = None


class BillPayIn(BaseModel):
    model_config = {"extra": "forbid"}
    paid_on: date
    mode: Mode
    utr: Annotated[str | None, Field(default=None, max_length=40)] = None


@router.get("/payables/bills/summary")
def bills_summary(ctx: ViewCtx, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    """Total pending, overdue, due in 7 days, accrued (needs purchase orders), ageing,
    project-wise and vendor-wise."""
    return bills.summary(ctx.db, ctx.principal, project_id)


@router.get("/payables/bills/pending")
def pending_bills(
    ctx: ViewCtx, project_id: uuid.UUID | None = None, vendor_org_id: uuid.UUID | None = None
) -> list[dict[str, Any]]:
    """Every unpaid bill - legacy invoices and bills raised in the suite - most overdue
    first."""
    return bills.pending(ctx.db, ctx.principal, project_id=project_id, vendor_org_id=vendor_org_id)


@router.post("/payables/bills", status_code=201)
def add_bill(body: BillIn, ctx: PayCtx) -> dict[str, Any]:
    """A legacy invoice entered by hand; it is posted to the vendor's ledger as owed."""
    return _run(bills.add_bill, ctx.db, ctx.principal, **body.model_dump())


@router.post("/payables/bills/import")
async def import_bills(
    ctx: PayCtx, file: Annotated[UploadFile, File()], confirm: Annotated[bool, Form()] = False
) -> dict[str, Any]:
    """Import legacy invoices (Excel or CSV). First without `confirm` to see the report;
    then with `confirm=true` to save. All or nothing."""
    data = await file.read(MAX_STATEMENT_BYTES + 1)
    if len(data) > MAX_STATEMENT_BYTES:
        raise HTTPException(413, "the file is larger than 5 MB")
    return _run(
        bills.import_bills,
        ctx.db,
        ctx.principal,
        filename=file.filename or "bills.csv",
        data=data,
        confirm=confirm,
    )


@router.get("/payables/bills/{bill_id}")
def get_bill(bill_id: uuid.UUID, ctx: ViewCtx) -> dict[str, Any]:
    return bills.bill_view(ctx.db, bill_id)


@router.post("/payables/bills/{bill_id}/request-payment")
def request_bill_payment(bill_id: uuid.UUID, ctx: PayCtx) -> dict[str, Any]:
    """Send the bill to the payment approval ladder."""
    return _run(bills.request_payment, ctx.db, ctx.principal, bill_id)


@router.post("/payables/bills/{bill_id}/pay")
def pay_bill(bill_id: uuid.UUID, body: BillPayIn, ctx: PayCtx) -> dict[str, Any]:
    return _run(bills.pay, ctx.db, ctx.principal, bill_id, **body.model_dump())


@router.post("/payables/bills/{bill_id}/cancel")
def cancel_bill(bill_id: uuid.UUID, body: ReasonIn, ctx: ManageCtx) -> dict[str, Any]:
    return _run(bills.cancel, ctx.db, ctx.principal, bill_id, body.reason)


# -- GST Verification (screen 20) -----------------------------------------------------------

SourceModule = Annotated[str, Field(min_length=1, max_length=64)]


class GstRefIn(BaseModel):
    model_config = {"extra": "forbid"}
    source_module: SourceModule
    subject_type: Annotated[str, Field(min_length=1, max_length=32)]
    subject_id: uuid.UUID


class GstHoldIn(GstRefIn):
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class GstReconcileIn(GstRefIn):
    note: Annotated[str, Field(min_length=1, max_length=500)]


@router.get("/payables/gst/summary")
def gst_summary(ctx: GstViewCtx, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    """ITC eligible, ITC at risk, vendors to chase, payments on GST hold; vendor GST
    compliance and HSN-wise summary."""
    return gst.summary(ctx.db, ctx.principal, project_id)


@router.get("/payables/gst/invoices")
def gst_invoices(
    ctx: GstViewCtx,
    status: str | None = None,
    vendor_org_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> list[dict[str, Any]]:
    """Invoice reconciliation: every invoice against GSTR-2B, most ITC at risk first."""
    return gst.invoice_rows(
        ctx.db, ctx.principal, status=status, vendor_org_id=vendor_org_id, project_id=project_id
    )


@router.post("/payables/gst/gstr2b", status_code=201)
async def upload_gstr2b(
    ctx: PayCtx,
    file: Annotated[UploadFile, File()],
    period: Annotated[str | None, Form(max_length=7)] = None,
) -> dict[str, Any]:
    """Upload GSTR-2B (JSON, Excel or CSV from the GST portal); reconciliation runs at once."""
    data = await file.read(MAX_STATEMENT_BYTES + 1)
    if len(data) > MAX_STATEMENT_BYTES:
        raise HTTPException(413, "the file is larger than 5 MB")
    return _run(
        gst.upload_gstr2b,
        ctx.db,
        ctx.principal,
        filename=file.filename or "gstr2b.csv",
        data=data,
        period=period,
    )


@router.get("/payables/gst/gstr2b")
def gstr2b_uploads(ctx: GstViewCtx) -> list[dict[str, Any]]:
    return gst.uploads(ctx.db)


@router.post("/payables/gst/reconcile")
def run_reconciliation(ctx: PayCtx) -> dict[str, int]:
    """Run reconciliation again (e.g. after new invoices)."""
    return gst.reconcile(ctx.db, ctx.principal)


@router.get("/payables/gst/vendors")
def gst_vendors(ctx: GstViewCtx) -> list[dict[str, Any]]:
    """Vendor GST compliance: GSTIN status, the last three return months (GSTR-1 from our
    GSTR-2B, GSTR-3B from a verified proof), the proof uploaded, invoices and ITC at risk.
    `reminder_key` is what "Ask vendor to file / pay GST" sends through
    `POST /notifications/events/send`."""
    return gst_proofs.vendor_compliance(ctx.db, ctx.principal)


@router.post("/payables/gst/proofs/{proof_id}/verify")
def verify_gst_proof(proof_id: uuid.UUID, ctx: PayCtx) -> dict[str, Any]:
    """Accept a vendor's ARN / challan: that month's invoices missing from GSTR-2B are
    reconciled and their GST hold lifted."""
    return _run(gst_proofs.verify_proof, ctx.db, ctx.principal, proof_id)


@router.post("/payables/gst/proofs/{proof_id}/reject")
def reject_gst_proof(proof_id: uuid.UUID, body: ReasonIn, ctx: PayCtx) -> dict[str, Any]:
    return _run(gst_proofs.reject_proof, ctx.db, ctx.principal, proof_id, body.reason)


@router.post("/payables/gst/sync")
def sync_gst_portal(ctx: PayCtx) -> dict[str, str]:
    """Sync GST portal: needs a GST data provider (GSP), which is not connected yet."""
    raise HTTPException(409, gst_settings.sync_message(ctx.db))


class GstSettingsIn(BaseModel):
    model_config = {"extra": "forbid"}
    filing_frequency: Literal["monthly", "quarterly"]
    gsp_provider: Literal["cleartax", "masters_india", "iris", "cygnet", "other"] | None = None


@router.get("/payables/gst/settings")
def get_gst_settings(ctx: GstViewCtx) -> dict[str, Any]:
    """The company's GST return frequency and GST data provider (founder G1)."""
    return gst_settings.get(ctx.db)


@router.put("/payables/gst/settings")
def put_gst_settings(body: GstSettingsIn, ctx: ManageCtx) -> dict[str, Any]:
    return gst_settings.put(
        ctx.db,
        ctx.principal,
        filing_frequency=body.filing_frequency,
        gsp_provider=body.gsp_provider,
    )


@router.post("/payables/gst/hold")
def gst_hold(body: GstHoldIn, ctx: PayCtx) -> dict[str, Any]:
    """Hold payment of an invoice for GST (BR-504: blocks its payment approval)."""
    return _run(
        gst.hold,
        ctx.db,
        ctx.principal,
        body.source_module,
        body.subject_type,
        body.subject_id,
        body.reason,
    )


@router.post("/payables/gst/release")
def gst_release(body: GstRefIn, ctx: PayCtx) -> dict[str, Any]:
    return _run(
        gst.release, ctx.db, ctx.principal, body.source_module, body.subject_type, body.subject_id
    )


@router.post("/payables/gst/mark-reconciled")
def gst_mark_reconciled(body: GstReconcileIn, ctx: PayCtx) -> dict[str, Any]:
    """Manual reconciliation with a reason or proof reference (BR-505)."""
    return _run(
        gst.mark_reconciled,
        ctx.db,
        ctx.principal,
        body.source_module,
        body.subject_type,
        body.subject_id,
        body.note,
    )


# -- vendor side: My statement ---------------------------------------------------------------


def _vendor(ctx: ContextDep) -> RequestContext:
    if ctx.principal.org_kind is not OrgKind.VENDOR:
        raise Forbidden()
    return ctx


VendorCtx = Annotated[RequestContext, Depends(_vendor)]


@router.get("/payables/me/statements")
def my_statements(ctx: VendorCtx) -> list[dict[str, Any]]:
    """Each company the vendor works with, and what it owes the vendor."""
    out = []
    for buyer_id, name in companies_of_vendor(ctx.db).items():
        lines = service.vendor_statement(ctx.db, buyer_id)
        balance = lines[-1]["balance_paise"] if lines else 0
        out.append(
            {
                "company_org_id": buyer_id,
                "company_name": name,
                "due_to_you_paise": max(balance, 0),
                "advance_received_paise": max(-balance, 0),
                "entries": len(lines),
            }
        )
    return sorted(out, key=lambda x: x["company_name"].lower())


@router.get("/payables/me/statements/{company_org_id}")
def my_statement(company_org_id: uuid.UUID, ctx: VendorCtx) -> dict[str, Any]:
    names = companies_of_vendor(ctx.db)
    if company_org_id not in names:
        raise HTTPException(404, "Not found")
    lines = service.vendor_statement(ctx.db, company_org_id)
    for line in lines:
        line["type_name"] = service.ENTRY_LABELS.get(line["entry_type"], line["entry_type"])
    return {
        "company_org_id": company_org_id,
        "company_name": names[company_org_id],
        "lines": lines,
        "balance_paise": lines[-1]["balance_paise"] if lines else 0,
    }


# -- vendor side: My GST (Vendor Portal) -------------------------------------------------------


class ProofIn(BaseModel):
    model_config = {"extra": "forbid"}
    return_month: Annotated[str, Field(pattern=r"^\d{4}-\d{2}$")]
    arn: Annotated[str, Field(min_length=10, max_length=24)]
    note: Annotated[str | None, Field(default=None, max_length=500)] = None


def _in_company(ctx: RequestContext, company_org_id: uuid.UUID, fn: Any) -> dict[str, Any]:
    """Run `fn` inside the company's records (the vendor's own rows only), then return to
    the vendor's own."""
    if company_org_id not in companies_of_vendor(ctx.db):
        raise HTTPException(404, "Not found")
    set_tenant_context(
        ctx.db, org_id=company_org_id, org_kind=OrgKind.BUYER, user_id=ctx.principal.user_id
    )
    try:
        ensure_available(ctx.db, company_org_id, service.CAPABILITY)
        return _run(fn)
    finally:
        set_tenant_context(
            ctx.db,
            org_id=ctx.principal.org_id,
            org_kind=OrgKind.VENDOR,
            user_id=ctx.principal.user_id,
        )


@router.get("/payables/me/gst/{company_org_id}")
def my_gst(company_org_id: uuid.UUID, ctx: VendorCtx) -> dict[str, Any]:
    """The vendor's GST tab for one company: return months with GSTR-1 / GSTR-3B and the
    proof, and its invoices not reconciled with the company's GSTR-2B."""
    vendor = ctx.principal.org_id
    return _in_company(
        ctx, company_org_id, lambda: gst_proofs.for_vendor(ctx.db, company_org_id, vendor)
    )


@router.post("/payables/me/gst/{company_org_id}/proofs", status_code=201)
def submit_gst_proof(company_org_id: uuid.UUID, body: ProofIn, ctx: VendorCtx) -> dict[str, Any]:
    """Upload the filing acknowledgement (ARN) or challan (CPIN) for a return month."""
    return _in_company(
        ctx,
        company_org_id,
        lambda: gst_proofs.submit_proof(
            ctx.db,
            company_org_id=company_org_id,
            vendor_org_id=ctx.principal.org_id,
            user_id=ctx.principal.user_id,
            return_month=body.return_month,
            arn=body.arn,
            note=body.note,
        ),
    )
