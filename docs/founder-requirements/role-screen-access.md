# Role access defaults: who sees which screen, who can do what

Status: adopted as the **default** on 30 Nov 2026 (Aarya), sent to the client to confirm.
Source: the reference prototype (`frontend/prototype/meridian-procurement-suite.html`,
tables `PERM` — page access by designation — and `ACT` — action permissions), generated
from those tables, not retyped.

Like the approval rules, these are defaults: every company's Super Admin can change what a
role gets (Users & Access Control: role defaults, and grants / denies per person).

## How it is applied
- Starting point stays "no access unless written down". This table is what is written down.
- Each module, when it is built, gives its permissions to the roles shown here (a small
  access migration with the source noted). The Super Admin keeps every right (ADR-0016).
- Screens marked Super Admin only (the Super Admin menu group) stay Super Admin only.
- Applied so far (acc_0007), for the screens already built:
  - Vendor Management: Procurement Manager and Procurement Officer can see it
    (`vendors.view`). Adding and approving vendors stays with the Super Admin.
  - Notification Center: Procurement Manager, Procurement Officer, Project Manager and
    Accounts / Finance can send reminders (`notifications.send`, prototype action "notify").
  - Approval Workflow needs no screen permission: anyone whose role is in a chain sees
    their own "waiting for me" list. Seeing *all* requests stays with the Super Admin.
  - Party Ledger & Payments (acc_0008): Procurement Manager, Procurement Officer, Accounts
    / Finance and CEO can see it (`payables.view`); Accounts / Finance records and releases
    payments (`payables.pay`) and keeps opening balances and reversals (`payables.manage`).
  - Service Orders (acc_0009): see — CEO, Procurement Manager and Officer, Project Manager,
    Engineer-in-charge, Engineering Head, Accounts; create / release — Procurement Manager and
    Officer, Project Manager; certify RA bills — Procurement Manager, Engineering Head,
    Project Manager, Engineer-in-charge; approve RA bills — Engineering Head, Project Manager.
  - GST Verification (acc_0010): Procurement Manager, Accounts / Finance and CEO can see it
    (`payables.gst.view`); Accounts / Finance uploads GSTR-2B and holds / releases
    (`payables.pay`).
  - Past Data & Forecast (acc_0012): CEO, Procurement Manager, Procurement Officer and
    Accounts / Finance can see it (`reporting.view`); importing past data stays with the
    Super Admin (`reporting.import`).
  - Analytics & Reports (acc_0019): CEO, Procurement Manager and Accounts / Finance see the
    management analytics and the reports and export them (`reporting.reports.view`); the
    Audit log tab is the history log, Super Admin only (`history.view`).
  - Inventory & Assets (acc_0013): see — CEO, Procurement Manager and Officer, Project
    Manager, Engineer-in-charge, Engineering Head, Accounts / Finance, Store Manager, Store
    In-charge (`inventory.view`); move stock — Project Manager, Engineer-in-charge, Store
    Manager (`inventory.stock.move`); edit assets — Project Manager, Store Manager
    (`inventory.assets.manage`); setting up stores stays with the Super Admin. Store roles
    act only for their own stores (BR-404).
  - Tender & Project Plan (acc_0014): see - CEO, Procurement Manager, Project Manager,
    Engineer-in-charge, Engineering Head, Engineering Officer, Department Head
    (`capex.tender.view`), the eight ticks on that row; decide a condition and mark a
    document read - **the same roles** (`capex.tender.review`), on the founder's
    instruction of 8 Dec 2026, because the action table has no row for reviewing a tender
    clause and the prototype gates it by page access alone (open question O-10). The setup
    wizard's own `capex.view` / `capex.manage` stay Super Admin only.
  - **Tender & Project Plan, corrected 11 Dec 2026:** the founder now says only the
    **Super Admin** may accept, correct or reject a tender clause, replacing the 8 Dec
    instruction that gave `capex.tender.review` to the same eight roles as the screen.
    `acc_0014` has not been changed yet - a new migration must remove those eight rows
    (see `docs/founder-requirements/founder-answers-11dec2026.md`). Seeing the screen
    (`capex.tender.view`) is unaffected.
  - **Tender & Project Plan, 2 Jan 2027 (acc_0030):** the Project Manager, the Procurement
    Manager and the Engineering Head add files, mark them reviewed and write the team's note
    (`capex.tender.contribute`). Deciding a clause stays with the Super Admin.
  - Dashboard and CEO Summary (acc_0017): the Dashboard goes to the **eight** designations
    ticked on its row - Procurement Manager and Officer, Project Manager,
    Engineer-in-charge, Engineering Head, Engineering Officer, Department Head, Accounts /
    Finance (`analytics.dashboard.view`); the CEO Summary to the **CEO** alone
    (`analytics.ceo_summary.view`). The matrix gives the CEO no Dashboard tick and the
    other eight no CEO Summary tick, and the defaults say exactly that. Which of the four
    dashboard views a person lands on is **not** a permission: it follows their
    designation, and any of the four can be asked for by name.
  - AI Procurement Planner (acc_0024): see - CEO, Procurement Manager and Officer,
    Project Manager, Engineer-in-charge, Engineering Head, Engineering Officer,
    Department Head (`planner.view`), the nine ticks on that row; tell engineering -
    Procurement Manager, Procurement Officer, Project Manager (`planner.notify`), the
    "Send notifications" action narrowed to those who can open this screen. **Keeping the
    plan (`planner.manage`) has no row in the action table**: it is given to the five
    designations that raise requisitions and can open the screen, which is a reading and
    not an instruction (question P-1, see `docs/implementation/module-specifications/planner.md`).
  - AI Procurement Assistant (acc_0025): Project Manager, Procurement Officer and Manager,
    Engineer-in-charge, Engineering Head, Accounts / Finance, Store Manager, Store
    In-charge (`procurement_assistant.use`), the ticks on that row. It opens the screen
    only: every answer is checked again against the permission of the module it comes from.
  - History log, Approval Workflow Setup, notification rules: Super Admin only.

