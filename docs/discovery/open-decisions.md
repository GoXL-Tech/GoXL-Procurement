# Open decision register

Revision 3 (founder brief v2.0). Each open item has a recommended default; a default
becomes binding only when confirmed. "Before" = latest phase that can start without it.

## Open

| ID | Decision | Recommended default | Ref | Before |
|---|---|---|---|---|
| D01 | Supply the original reference application source, or confirm none exists | — | ADR-0011 | Frontend |
| D02b | May customer-hosted installations be white-labelled? | Not in first release; name configurable | ADR-0001 | Phase 8 |
| D03b | Label the provider role "Platform Administrator" (founder text says "platform's authorised Super Admin") | Yes, to keep it distinct from the buyer's Super Admin | ADR-0003 | Phase 1 |
| D04 | New buyer workspace: active immediately or after GoXL activation ("configured onboarding policy") | Configurable; default = after GoXL activation in SaaS | ADR-0002 | Phase 1 |
| D05 | Capabilities given to a newly registered buyer | None until a package is assigned; optional trial package | ADR-0002 | Phase 1 |
| D06 | OTP channels in first release | Email and mobile both (founder requires "email or mobile OTP") | ADR-0002 | Phase 1 |
| D07 | Email and SMS providers | Simulated adapters in dev/test until chosen; production blocked until chosen | ADR-0009 | Phase 1 deploy |
| D08 | SaaS hosting and managed database | — | — | Phase 1 deploy |
| D09 | Procurement Manager also holds vendor-relationship approval by default? | No — Super Admin only, per JM p.13; grantable | ADR-0003 | Phase 1 |
| D10 | Layer B statuses incl. `INVITED`, `INFO_REQUESTED` | Yes | ADR-0004 | Phase 1 |
| D11 | Relationship start: buyer invites, vendor applies, or both | Both | ADR-0004 | Phase 1 |
| D12 | Vendor directory visibility before a relationship | Minimal card only | ADR-0004 | Phase 1 |
| D13 | May a buyer use a vendor not yet platform-verified? | No (founder §8) | ADR-0003 | Phase 1 |
| D14 | Required registration documents (buyer / vendor) | Vendor: GST certificate, PAN; cancelled cheque before first payment. Buyer: none beyond GSTIN/PAN check | ADR-0002 | Phase 1 |
| D15 | GSTIN/PAN/bank change after approval | Back to Pending Verification; payments to new account held | ADR-0004 | Phase 1 |
| D16 (C1) | Three sizes (wizard) vs four presets (setup) | Four presets; employee count suggests Small/Mid/Large; Simple selectable as "recommended" | ADR-0006 | Phase 2 |
| D17 (G1) | Large award band above ₹2 Cr (cut off in screenshot) | Add Super Admin after Project Manager, per JM p.3 | ADR-0006 | Phase 2 |
| D17b (G2) | Payment ladder per preset or one default | One default (≤₹5 L Super Admin; above + CEO) for all presets | ADR-0006 | Phase 2 |
| D17c (C7) | Requisition "Submitted" vs "Approved" | Store APPROVED, display "Submitted" | ADR-0006 | Phase 2 |
| D18 | Same person approving consecutive steps | Not allowed | ADR-0006 | Phase 2 |
| D19 | Approval delegation and escalation | Not in first release | ADR-0006 | Phase 2 |
| D20 (G3) | Which modules are the reference's "12 optional modules"; which 7 the Small preset hides | Supply list; until then all optional modules on for every preset | ADR-0010 | Phase 2 |
| D21 | Civil and manufacturer profile contents; per-project model | Supply list; organisation-level model, project overrides terminology only | ADR-0007 | Phase 2 |
| D22 | GSTIN/PAN verification provider | Manual review + format check, marked "not verified" | ADR-0009 | Phase 1 deploy |
| D23 | GSTR-2B source | File upload first; GSP feed later | ADR-0009 | Phase 7 |
| D24 | LLM provider, data residency | — | ADR-0009 | Phase 3 |
| D25 | Market-rate data source | Manual entry until chosen | ADR-0009 | Phase 5 |
| D26 | Frontend: keep original framework, or controlled port if original is plain HTML | Depends on D01 | ADR-0011 | Frontend |
| D28 | Create a `main` branch for pull-request review | Create from current branch | — | Phase 1 |
| D29 | Can an RFQ exist without a requisition when Requisitions is not licensed? | Yes (direct RFQ by Procurement) | ADR-0010 | Phase 5 |
| D30 | Import of a buyer's existing suppliers | Bulk import as invited profiles, still Layer A verified | ADR-0004 | Phase 2 |
| D31 | TDS, retention, rounding, place-of-supply, quote expiry, PO revision, over-receipt rules | Supply; not invented | business-rules | Phase 6–7 |

## Confirmed

| Decision | Source | Ref |
|---|---|---|
| Product is Go Procurement Suite (GoXL); Meridian is sample data | Founder v2.0 §2 | ADR-0001 |
| Buyer and vendor self-registration, email or mobile OTP | Founder v2.0 §5, §8 | ADR-0002 |
| Two-layer vendor approval: platform verification + independent buyer relationships | Founder v2.0 §8 | ADR-0004 |
| Super Admin is a buyer designation; provider administration is separate | Founder v2.0 §7 | ADR-0003 |
| Founder approval defaults and presets; no invented thresholds | Founder v2.0 §6 | ADR-0006 |
| Business model is configuration; GC has Market Rate Intelligence and Negotiation off | Founder v2.0 §3, §9 | ADR-0007 |
| Record payments only | Founder v2.0 §5 | ADR-0008 |
| Simulated integrations visibly marked | Founder v2.0 §10 | ADR-0009 |
| Modular monolith; 38-module baseline; capabilities separately licensable | Founder v2.0 §9 | ADR-0010 |
| Execution brief (now founder v2.0) is the baseline in place of a separate PRD | Founder v2.0 §4 | — |
| No frontend reconstruction from screenshots; backend first | Founder v2.0 §11, §18 | ADR-0011 |
| AI at five points; never approves, awards, commits or pays | Founder v2.0 §10 | ai-architecture |
