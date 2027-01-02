# Module specification — `bulk_orders` (optional): Bulk Orders & Site Call-offs

Owner: **Aarya** · Kind: optional (`bulk_orders.core`) · Depends on: `vendors`, `materials`
(sites are read from Inventory through a reader, purchase orders through events) ·
Source: prototype screen "Bulk Orders & Site Call-offs" (`p-bulk`, `Calc.bulkStats`,
`Calc.release`), role-screen-access.md row "Bulk Orders & Call-offs", business rules
BR-007 and BR-407, traceability R-216 (`/api/v1/bulk-orders`), ownership register
("bulk_orders (call-offs) — Aarya").

A bulk order buys **one material from one vendor** in a large quantity at a volume rate (a
multi-site rate contract), valid till a date. Procurement assigns its quantity to sites; the
site teams **call off** what they need, when they need it, and each call-off becomes a
purchase order at the bulk rate. The vendor bills only what was called off.

## Built (10 Dec 2026): part 1

| Area | What it does |
|---|---|
| Tables | `bulk_orders` (number `BPO-YYYY-NNNN`, material copied from Material Master, vendor, quantity, bulk rate, CAPEX reference rate, GST, freight per unit, advance %, credit days, valid till, call-off notice days, minimum call-off, terms, status, closed balance), `bulk_allocations` (project, site or store, the project's Material Master line, quantity), `bulk_call_offs` (number `CO-YYYY-NNNN`, site, quantity, need-by, department, remarks, value ex-GST with freight, GST, the PO once issued). Row-level security on all three. |
| Place a bulk order | `POST /bulk-orders` ("Direct bulk order (known vendor)", Procurement Manager): the vendor must be **approved** by the company (409 otherwise); the material must be active in Material Master; quantity and rate above zero; valid-till in the future; each allocated project must have a line for this material; one row per site; the allocations never above the total. The CAPEX rate of the reference project gives "−x % vs CAPEX" and the volume-discount saving. |
| Approval | Above the company's **bulk approval limit** the order waits on the company's `order` ladder (`pending_approval`) and no call-off is possible; at or below it the order is active at once (prototype "auto (below approval limit)"). The limit is `workflow.bulk_limit`: the ceiling of the order rule's second band when it has three or more bands, else of its first (Simple rule: **₹25 lakh**, the prototype's `DB.bulkLimit()`). The value weighed is quantity × (rate + freight), ex-GST. Approved → active; rejected or withdrawn → rejected. |
| Allocate | `PUT /bulk-orders/{id}/allocations` ("Assign / change site quantities", Procurement Manager and Officer): the whole allocation at once. A site never goes below what it has called off; a site with call-offs cannot be removed (**BR-007**); the total never above the order less the closed balance (**BR-407**). `GET /bulk-orders/sites/{project_id}` lists where a project can take an allocation: its active sites and stores from Inventory & Assets, or the project itself when it has none listed or the company does not run Inventory (prototype `p.sites \|\| [p.location]`). A project's sites are never given more than is still free of its **approved quantity** in Material Master. |
| Call off | `POST /bulk-orders/{id}/call-offs` ("Send call-off to vendor"): only on an **active** order (approved, not expired, not closed, balance left); quantity within the site's balance (**BR-407**); at least the minimum call-off, or the site's whole balance when that is smaller; need-by no sooner than today + the call-off notice days; department, if given, of the site's project; only by someone who can see that project. The call-off is priced at the bulk rate with freight and the bulk GST. Refused when the vendor is no longer approved (founder, PO-3) or the project's approved quantity is used up. |
| Purchase order | Each call-off publishes **`bulk_orders.call_off_released` v1** with everything Purchase Orders needs to issue the order at the bulk rate (vendor, project, project line, department, material, quantity, rate, freight, GST, advance, credit days, need-by, delivery site, and the terms "CALL-OFF against bulk order … — deliver to site: …"). When `purchase_orders.po_issued` carries `call_off_id`, the call-off shows the PO id and number; until then `po_number` is `null` ("PO not issued yet"), never made up. If that order is cancelled, or cannot be issued, the call-off is shown as `cancelled` and its quantity goes back to the site. |
| Close balance | `POST /bulk-orders/{id}/close` (Procurement Manager, with a reason): the unreleased quantity is cancelled and the order is closed; call-offs already made are not touched. |
| Screen | `GET /bulk-orders/summary`: active (with how many await approval), **bulk commitment** (Σ quantity × rate, ex-GST), **called off by sites** (Σ call-off value and % of commitment), **volume-discount saving** vs CAPEX (`null` when no order has a reference rate). `GET /bulk-orders?tab=active\|all`: each order with vendor, rate, discount, valid till, status (closed, pending approval, rejected, fully released, expired, active), called off, balance, % released, assigned, unassigned pool, payment terms, its sites (allocated / called off / balance) and call-offs. `GET /bulk-orders/call-offs`: the "Call-off POs" tab. `GET /bulk-orders/{id}`: one order. |
| Who sees what | Everyone sees the orders that have an allocation on a project they can see, and only those sites and call-offs. Someone who sees every project (`projects.view_all`, Super Admin) sees every order. The same project rule as the rest of the system. |
| Rights | `bulk_orders.view`: CEO, Procurement Manager and Officer, Project Manager, Engineer-in-Charge, Engineering Head, Engineering Officer, Department Head. `bulk_orders.create` (place, close balance): Procurement Manager. `bulk_orders.allocate`: Procurement Manager and Officer. `bulk_orders.release` (call off): Procurement Manager and Officer, Project Manager, Engineer-in-Charge, Engineering Head, Department Head (`acc_0020`). |
| History | Each step is written to the audit log: order placed, allocation changed, call-off released, balance closed. |