## Who sees every project (prototype "Create user" screen)
| Role | Projects |
|---|---|
| Project Manager, Engineer-in-charge | only the projects they are assigned to |
| Department Head | the projects ticked, or all if none ticked; their own department |
| Store Manager, Store In-charge | their own store (journey PDF screen 19) |
| Everyone else (Super Admin, CEO, Procurement, Engineering, Accounts) | every project |

## Screens and actions (✓ = has it by default)

| Screen | SA | CEO | PM | PO | PrM | EIC | EH | EO | DH | AF | SM | SI | V |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **Overview** | | | | | | | | | | | | | |
| CEO Summary | ✓ | ✓ |  |  |  |  |  |  |  |  |  |  |  |
| Dashboard | ✓ |  | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |  |  |
| Department Views | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| **Plan & Request** | | | | | | | | | | | | | |
| Tender & Project Plan | ✓ | ✓ | ✓ |  | ✓ | ✓ | ✓ | ✓ | ✓ |  |  |  |  |
| AI Procurement Planner | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |  |  |  |
| Projects & Budget | ✓ | ✓ | ✓ |  | ✓ | ✓ | ✓ |  |  | ✓ |  |  |  |
| Material Master | ✓ |  | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  | ✓ |  |  |
| Service Master | ✓ |  | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |  |  |  |
| Material Requisitions | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |  |
| **Source** | | | | | | | | | | | | | |
| Vendor Management | ✓ |  | ✓ | ✓ |  |  |  |  |  |  |  |  |  |
| RFQ Management | ✓ | ✓ | ✓ | ✓ | ✓ |  |  |  |  | ✓ |  |  |  |
| AI Quotation Comparison | ✓ |  | ✓ | ✓ |  | ✓ | ✓ |  |  |  |  |  |  |
| Market Rate Intelligence | ✓ |  | ✓ | ✓ |  |  |  |  |  |  |  |  |  |
| Negotiation & Auction | ✓ | ✓ | ✓ | ✓ |  |  | ✓ |  |  | ✓ |  |  |  |
| **Approve & Buy** | | | | | | | | | | | | | |
| Approval Workflow | ✓ | ✓ | ✓ |  | ✓ | ✓ | ✓ |  |  | ✓ |  |  |  |
| Bulk Orders & Call-offs | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |  |  |  |
| Bills & Payables | ✓ | ✓ | ✓ |  | ✓ |  |  |  |  | ✓ |  |  |  |
| Service Orders | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |  | ✓ |  |  |  |
| Party Ledger & Payments | ✓ | ✓ | ✓ | ✓ |  |  |  |  |  | ✓ |  |  |  |
| GST Verification | ✓ | ✓ | ✓ |  |  |  |  |  |  | ✓ |  |  |  |
| Inventory & Assets | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |  | ✓ | ✓ | ✓ |  |
| POs, Delivery & Invoices | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |  |
| Receive Material (incl. Site Purchases) | ✓ |  | ✓ | ✓ | ✓ | ✓ | ✓ |  |  |  | ✓ | ✓ |  |
| **Insights** | | | | | | | | | | | | | |
| Analytics & Reports | ✓ | ✓ | ✓ |  |  |  |  |  |  | ✓ |  |  |  |
| Past Data & Forecast | ✓ | ✓ | ✓ | ✓ |  |  |  |  |  | ✓ |  |  |  |
| Notification Center | ✓ | ✓ | ✓ | ✓ |  |  |  |  |  | ✓ | ✓ | ✓ |  |
| AI Procurement Assistant | ✓ |  | ✓ | ✓ | ✓ | ✓ | ✓ |  |  | ✓ | ✓ | ✓ |  |
| **Super Admin** | | | | | | | | | | | | | |
| Company Registration & Org Chart | ✓ |  |  |  |  |  |  |  |  |  |  |  |  |
| Project & CAPEX Setup | ✓ |  |  |  |  |  |  |  |  |  |  |  |  |
| Project Teams | ✓ |  |  |  |  |  |  |  |  |  |  |  |  |
| Approval Workflow Setup | ✓ |  |  |  |  |  |  |  |  |  |  |  |  |
| Organisation Setup & Rules | ✓ |  |  |  |  |  |  |  |  |  |  |  |  |
| Users & Access Control | ✓ |  |  |  |  |  |  |  |  |  |  |  |  |
| **Vendor side** | | | | | | | | | | | | | |
| Vendor Portal |  |  |  |  |  |  |  |  |  |  |  |  | ✓ |

