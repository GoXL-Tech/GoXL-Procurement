# Permission-gap register

Status: open. Created for Phase 1 PR 5 (founder direction 22 Nov 2026: option 2, deny by
default). **Every item below is denied until the founder confirms a default.** Nothing in
this register is implemented as a grant.

Columns: **Missing** — what the sources do not give; **Designation** — who it affects;
**Screen / action** — where it bites; **Recommended default** — what we propose (always
"deny" until confirmed, sometimes with a proposed future grant); **Founder** — whether
confirmation is required.

## 1. What *is* implemented (documented sources only)

| Role | Permission | Source |
|---|---|---|
| Platform Administrator | `organisations.manage` (activate / suspend / reinstate) | Founder review 22 Nov |
| Platform Administrator | `entitlements.manage` (module licensing, packages) | Founder review 22 Nov |
| Platform Administrator | `access.assign_initial_admin` (initial Super Admin at activation) | Founder review 22 Nov |
| Super Admin | `organisations.configure` (company configuration) | Founder review 22 Nov |
| Super Admin | `access.manage` (manages access) | JM p.5; founder review 22 Nov |
| Super Admin | scope: whole organisation | JM p.5 role table |
| Super Admin | `vendors.relationship.approve` (buyer-specific vendor approval) | Founder review 22 Nov — added with the vendors module (PR 7), migration `acc_0003` |
| Super Admin | `vendors.view`, `vendors.manage` (see / invite vendors) | JM p.5: "verifies vendors"; held so the Super Admin can delegate them |
| Super Admin | **every company-level permission** of the installed modules, incl. `vendors.relationship.check` (step 1) | Founder 25 Nov 2026 (ADR-0016) |
| Vendor | `vendors.profile.manage` (own vendor profile, bank accounts, answer buyer invitations) | JM p.5: "Vendor Portal only" |
| Vendor Admin | `vendors.team.manage` (add, disable, re-enable colleagues) — the vendor's registrant or claimant | Aarya 25 Nov 2026 — migration `acc_0006` |
| Accounts / Finance | `vendors.bank.view` (verified bank details of approved vendors; full views audited) | ADR-0004: "only to finance permission holders" — migration `acc_0004` |
| Super Admin | `projects.view_all`, `projects.manage`, `projects.team.manage` — by the every-permission rule above, not by a seeded row (migration `prj_0001` adds the permissions; none is seeded as a designation default) |

## 2. Designation defaults (13 designations)

The reference has a "Designation defaults" tab (screen 5) whose contents are not shown.

| # | Missing | Designation | Screen / action | Recommended default | Founder |
|---|---|---|---|---|---|
| D-01 | Default modules and rights | Project Manager | Approve requisitions (simple flow); project spend oversight | Deny; approval comes from the workflow (PR 6), not a permission | Yes |
| D-02 | Default modules and rights | Engineering Head | Technical clearance; negotiation shortlist approval; GRN/QC (17a) | Deny | Yes |
| D-03 | Default modules and rights | Engineering Officer | Raise requisitions | Deny | Yes |
| D-04 | Default modules and rights | Engineer-in-charge | Raise requisitions; confirm site receipts; technical clearance for own project (17a) | Deny | Yes |
| D-05 | Default modules and rights | Department Head | Raise requisitions; large-company sign-off | Deny | Yes |
| D-06 | Default modules and rights | Procurement Manager | Release RFQs; approve requisitions and orders; run negotiation (17a) | Deny | Yes |
| D-07 | Default modules and rights | Procurement Officer | Create RFQs; run negotiation; issue orders | Deny | Yes |
| D-08 | Default modules and rights | Accounts / Finance | Verify invoices (3-way match); release payment (17a) | Deny | Yes |
| D-09 | Default modules and rights | CEO | Read-only company summary; approvals above band | Deny | Yes |
| D-10 | Default modules and rights | Store Manager | Raise stock requisitions; manage inventory | Deny | Yes |
| D-11 | Default modules and rights | Store In-charge | Receive material; challan and GRN | Deny | Yes |
| D-12 | Default modules and rights | Vendor | Vendor Portal only | PR 7 grants only `vendors.profile.manage`; further portal rights (quotes, POs, invoices) arrive with those modules | Yes |
| D-15 | Who in procurement sees / invites vendors by default (Procurement Manager / Officer) | Procurement roles | Screen 06 "Procurement browses" | Deny; the Super Admin delegates `vendors.view` / `vendors.manage` per person | Yes |
| D-13 | Super Admin defaults beyond configuration, access and vendor approval | Super Admin | 17a: "all modules" | **Resolved 25 Nov 2026 (founder, ADR-0016): Super Admin holds every company permission** | Done |
| D-14 | Default scope per designation (e.g. Project Manager → own projects, department user → own department) | all except Super Admin | Every scoped screen | Deny; scopes assigned per person | Yes |
| D-16 | Which designations may see projects at all, and which see **every** project rather than their own (`projects.view` / `projects.view_all`) | all except Super Admin | Department Views (9), Projects & Budget (7), Project & CAPEX Setup (7), Project Teams (8) | **Answered in part 11 Dec 2026 (founder): whoever can raise a request can follow its progress.** That settles the raiser's own view; which designations see **every** project is still open (see `founder-requirements/founder-answers-11dec2026.md`). Until then: deny; today only the Super Admin can open them. The prototype's `PERM` gives everyone but the vendor the Departments page and gives Budget to Procurement Manager, Project Manager, Engineering Head, Engineer-in-charge, Accounts and CEO — proposed as the matrix once the founder confirms. The founder's own words settle only CEO (company-wide, read-only) and Project Manager (own projects). | Yes |

