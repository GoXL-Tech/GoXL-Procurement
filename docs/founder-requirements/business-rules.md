# Business rules

Every rule cites its source. **F** = founder brief v2.0 section; **JM** = journey PDF page;
**SC** = screenshot. Rules marked *(proposed)* are not in the founder sources and need
approval before they become binding.

## Registration and organisation

| ID | Rule | Source |
|---|---|---|
| BR-001 | Buyers and vendors self-register with email or mobile OTP and choose Buyer or Vendor. | F §5 st.1; diagram |
| BR-002 | GSTIN and PAN are checked through a configured verification integration; verification status is always visible; a simulated check never shows "verified". | F §5 st.1, §10 |
| BR-003 | Company name and business type are required in the wizard. | JM p.7 |
| BR-004 | Employee count suggests a size; the chosen preset sets approval bands, rules and visible modules together. | JM p.7, p.10 |
| BR-005 | Every org-chart row has a name or is removed before continuing. | SC 02d |
| BR-006 | Department CAPEX shares total exactly 100%. | JM p.15 |
| BR-007 | A site with bulk allocations or call-offs cannot be removed. | JM p.17 |
| BR-008 | Each person sees only assigned projects; department logins see only their department's requisitions, items and deliveries. | JM p.17; SC 05 |
| BR-009 | Unticking "account active" blocks sign-in immediately. | SC 05 |

## Vendors

| ID | Rule | Source |
|---|---|---|
| BR-101 | Vendor name, GSTIN and at least one category are required. | JM p.13 |
| BR-102 | A vendor is not procurement-eligible until the company has checked it (step 1) **and** given final approval (step 2). | Founder 25 Nov 2026 (ADR-0016); was F §8 |
| BR-103 | Suspended or blacklisted vendors are excluded automatically from matching and RFQs. | SC 06 |
| BR-104 | One company's checks and decisions about a vendor are never visible to another company or to GoXL. | ADR-0016 |
| BR-105 | One global vendor account per GSTIN *(proposed)*. | ADR-0004 |

## Projects and requisitions

| ID | Rule | Source |
|---|---|---|
| BR-201 | Requisition types: material, service/work, small store items. | SC 12a |
| BR-202 | Material requisitions are checked against approved quantity and stock. | SC 12a |
| BR-203 | Stock guard: if stock covers the need, a justification is required; Simple/Small warn, Mid-size/Large block. | JM p.22; F §5 st.4 |
| BR-204 | The requisition's value selects the approval chain; the raiser's own role is skipped. | JM p.22 |
| BR-205 | Reject and Clarify return the item to the requester, who resubmits. | SF footer; JM p.29 |
| BR-206 | Requisitions stay centralised with procurement. | JM p.2 |
| BR-207 | LD exposure shown by the planner = 0.5% per week of delay, capped at 5%. | JM p.21 |

## Sourcing

| ID | Rule | Source |
|---|---|---|
| BR-301 | An RFQ needs at least two vendors. | JM p.24 |
| BR-302 | A Manager releases an RFQ at once; an Officer's RFQ is Pending Release until a Manager approves. | JM p.24 |
| BR-303 | AI vendor suggestions use approved vendors only, ranked by category, proximity to the project state and past performance. | JM p.24 |
| BR-304 | A submitted quotation is sealed; revision only inside a negotiation round. | JM p.25 |
| BR-305 | Ranking is by landed rate (basic + freight + other charges, ex-GST), not basic price. | JM p.27; SC 14b |
| BR-306 | Landed rate above tender or CAPEX rate is flagged. | JM p.27 |
| BR-307 | Minimum quotations before award per preset (2 or 3); fewer requires written justification. | JM p.10 |
| BR-308 | Award to anyone other than L1 requires a reason. | JM p.10, p.27 |
| BR-309 | AI recommendation never auto-awards; it may recommend a non-L1 bid with reasons. | JM p.27; F §10 |
| BR-310 | Negotiation shortlist ≥2 vendors, approved by Engineering and by Procurement. | JM p.28 |
| BR-311 | Internal target rate is never visible to vendors. | JM p.28 |
| BR-312 | Only one negotiation round at a time. | JM p.28 |
| BR-313 | After negotiation the comparison refreshes with negotiated rates. | JM p.28 |
| BR-314 | Negotiation and Market Rate Intelligence are off for the general-contractor model by default. | JM p.4 |

## Orders and receipt

| ID | Rule | Source |
|---|---|---|
| BR-401 | Final award approval generates the PO automatically. | JM p.29 |
| BR-402 | Vendor acknowledges PO; buyer is notified. | JM p.25 |
| BR-403 | A challan number already recorded for the same PO is refused. | JM p.31 |
| BR-404 | Store In-charge records receipt only for their own store. | JM p.31 |
| BR-405 | Stock updates from validated GRN quantities (received − rejected) exactly once. | JM p.31; TP E2E-10 |
| BR-406 | Site purchases by challan and bill are limited to ₹50,000. | SC 19 |
| BR-407 | Bulk call-offs cannot exceed ordered or allocated quantity *(from testing playbook)*. | TP E2E-13 |

## Finance

| ID | Rule | Source |
|---|---|---|
| BR-501 | Three-way match compares PO, GRN and invoice quantity and rate within the configured tolerance → Verified or Mismatch. | JM p.31 |
| BR-502 | A mismatch holds the invoice until corrected or overridden with a mandatory comment. | SF footer; JM p.31 |
| BR-503 | Duplicate invoices are blocked or flagged *(from testing playbook)*. | TP E2E-11 |
| BR-504 | Payment approval is blocked while an invoice is on GST hold. | JM p.32 |
| BR-505 | Manual GST reconciliation is allowed with an audit trail. | JM p.32; F §5 st.6 |
| BR-506 | Payment approvers sign in band order; Accounts then releases and records the UTR. | JM p.11, p.31 |
| BR-507 | The platform records payments; it never initiates a bank payment. | F §5 st.6 |
| BR-508 | Payments without UTR are counted and flagged. | JM p.32 |
| BR-509 | On-account / advance payments appear as debit and net off future bills. | JM p.33 |
| BR-510 | Vendor sees Paid in the Vendor Portal and My statement once recorded. | JM p.33 |

## Cross-cutting

| ID | Rule | Source |
|---|---|---|
| BR-901 | Every approval step stores person, timestamp and comment; the audit trail is complete. | JM p.29 |
| BR-902 | Approval-chain changes apply to new requests only. | SC 04 |
| BR-903 | Simulated data is visibly marked "simulated". | F §10; SC 15, 20 |
| BR-904 | AI never approves vendors, awards, issues financial commitments or releases payments. | F §10 |
| BR-905 | Money uses exact integer arithmetic; AI output is never the source of a financial figure. | F §10 |

## Missing rules (need founder input)

TDS sections and rates; retention percentage and release; GST place-of-supply handling for
the IGST vs CGST+SGST split; rounding rules per document; quote validity expiry behaviour;
PO revision rules; over-receipt tolerance; partial invoicing against partial GRN;
delegation of approvals.
