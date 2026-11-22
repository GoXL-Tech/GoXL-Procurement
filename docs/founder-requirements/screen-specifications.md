# Screen specifications (founder reference)

Source: *Procurement Suite — user journey and screen map*, 17 Nov 2026 ("JM", pages cited as
JM p.N), and the Screen Flow walkthrough ("SF") with its 40 screenshots
(`docs/reference/screens/`, cited by file prefix). Transcribed, not invented. Where this
document adds anything it is marked **Production note** (a change required to turn the
demo into a product) or **Gap** (something the sources do not say).

The reference's demo data and simulations are described as the reference behaves; they
are not requirements.

---

## 1. Sign in
**Stage 1 · every user** · JM p.6–7 · screenshot 01

- **Shows:** step 1 picks the demo type (manufacturer, EPC contractor, general contractor);
  step 2 takes user ID and password. Lists demo logins with each role's access scope.
- **Actions:** sign in; fill a demo login in one click.
- **Scope by role:** CEO — read-only company summary; department user — own department;
  Project Manager — own projects; vendor — own RFQs, POs, invoices.
- **Next:** role home — Dashboard (most roles), Inventory (store roles), Vendor Portal
  (vendors), CEO Summary (CEO).
- **Production note:** demo-type picker, demo-login table and visible passwords are removed.
  Business model belongs to the organisation, not to the sign-in. Sign-in adds self-service
  registration entry points (JM p.3 "Add self-serve sign-up") with email or mobile OTP
  (journey diagram, stage 1).

## 2. Company Registration & Organisation Chart
**Stages 1–2 · Super Admin** · JM p.7–10 · screenshots 02, 02a–02d

- **Shows:** a card per registered company (size, employees, purchase team, sites, approval
  flow); counts of companies by size, the active company, total employees, people mapped.
- **Wizard step 1 — company size:** employee count → suggested size (small ≤~50, medium
  ~50–500, large 500+) with who it suits and a preview of its requisition and award/PO flow.
- **Step 2 — details:** company name\* and business type\* (required), GSTIN, PAN, CIN,
  address, city, state, employees, purchase team size, sites, contact, email, phone.
- **Step 3 — people and org chart:** suggested structure pre-filled for the size; edit name,
  designation, system role, reports-to; live chart. Every row needs a name or must be
  removed (validation message in 02d).