## 3. The 26 modules a person can see (screen 5)

Only the entries visible in screenshot `05-access-control.jpg` are known. They were observed
for **one user (Procurement Manager "Meera Iyer")** and may include per-person overrides,
so they are **not** adopted as designation defaults. Entries marked "extra" in the
screenshot appear to be outside that designation's default.

| # | Module (as shown) | Observed for that user | Recommended default | Founder |
|---|---|---|---|---|
| M-01 | Receive Material (Challan & GRN) | ticked | Deny until confirmed | Yes |
| M-02 | Service Orders | ticked | Deny until confirmed | Yes |
| M-03 | Party Ledger & Payments | ticked | Deny until confirmed | Yes |
| M-04 | Inventory & Assets | ticked | Deny until confirmed | Yes |
| M-05 | GST Verification | ticked | Deny until confirmed | Yes |
| M-06 | Dashboard | ticked | Deny until confirmed | Yes |
| M-07 | CEO Summary | not ticked, marked "extra" | Deny | Yes |
| M-08 | Bulk Orders & Call-offs | ticked | Deny until confirmed | Yes |
| M-09…M-26 | **18 modules not visible** (list cut off) | unknown | Deny | Yes — supply list |

Implementation note: "modules this person can see" maps to *capabilities* (licensing ∩
configuration) plus per-module view permissions, declared by each module when it is
built. No module-view permissions exist yet because those modules do not exist yet.

## 4. The 16 rights / actions (screen 5)

| # | Right (as shown) | Observed for that user | Owning module (future) | Recommended default | Founder |
|---|---|---|---|---|---|
| R-01 | Create & release service / work orders | ticked | service_orders | Deny | Yes |
| R-02 | Certify contractor RA bills | ticked | service_orders | Deny | Yes |
| R-03 | **"undefined"** (label missing — prototype defect) | not ticked, "extra" | unknown | Deny; founder to name it | Yes |
| R-04 | Issue / transfer / adjust stock | not ticked, "extra" | inventory | Deny | Yes |
| R-05 | Add, transfer & dispose assets | not ticked, "extra" | assets | Deny | Yes |
| R-06 | Place bulk orders (rate contracts) | ticked | bulk_orders | Deny | Yes |
| R-07 | Assign bulk quantities to sites | ticked | bulk_orders | Deny | Yes |
| R-08 | Call off site quantities from bulk orders | ticked | bulk_orders | Deny | Yes |
| R-09…R-16 | **8 rights not visible** (list cut off) | unknown | unknown | Deny | Yes — supply list |

## 5. Approval authorities (not permissions)

Screenshot 17a lists approval authority per role (e.g. Engineering Head "technical
clearance – all tiers", Accounts/Finance "budget & payment check – tier 2/3", Super Admin
"final authority – tier 3"). These are **approval-workflow targets** (ADR-0012, PR 6), not
permissions, and are seeded there from the founder's approval matrix. Listed here so they
are not mistaken for gaps.

| # | Missing | Designation | Screen / action | Recommended default | Founder |
|---|---|---|---|---|---|
| A-01 | Whether holding an approval step also implies a view permission on the item being approved | all approvers | Approval Workflow inbox | Approvers can see the items routed to them (scoped to the request) — proposal for PR 6 | Yes |

## 6. Administration and recovery

| # | Missing | Designation | Screen / action | Recommended default | Founder |
|---|---|---|---|---|---|
| G-01 | Recovery when an organisation loses access to all Super Admin accounts | Super Admin, Platform Administrator | Recovery cases | **Implemented and confirmed 22 Nov (ADR-0014):** explicit recovery authority; verification by Passport, Driving Licence, Voter ID or masked Aadhaar plus organisational-authority evidence where applicable, recording method, document type, reference, verifier and timestamp, no document copies retained; four eyes; 24 h cancellation window with Super Admin warning; 8-digit code requested by the nominee after the window, valid 30 min, single use, 3 requests/hour, 5 wrong entries, HMAC-stored; full audit | No — confirmed |
| G-02 | Who may create further Platform Administrators, and who holds recovery authority | Platform Administrator | — | Operational CLI only (`create-platform-admin`, `grant-recovery-authority`), never the API; both audited | Yes |
| G-03 | Limit on the number of Super Admins | Super Admin | Access Control | **Policy confirmed 22 Nov:** existing Super Admins appoint further Super Admins (only Super Admins, not other managers). No maximum implemented; propose optional maximum | Yes (maximum only) |
| G-04 | Separation of duties between administering access and approving money | Super Admin | Approval chains | Not enforced; flagged for founder decision with D18 | Yes |
| G-05 | Password minimum (reference: 6 characters) | all | Access Control "create user" | 12 characters implemented (security baseline); confirm | Yes |