## Built (10 Dec 2026): part 2

| Area | What it does |
|---|---|
| Billing by site | `GET /bulk-orders/billing` (the "Billing by site" tab) and `GET /bulk-orders/{id}/billing` (an order's billing panel), prototype `Calc.bulkBilling`: per site, the quantity **taken** (of the allocated), **billable** (the call-offs' value with freight and GST), **invoiced** and **paid** (purchase invoices on the call-off POs, any invoice not returned / paid ones), **not yet invoiced** (billable − invoiced), and the **unbilled balance** (what the site has not taken, at the bulk rate with freight and GST — never payable). A company without purchase invoices gets `null` for invoiced, paid and not yet invoiced, named in `not_available`, never 0. Read through `invoices.public.billed_by_order`, registered by `app.main.wire_bulk_orders` with the licence check. A site team sees only its own sites. |
| Bulk order utilisation report | In Analytics & Reports (`/reporting/reports/bulk_utilisation`, preview and CSV), the prototype's columns: bulk order, item, vendor, site, allocated, called off, site balance, bulk rate, discount %, status, plus an "(unassigned pool)" row for someone who sees every project. One project chosen: only its sites. Without the Bulk Orders licence the report says so. |
| BR-007 in Inventory | Switching off a site or store (`PATCH /inventory/stores/{id}` with `active: false`) is refused (409) while it holds quantity not yet called off on a bulk order that is still open; the message names the order and asks to move the quantity or close the balance. Inventory asks through `register_site_guard`, wired in `app.main`. Stores are never deleted, so their call-off history stays. |

## Waiting

| Part | Waits for |
|---|---|
| ~~The call-off PO itself~~ | **Built 26 Dec 2026** (Ayush, `purchase_orders`): the call-off order is raised from `bulk_orders.call_off_released` at the bulk rate, with no second approval (the bulk order carried it), one order per call-off, and `call_off_id` in `purchase_orders.po_issued` — which is what this module's own handler was already waiting for. |
| ~~"Bulk RFQ (compare vendors)"~~ | **Built 30 Dec 2026** (`awards.py`; rfq.md "Bulk RFQ"). The approved award makes the bulk order **active at once**: the whole value was just approved. Freight and other charges are shared per unit. A site whose project no longer has the approved quantity free is left unassigned and the buyer is told; a contract whose valid-till has passed is not made, the award is withdrawn and the buyer is told. `rfq_id` and `rfq_number` show where it came from. |
| The automatic requisition per call-off | The prototype raises an already-approved requisition for each call-off. Needs Ayush's `requisitions` to accept one from the call-off event; whether it is wanted at all is a question (a call-off is already approved by the bulk order). |
| Real invoiced / paid figures | Unblocked 26 Dec: call-off POs now exist, so an invoice has something to be against. |
| ~~Expiry notice~~ | **Built 30 Dec 2026** (`reminders.py`): within 30 days of valid-till with quantity left, to the Procurement Managers and Engineers-in-charge; urgent in the last 7 days. |

## Added for the approved design v2.5 (2 Jan 2027)

- **Rates from several vendors** are written down before the order is placed, so that the choice
  can be explained later.
- **Before ordering** (`GET /before-ordering`): the value above which the order needs an
  approval, and the project's own rate, which the saving is measured against.