| Action | SA | CEO | PM | PO | PrM | EIC | EH | EO | DH | AF | SM | SI | V |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Raise a requisition | ✓ |  |  |  | ✓ | ✓ | ✓ | ✓ | ✓ |  | ✓ |  |  |
| Create an RFQ | ✓ |  | ✓ | ✓ | ✓ |  |  |  |  |  |  |  |  |
| Manage RFQs | ✓ |  | ✓ | ✓ |  |  |  |  |  |  |  |  |  |
| Release an RFQ to vendors | ✓ |  | ✓ |  |  |  |  |  |  |  |  |  |  |
| Record a vendor's acceptance or dispatch given outside the portal | ✓ |  | ✓ | ✓ | ✓ |  |  |  |  |  |  |  |  |
| Write the standard terms printed on purchase orders | ✓ |  | ✓ |  |  |  |  |  |  |  |  |  |  |
| Approve a vendor (final step) | ✓ |  |  |  |  |  |  |  |  |  |  |  |  |
| Propose a negotiation | ✓ |  | ✓ | ✓ |  |  |  |  |  |  |  |  |  |
| Technical OK for negotiation | ✓ |  |  |  |  |  | ✓ |  |  |  |  |  |  |
| Procurement OK for negotiation | ✓ |  | ✓ |  |  |  |  |  |  |  |  |  |  |
| Run a negotiation / auction | ✓ |  | ✓ |  |  |  |  |  |  |  |  |  |  |
| Send an award for approval | ✓ |  | ✓ |  |  |  |  |  |  |  |  |  |  |
| Approve (when their role is in the chain) | ✓ | ✓ | ✓ |  | ✓ | ✓ | ✓ |  |  | ✓ |  |  |  |
| Record PO acknowledgement | ✓ |  | ✓ | ✓ |  |  |  |  |  |  |  |  |  |
| Record a goods receipt (GRN) | ✓ |  | ✓ | ✓ |  | ✓ | ✓ | ✓ | ✓ |  | ✓ | ✓ |  |
| Move stock | ✓ |  |  |  | ✓ | ✓ |  |  |  |  | ✓ |  |  |
| Edit assets | ✓ |  |  |  | ✓ |  |  |  |  |  | ✓ |  |  |
| Verify an invoice | ✓ |  |  |  |  |  |  |  |  | ✓ |  |  |  |
| Release a payment |  |  |  |  |  |  |  |  |  | ✓ |  |  |  |
| Create a service order | ✓ |  | ✓ | ✓ | ✓ |  |  |  |  |  |  |  |  |
| Approve a service order | ✓ |  |  |  | ✓ |  | ✓ |  |  |  |  |  |  |
| Certify service work | ✓ |  | ✓ |  | ✓ | ✓ | ✓ |  |  |  |  |  |  |
| Create a bulk order | ✓ |  | ✓ |  |  |  |  |  |  |  |  |  |  |
| Allocate a bulk order | ✓ |  | ✓ | ✓ |  |  |  |  |  |  |  |  |  |
| Release a call-off | ✓ |  | ✓ | ✓ | ✓ | ✓ | ✓ |  | ✓ |  |  |  |  |
| Send notifications | ✓ |  | ✓ | ✓ | ✓ |  |  |  |  | ✓ |  |  |  |
| Edit Material / Service Masters | ✓ |  |  |  |  |  |  |  |  |  |  |  |  |
| Set up projects | ✓ |  |  |  |  |  |  |  |  |  |  |  |  |
| Edit departments | ✓ |  |  |  |  |  |  |  |  |  |  |  |  |
| Change company settings | ✓ |  |  |  |  |  |  |  |  |  |  |  |  |
| Import past data | ✓ |  |  |  |  |  |  |  |  |  |  |  |  |

