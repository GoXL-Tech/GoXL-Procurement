# Roles and permission boundaries

## 1. The 13 reference designations (JM p.5)

| # | Designation | Part in the journey (JM) | Approval authority (17a, where shown) | Other rights (17a) | Default home (screen 1) | Scope |
|---|---|---|---|---|---|---|
| 1 | Super Admin | Registers companies, verifies vendors, manages access, top-level approver | Final authority — Tier 3 | All modules | Dashboard | Whole organisation |
| 2 | Project Manager | Approves requisitions in the simple flow, oversees project spend | Project cost owner — Tier 2/3 | Read access to full procurement trail | Dashboard | Own projects |
| 3 | Engineering Head | Technical approval; replaces Project Manager in a manufacturer | Technical clearance — all tiers | Approves negotiation shortlist, GRN/QC | Dashboard | All projects (demo) |
| 4 | Engineering Officer | Raises requisitions | — | — | Dashboard | Department/project |
| 5 | Engineer-in-charge | Raises requisitions, confirms receipts on site | Technical clearance for own project | (shown "undefined" — defect) | Dashboard | Own project |
| 6 | Department Head | Raises requisitions, signs off in large companies | — | — | Dashboard | Own department |
| 7 | Procurement Manager | Releases RFQs, approves requisitions and orders | Commercial clearance — all tiers | Releases RFQs, runs negotiation, submits for approval | Dashboard | All projects (demo) |
| 8 | Procurement Officer | Creates RFQs, runs negotiation, issues orders | — (RFQ needs Manager release) | — | Dashboard | All projects (demo) |
| 9 | Accounts / Finance | Approves, verifies invoices, releases payment | Budget and payment check — Tier 2/3 | Verifies invoices (3-way match), releases payment | Dashboard | All projects (demo) |
| 10 | CEO | Approves above the value band | — | Read-only company summary | CEO Summary | Whole organisation, read-only except approvals |
| 11 | Store Manager | Raises requisitions for stock, manages inventory | — | — | Inventory | Own stores |
| 12 | Store In-charge | Receives material, records challan and GRN | — | — | Inventory | Own store |
| 13 | Vendor | Quotes, acknowledges POs, invoices, tracks payment | — | Vendor Portal only | Vendor Portal | Own vendor organisation, per buyer relationship |

Designation names are renameable per organisation (screen 3). Permissions attach to the
underlying system role, not the display name.

Each person's access = designation default ± per-person overrides (screen 5), across four
dimensions: **project access**, **department scope**, **site scope** (sites they may call
off for), **visible modules** (26 in the reference) and **rights/actions** (16 in the
reference). Rights visible in screenshot 05 include: create and release service/work
orders; certify contractor RA bills; issue/transfer/adjust stock; add, transfer and dispose
assets; place bulk orders (rate contracts); assign bulk quantities to sites; call off site
quantities from bulk orders. **Gap:** the complete lists and designation defaults (M8).

## 1a. Designation, system role and approval authority are three concepts

The reference already separates them: screenshot 02c shows a person whose **designation**
is "Director – Projects" and whose **system role** is "Super Admin"; designation names are
renameable (screen 3).

| Concept | What it is | Examples | Owned by |
|---|---|---|---|
| Organisational designation | The person's title in the org chart; free text per organisation | CMD, Director – Projects, Head – Engineering, Finance Officer | core.organisations (org chart) |
| System role | One of the 13 reference roles; carries default permissions | Super Admin, Accounts / Finance, CEO | core.access |
| Approval authority | What a workflow step targets | a system role; a project-assigned role ("of the project"); possibly a designation or a named person | core.workflow |

The approval engine supports step targets of type **system role**, **project-assigned
role**, **designation** and **named user**. Which types the founder wants enabled, and how
the wizard's "CMD" and "Finance Officer" steps resolve, is open decision **D32**. Proposed
for confirmation (not implemented as a fixed mapping):

| Name in 02a | Same position in JM | Proposal for confirmation |
|---|---|---|
| CMD | Super Admin | Step target = designation "CMD" if the organisation has one; otherwise founder to choose between system role Super Admin and CEO |
| Finance Officer | Finance | Step target = system role Accounts / Finance |

## 2. Provider-level role (not a reference designation)

| Role | Belongs to | May | May not |
|---|---|---|---|
| Platform Administrator | GoXL (the provider) | Activate buyer workspaces, assign packages and entitlements, perform **global vendor verification** (Layer A, ADR-0004), platform operations | Read a buyer's procurement data by default; appear in any buyer approval chain; act as a buyer's Super Admin |

On a customer-hosted or managed installation (one buyer) the platform functions are held
by a nominated user of that customer, normally its Super Admin (ADR-0003).

## 3. Boundaries that must hold

1. A buyer's Super Admin administers **only its own organisation**.
2. Vendors reach only the Vendor Portal; buyer routes reject vendor sessions.
3. CEO is read-only except for approval actions.
4. Store roles act only for their assigned stores; project roles only for assigned projects.
5. "Of the project" approval steps only by the assigned person (approval-matrix §6.6).
6. No one acts "on behalf of" another approver (removes the reference's demo feature).
7. AI holds no approval, award, release or payment permission.
8. Permission checks are server-side; the frontend only hides what the server already
   denies.