- **Step 4 — flow and register:** review, register, optionally activate at once.
- **Actions:** Register new company; Chart and flow; Activate (switches the suite to that
  company's identity, approval flow, rules and modules).
- **Next:** Organisation Setup and Rules.
- **Production note:** in the reference the software owner registers many companies and
  "Activate" switches between them. In production a buyer registers itself and the wizard
  sets up *its own* organisation; switching between companies becomes a Platform
  Administrator function (ADR-0003).
- **Gap:** step 4 screenshot shows the org chart; the review/approval-flow panel itself is
  not shown.

## 3. Organisation Setup & Rules
**Stage 2 · Super Admin only** · JM p.10–11 · screenshot 03

- **Shows:** four size presets (Simple flow (recommended), Small business, Mid-size company,
  Large enterprise), each with who it suits, its approval bands and its rules; the current
  profile ("3 approval bands · 12 of 12 optional modules on").
- **Preset rules:** see `approval-matrix.md` §3.
- **Actions:** apply a preset (approval bands, rules and visible modules switch together);
  set minimum quotations before award (fewer needs written justification); set 3-way
  match tolerance; require a reason when award is not to L1; switch optional modules on or
  off; rename designations.
- **Next:** Approval Workflow Setup.
- **Gap:** which 12 modules are "optional", and which 7 the Small preset hides.

## 4. Approval Workflow Setup
**Stage 2 · Super Admin only** · JM p.11–12 · screenshot 04

- **Shows:** three tabs — (1) Requisition approval (before RFQ), (2) Vendor award approval
  (after quotations), (3) Payment approval (before payment). Each shows value bands for the
  company default or one project.
- **Actions:** customise a project or revert to company default; add or remove an approver
  in a band (reorder up/down); add an amount band (up to 8; limits must keep rising);
  remove a band; save each workflow. Payment approvers sign in the order shown; the
  accountant then releases payment.
- **Rules shown on screen:** band limit is "landed value up to (₹)"; changes apply to *new*
  requests only — in-progress requests keep their chain; "Of the project" steps can only be
  actioned by the person assigned to that project in Project Teams.
- **Next:** Access Control.

## 5. Access Control (Users & Access Control)
**Stage 2 · Super Admin only** · JM p.12–13 · screenshot 05

- **Shows:** two tabs, Per-person access and Designation defaults. Accounts list (41 in
  demo). For a person: credentials, account active, project access, department scope, site
  scope (which sites they can call off for), modules they can see (26), rights/actions (16).
- **Actions:** create a user (full name, designation, user ID, password ≥6 characters,
  department, project access, department and site scope, visible modules, rights);
  generate a new password; reset a person to the designation default; untick "account
  active" to block sign-in immediately.
- **Next:** Vendor Management.
- **Production note:** the reference shows each user's password to the Super Admin. In
  production passwords are never displayed; "generate new password" becomes "send
  password-set link". The password minimum rises from 6 (reference) to a policy-compliant
  length (proposed 12).
- **Gap:** full lists of the 26 modules and 16 rights; one right is labelled "undefined" in
  the reference (a prototype defect).

## 6. Vendor Management
**Stage 2 · Super Admin verifies; Procurement browses** · JM p.13–14 · screenshots 06, 06a

- **Shows:** counts — registered, approved (eligible for RFQs), pending verification (GST,
  PAN, bank check), suspended or blacklisted (excluded automatically). Filters: kind,
  category, state, status. Table: vendor, code, GSTIN, location, categories, type,
  performance score, on-time %, orders, status.
- **Register vendor form:** name\*, GSTIN\*, PAN, contact person, phone, email, city, state,
  vendor kind (material supplier / service provider), type (manufacturer, trader, stockist,
  fabricator, distributor), product categories, service/work categories, payment terms,
  certificates, documents (GST certificate, PAN, cancelled cheque). At least one category\*.
- **Actions:** submit for verification; verify and approve; suspend; reinstate.
- **Next:** Project and CAPEX Setup.
- **Production note:** the reference keeps one vendor list per company. Production uses a
  global vendor profile with platform verification plus a separate relationship per buyer
  (ADR-0004). This screen becomes the buyer's view of *its relationships*.

## 7. Project & CAPEX Setup
**Stage 3 · Super Admin** · JM p.14–17 · screenshots 07a–07d

- **Step 1 — industry and project:** pick a demo project, *or* upload a setup workbook
  (sheets Project, BOQ, optional Departments; loads straight to review), *or* choose the
  business model (EPC contractor; Civil & infrastructure contractor; Manufacturing / plant
  capex; Other contractor / service company) then enter project name, client, contract /
  project value (₹ Cr), duration in months, start date.
- **Step 2 — upload BOQ or tender:** tender copy (PDF/Word; reference *simulates* AI
  extraction of completion period, LD, defect liability, EMD); BOQ or procurement list
  (Excel/CSV with Description, UoM, Quantity, Rate; Category and Item Code optional;
  categories auto-detected); other documents; paste BOQ lines; sample BOQ and CSV template.
- **Step 3 — review and CAPEX:** BOQ lines (item code, description, type material/service,
  UoM, category, department, driver qty, × factor, + waste %); tender value (qty × tender
  rate), CAPEX budget after target saving %, planned saving; quantity formulator; add line.
- **Step 4 — departments and create:** tick departments, name each head, CAPEX share %
  (must total 100%), assign project managers and engineers-in-charge, then Create project
  and CAPEX plan.
- **Builds:** item list, CAPEX, procurement calendar, departments.
- **Next:** Project Teams.

## 8. Project Teams
**Stage 3 · Super Admin only** · JM p.17–18 · screenshot 08

- **Shows:** per project, its team (person, role on project, other projects, status), its
  sites and its stores with manager and in-charge.
- **Actions:** assign a project manager or engineer-in-charge; add a site; add a store;
  remove a person. A site with bulk allocations or call-offs cannot be removed. Each person
  then sees only their assigned projects.
- **Next:** Department Views.

## 9. Department Views
**Stage 3 · every department sees its own** · JM p.18–19 · screenshot 09

- **Shows:** a card per department with head, CAPEX share % and open requisitions, plus
  the project's stores. Opening a department shows requisitions raised, awaiting approval,
  CAPEX allocation and committed so far (red when over allocation); its requisitions and
  expected deliveries.
- **Actions:** raise requisition; Super Admin can add or edit departments.
- **Next:** Material and Service Master.

## 10. Material Master and Service Master
**Stage 3 · Procurement and engineering** · JM p.19–20 · screenshots 10, 10b

- **Material Master:** controlled item list with specification, HSN, UoM, tender, CAPEX and
  benchmark rates, last purchase, approved, ordered and pending quantity, remaining budget.
  Add an item (code, description, category, UoM, HSN, tender and CAPEX rates, approved
  quantity, benchmark rate, approved brands) or bulk upload from Excel. Each item shows
  historical purchase prices and a Raise requisition button.
- **Service Master:** scope of work, SAC, unit, tender and CAPEX rates, approved, awarded
  and balance quantity, source. Filled automatically from the tender or BOQ during project
  setup; add or import more. Counts: services, approved scope value, balance to award,
  categories.
- **Next:** AI Procurement Planner.

## 11. AI Procurement Planner (with Tender & Project Plan)
**Stage 4 · Procurement and engineering** · JM p.20–22 · screenshots 11, 11b

- **Planner shows:** tabs AI procurement plan, Central consolidation, Notification log.
  Counts: items in plan, overdue to procure (RFQ date passed), delay at risk (days), LD
  exposure if ignored (0.5% a week, capped at 5%). A banner names items to requisition now.
  Plan table: item, department/project, quantity, release-RFQ-by date, lead time, needed on
  site, status, delay risk, AI suggestion, raise requisition / notified.
- **Actions:** Run AI scan and notify engineering.
- **Tender & Project Plan shows:** project, duration, tender documents (reviewed count),
  high-risk conditions; tabs Tender documents, Conditions & AI comments, Project bar charts.
  Per condition: AI comment and suggested action; add team comment; mark reviewed.
- **Reference note on screen:** "Automatic reading of PDF tender text (clauses, BOQ tables)
  is simulated in this prototype and planned for the backend phase."
- **Next:** Material Requisitions.
- **Gap:** Central consolidation tab and Project bar charts tab are not shown.

## 12. Material Requisitions
**Stage 4 · engineers, department heads and store managers raise; procurement picks up** ·
JM p.22–23 · screenshots 12, 12a

- **Shows:** pipeline strip with counts per status (Awaiting Approval, Submitted, RFQ
  Issued, Quotes Received, Negotiation, Pending Approval, PO Issued, Delivered); banner for
  requisitions awaiting your approval; AI Planner nudges with Raise requisition; filters by
  status, type, priority (Critical, Urgent, Normal); table — requisition, material/service,
  quantity, required by, priority, estimated budget, status, department/store/raised by.
- **New requisition:** first choose Material (BOQ / project item from Material Master,
  checked against approved quantity and stock), Service / work (after approval follows the
  same RFQ → comparison → award flow, ending in a Service Order), or Small store items
  (consumables, PPE, tools, stationery; shows what the store bought before).
- **Form:** project, requesting department, item or material, quantity, required delivery
  date, store or location, priority, estimated rate or budget, technical specification,
  remarks, drawings. Service: work description, SAC, scope.
- **Stock guard:** when existing stock covers the need, a justification is required.
  Mid-size and large presets block; simple and small warn.
- **Actions:** New requisition, Bulk upload (Excel), Release RFQ once approved. On submit the
  value picks the approval chain and the raiser's own role is skipped. Approvers act on this
  screen: Review shows value, raiser and each approval step, with Reject, Clarify, Approve.
- **Next:** RFQ Management.
- **Gap:** the service and small-store-item forms are not shown.

## 13. RFQ Management
**Stage 5 · Procurement Officer or Manager** · JM p.23–25 · screenshots 13, 13a

- **Shows:** flow tracker (Requisition raised → PM/Eng. approval → Procurement → Vendors
  submit rate → Negotiation → AI re-check & send → Finance/CEO approval → Order released);
  filter Materials / Services / both; counts — new requisitions (awaiting RFQ), open RFQs,
  pending release (need manager approval), quotes received. Tabs: Requisition queue, All
  RFQs, Final approval, Orders released.
- **Create RFQ:** pick a requisition, choose at least two vendors. AI suggests approved
  vendors by category, proximity to project state and past performance (score, "why
  matched"; top 5 pre-selected). Set quotation deadline, send via (email, vendor portal),
  commercial terms.
- **Release rule:** a Manager releases at once; an Officer's RFQ is saved as Pending Release
  for a Manager to approve.
- **Actions:** send reminder; simulate vendor responses (prototype only); close RFQ; open
  comparison; New bulk RFQ (rate contract with site call-offs). The Final approval tab lets
  Finance or the CEO approve here, and the order releases automatically.
- **Next:** vendors quote in the Vendor Portal.
- **Production note:** "Simulate vendor responses" does not exist in production builds.

## 14. Vendor Portal
**Stages 5–6 · vendor only** · JM p.25–27 · screenshots 14, 14a, 14b

- **Shows:** vendor name, city, GSTIN. Tabs: Dashboard, RFQs & quotations, Negotiation,
  Purchase orders, Invoices, Service orders, My statement, GST filing. Dashboard counts —
  new RFQ invitations, open RFQs, quotations submitted, negotiation requests, awarded POs,
  deliveries scheduled, invoices submitted, buyer rating; Action required list.
- **Quote form:** rate per line (basic rate), GST %, freight total, other/delivery charges,
  delivery days, validity days, advance %, credit days, technical compliance, make/brand
  offered, deviations/remarks. Offer summary computes basic value, freight + other, landed
  (ex-GST), GST, total offer, landed rate per unit. Enter online or upload PDF/Excel.
  Quotation PDF available.
- **Rules:** a quote is sealed. Revision only inside a negotiation round, through Submit
  revised rate.
- **After award:** acknowledge the PO (buyer notified); share dispatch details (date, LR or
  docket number); submit invoice (number, date, quantity, rate against PO rate, freight);
  submit running-account bills for service orders; upload GST proof for Finance to verify.
- **Next:** AI Quotation Comparison (buyer side).
- **Production note:** a vendor working with several buyers must select a buyer context;
  nothing from one buyer is visible in another's context (ADR-0004).
- **Gap:** only Dashboard, RFQs and the quote form are shown; six tabs are not.

## 15. AI Quotation Comparison
**Stage 5 · Procurement, engineering, Finance** · JM p.27–28 · screenshot 15

- **Shows:** comparative statement ranked L1, L2, L3… by landed rate with variance analysis;
  reference rates (tender, CAPEX, market — market marked *simulated*) beside the quotes;
  counts — lowest landed, highest landed with spread over L1, average quotation, potential
  saving against tender; chart of landed rate versus references; AI recommendation
  (marked *simulated analysis*).
- **Warnings:** flagged where a landed rate exceeds tender or CAPEX rate. The AI
  recommendation does not simply pick the cheapest bid.
- **Recommendation weighting shown:** price 50 · delivery 15 · technical compliance 15 ·
  payment terms 10 · vendor performance 10; non-compliant bids excluded automatically.
- **Actions:** export; request technical clarification; send for PO approval (or place bulk
  order for a bulk RFQ); choose vendor to award with justification. A reason is mandatory
  when the award is not to L1.
- **Next:** Negotiation and Reverse Auction, or straight to approval.

## 16. Negotiation and Reverse Auction
**Stage 5 · Procurement with engineering. Switched off in the general-contractor model** ·
JM p.28–29 · screenshot 16

- **Shows:** material, quantity, need-by date; best landed rate now against tender and CAPEX;
  negotiated saving so far; negotiation status and shortlist; round control; negotiation
  history (initial quote, each round, latest landed, reduction %, rank); price trajectory.
- **Steps:** propose a shortlist of at least two vendors; Engineering and Procurement each
  approve it; start a round (type, deadline, invited vendors, internal target hidden from
  vendors); vendors respond, or run a live auction; close the round; finalise with awarded
  vendor, final rate, reduction against initial rate, remarks. One round at a time.
- **Next:** the AI comparison refreshes with negotiated rates, then goes for approval.

## 17. Approval Workflow
**Stage 5 · order approvers** · JM p.29–30 · screenshots 17, 17a

- **Shows:** counts — in progress, waiting for me, approved (all time), value in approval
  (landed ex-GST). Tabs: Waiting for me, All requests, Workflow settings. A request shows
  material, selected vendor (rank, performance, landed rate vs tender and CAPEX), the chain
  with each step's person and timestamp, comments, link to the comparative statement.
- **Actions:** Approve, Reject, Request clarification. The requester answers with Respond
  and resubmit. Every step carries a timestamp and comment; the audit trail is complete.
- **Result:** final approval generates the Purchase Order automatically.
- **Workflow settings tab:** approval chains by value (read-only, link to Approval Workflow
  Setup), 3-way match tolerance, role permissions and limits table.
- **Next:** Purchase Orders, Delivery and Invoices.
- **Production note:** "Super Admin can act on behalf of any step (demo)" is not carried
  over.

## 18. Purchase Orders, Delivery and Invoices
**Stages 5–6 · Procurement, stores, Finance** · JM p.30–31 · screenshots 18, 18a, 18b

- **Shows:** counts — live POs (value incl. GST), awaiting acknowledgement, pending
  deliveries (with overdue), invoices to action (with mismatches). Tabs: Purchase orders
  (All / Open / Closed; PO, call-off link, vendor, material, qty, value, delivery due,
  received %, acknowledgement, status, order), Delivery and GRN, Invoices and 3-way match
  (invoice, PO/vendor, qty, rate vs PO rate, amount incl. GST, match result, status).
- **PO steps:** print or save PDF; record vendor acknowledgement; record dispatch; record
  GRN.
- **Invoice steps:** record invoice; Run verification (PO, GRN and invoice within rate
  tolerance) → Verified or Mismatch, or Override with a comment. Payment approvers then sign
  in order by amount band; a GST hold blocks approval. The accountant finishes with Pay and
  record UTR.
- **Next:** Receive Material, GST Verification, then Party Ledger and Payments.
- **Reference note on screen:** the three-way match is labelled "simulated".
  **Production note:** it is deterministic code (ADR-0009), not a simulation.

## 19. Receive Material
**Stage 6 · Store In-charge, for their own store** · JM p.31 · screenshot 19

- **Shows:** counts — expected deliveries (with overdue), challans awaiting GRN, GRNs
  recorded (material / service), site purchases (challan + bill, ≤ ₹50,000), awaiting your
  confirmation (in-charge). Tabs: Material deliveries, Challans & material GRNs, Service
  GRN, Site purchases (≤ ₹50,000), For in-charge confirmation.
- **Challan fields:** challan number and date, quantity as per challan, vehicle number,
  LR or docket number, receiving store, photo or PDF, remarks. A challan number already
  recorded for the PO is refused.
- **GRN fields:** quantity received, quantity rejected, quality inspection, received-on
  date, remarks (heat numbers, damage, shortages).
- **Actions:** Upload challan, Record GRN, Record service GRN, Record site challan and bill,
  Confirm receipt. Stock updates automatically.
- **Next:** the vendor invoices, then Invoices and 3-way match.
- **Gap:** Service GRN, Site purchases and confirmation tabs are not shown.

## 20. GST Verification
**Stage 6 · Finance** · JM p.32 · screenshot 20

- **Shows:** per vendor whether GSTR-1 is filed and GST paid (GSTR-3B); per invoice whether
  it reconciles with GSTR-2B so ITC can be claimed. Counts — ITC eligible (matched), ITC at
  risk, vendors to chase, payments on GST hold. Tabs: Invoice reconciliation, Vendor GST
  compliance, HSN-wise summary. Statuses seen: Awaiting GSTR-1, Not in GSTR-2B, GST not paid
  by vendor, Vendor GSTIN cancelled (ITC not allowed), Value mismatch. Data source: a
  *simulated* GSTN feed or an uploaded GSTR-2B.
- **Actions:** Sync GST portal, Upload GSTR-2B, Run reconciliation; per invoice — Hold
  payment, Release GST hold, Mark reconciled (manual), Ask vendor to file or pay GST, Verify
  the proof a vendor uploads.
- **Effect:** payment approval is blocked while an invoice is on GST hold.
- **Next:** payment approval on the invoice.

## 21. Bills and Payables
**Stage 6 · Finance and project managers** · JM p.32 · screenshot 21

- **Shows:** total pending bills, overdue, due in the next 7 days, delivered but not yet
  invoiced (accrued liability). Ageing chart, project-wise pending bills, vendor-wise
  outstanding, list of all pending bills — covering legacy invoices and those raised in
  the suite.
- **Actions:** send payment reminders.
- **Next:** Party Ledger and Payments.
- **Gap:** how legacy invoices enter the system (import format) is not specified.

## 22. Party Ledger and Payments
**Stage 6 · Accounts releases; others view** · JM p.32–33 · screenshots 22, 22a

- **Shows:** total payable to parties, advances / debit balances, payments recorded (and how
  many match the bank statement), payments without UTR. Tabs: Party-wise summary, Party
  ledger, Payments and UTR match.
- **Ledger columns:** date, type, reference or UTR, particulars, project, debit, credit,
  running balance, with TDS and retention.
- **Payment register:** payment, paid to (against RA bill / retention / invoice, project),
  amount, mode, bank, UTR/reference, bank match.
- **Actions:** on-account or advance payment (shows as debit, nets off future bills); Add
  UTR; Upload bank statement (Excel/CSV with UTR/reference, debit amount, date); Match
  payments; Mark matched; Export.
- **End of journey:** the vendor sees the invoice as Paid in the Vendor Portal and in My
  statement.
- **Gap:** TDS rates/sections and retention percentage and release rules are not specified.

---

## Screens named but not specified (not among the 22)

CEO Summary, Dashboard, Projects & Budget, Market Rate Intelligence, Bulk Orders &
Call-offs, Service Orders, Inventory & Assets, Analytics & Reports, Past Data & Forecast,
Notification Center, AI Procurement Assistant. JM p.4 says to keep all of them; it gives
one line each at most. They are recorded in `docs/product/screen-inventory.md` and in the
missing-material list.