Roles: SA = Super Admin (`super_admin`), CEO = CEO (`ceo`), PM = Procurement Manager (`procurement_manager`), PO = Procurement Officer (`procurement_officer`), PrM = Project Manager (`project_manager`), EIC = Engineer-in-charge (`engineer_in_charge`), EH = Engineering Head (`engineering_head`), EO = Engineering Officer (`engineering_officer`), DH = Department Head (`department_head`), AF = Accounts / Finance (`accounts_finance`), SM = Store Manager (`store_manager`), SI = Store In-charge (`store_in_charge`), V = Vendor (`vendor`)

The Project Manager starting an RFQ, and the two rows after "Release an RFQ", follow the approved
design v2.5 (`acc_0029`, 2 Jan 2027). A company can change them on the Access screen.

## Questions for the client (current default in brackets)
1. Confirm the screen table and the action table above.
2. Confirm who sees every project, and who only their own (table above).
3. Releasing payments: the prototype says only the accountant; the founder said the Super
   Admin holds every right. Can the Super Admin / CEO release payments? (Super Admin can.)
4. Vendor Management: Procurement Manager and Officer can see it. Who may add and invite
   vendors and edit vendor codes? (Super Admin only.)
5. Vendor approval step 1 (checking documents and bank details): which role? (Super Admin.)
6. Accounts / Finance does not see Vendor Management but sees approved vendors' bank
   details for payment. Is that right? (Yes.)
7. The CEO sees the CEO Summary but not the Dashboard. Intended? (As in the prototype.)
8. Store Manager and Store In-charge: only their own store? (Yes.)
