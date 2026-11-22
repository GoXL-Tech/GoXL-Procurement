# Six-stage journey

From the journey diagram and JM p.1–2. Colours in the diagram: buyer blue, vendor green,
AI/platform purple, shared grey.

| Stage | Buyer company | Vendor | AI / platform | Screens |
|---|---|---|---|---|
| **1. Register** | Signs up with email or mobile OTP; chooses Buyer | Signs up; chooses Vendor | Verifies business: GSTIN + PAN check | Sign in, Company Registration, Vendor sign-up |
| **2. Fill in details** | Picks industry model (EPC · Civil · Mfg · General contractor); four-step wizard: size, details, people and org chart, approval flow (preset applied) | Vendor registration: name, GSTIN, PAN, contact, city, type (manufacturer, trader, stockist, fabricator), categories, certificates | Vendor stays Pending Verification until approved; then eligible for RFQs | Company Registration wizard, Org Setup & Rules, Approval Workflow Setup, Access Control, Vendor Management |
| **3. Set up project** | Industry + project name, client, dates; uploads BOQ, tender or procurement list; reviews CAPEX; creates departments + project team | Waits in the vendor directory; approved vendors become matchable to RFQs | Reviews tender clauses (LD, price variation) and CAPEX against rates | Project & CAPEX Setup (4 steps), Tender & Project Plan, Departments, Project Teams, Material/Service Master |
| **4. Raise material request** | Level 1 Engineer raises requisition; climbs approval levels by value (L2 Project/Engg Head; L3 Procurement Manager + Finance; L4 CEO/Admin above value band) | — | Planner nudges: time to procure; requisitions stay centralised with procurement | AI Procurement Planner, Material Requisitions, Approval Workflow, Notification Center |
| **5. RFQ to purchase order** | Releases RFQ, compares, negotiates or auctions, selects vendor, approval by order value, PO issued | Submits quote in the Vendor Portal | Matches vendors (category, location, past performance), sends RFQ; ranks L1/L2/L3 by landed cost; shows market rates | RFQ Management, AI Quotation Comparison, Negotiation & Auction, Approval Workflow, Vendor Portal |
| **6. Deliver and pay** | Store logs challan + GRN; payment approved by amount band; Accounts releases payment, UTR logged | Acknowledges PO, delivers, invoices; sees Paid, ledger updated | 3-way match (PO, GRN, invoice) + GST (GSTR-2B) check; a mismatch holds payment | Receive Material (GRN), POs & Invoices, GST Verification, Bills & Payables, Party Ledger |

## Dependencies that must hold

- A vendor cannot receive an RFQ until it is platform-verified **and** approved by that
  buyer (ADR-0004).
- An RFQ is created from an approved requisition (or as a bulk RFQ). Whether an RFQ can
  exist without a requisition when the Requisitions capability is not licensed is an open
  packaging question (D29).
- A PO comes only from a fully approved award.
- A GRN references a PO; an invoice references a PO and is matched to its GRNs.
- Payment approval requires a Verified (or overridden) invoice with no active GST hold.
- Paid is recorded with a UTR by Accounts; the vendor's view updates from that record.

## Status lifecycles (JM p.5)

| Record | Path | Interruptions |
|---|---|---|
| Requisition | Draft → Awaiting Approval → Submitted (JM p.5). Founder brief v2.0 §5 also lists **Approved**; screen 12 shows live labels such as "Awaiting Procurement Manager". All are preserved as distinct statuses; their order and meaning is open (D17c). | Rejected, Clarification (return to requester) |
| Sourcing | RFQ Issued → Quotes Received → Negotiation → Pending Approval | — |
| RFQ | Pending Release → Open → Closed | — |
| Order | PO Issued → Acknowledged → Part Delivered → Delivered | — |
| Invoice and payment | Verified (or Mismatch) → Approved → Paid | Mismatch holds; GST hold blocks approval |
| Vendor (global) | Pending Verification → Approved | Suspended, Blacklisted |
| Vendor (per buyer) | see ADR-0004 | — |
