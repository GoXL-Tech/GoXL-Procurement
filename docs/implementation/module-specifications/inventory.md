# Module specification — `inventory` (Inventory & Assets, part 1)

Owner: Aarya · Sources: prototype "Inventory & Assets" and "Department Views - Stores"
(`Inv` object, `bulkInv`); role-screen-access.md (screen and action tables); business rules
BR-404 (store roles act only for their own store), BR-405 (stock is updated from a GRN
exactly once), BR-202 / BR-203 (requisition stock guard). Built 5 Dec 2026, migration
`inv_0001`; role defaults `acc_0013`.

Optional module, capability `inventory.core`, depends on `materials` (store items can be
picked from Material Master). It reads projects through `projects.public` only; project
ids are stored without a database link to the projects table (see "Migration note").

## Built

| Area | What it does |
|---|---|
| Stores and sites | `GET/POST /inventory/stores`, `GET/PATCH /inventory/stores/{id}`, `GET /inventory/store-kinds?project_id=`. A store belongs to one project; its kind is suggested by the project's business model (EPC: site store, yard / laydown, fabrication shop store, ...). One name per project. A Store Manager and a Store In-charge can be named; they must hold those roles, and naming them grants them the store scope (replacing one moves the scope). Closed projects take no new stores; a closed store takes no movements. Setting up stores is the Super Admin's (`inventory.stores.manage`). |
| Stock | `GET/POST /inventory/stock`, `GET /inventory/stock/{id}` (last 12 movements and spare stock of the same item in other projects' stores). Add an item from Material Master or as a new consumable (`CON-101`, ...), with opening stock. Status: out of stock, low (at or under minimum), excess (over 8 x minimum), ok. |
| Movements | `POST /inventory/stock/{id}/issue`, `/return`, `/transfer`, `/count`. Issue and return need a party (department / contractor). A transfer goes to another active store the person can see; the destination's rate is re-averaged (weighted average). A physical count needs a reason for any difference. Stock never goes below zero. Every movement is one line in an append-only ledger (`GET /inventory/stock-ledger`). |
| Receipts from other modules | `inventory.public.receive(...)`: Receive Material (GRN) and site purchases post stock through this door. Idempotent per source event (BR-405: counted once). |
| Fixed assets | `GET/POST /inventory/assets`, `GET /inventory/assets/{id}` (depreciation schedule and history), `POST .../status`, `/transfer`, `/dispose`. Asset number `AST-{PROJECT}-NN`; seven classes; serial number unique in the register; purchase date not in the future. Depreciation follows the project's policy (EPC and civil: straight line; manufacturing CAPEX: written-down value; other: general), 5 % residual, lives per class as in the prototype; an asset can override method and life. Disposal records the sale value and the profit or loss. `GET /inventory/asset-policies`. |
| Reusable material | `GET/POST /inventory/reusable`, `GET /inventory/reusable/{id}`, `POST .../cycle`, `/transfer`. Scaffolding, shuttering, props: cost spread over the planned reuse cycles (per cycle = unit cost x 95 % / cycles). A cycle can record damaged pieces, written off at their remaining value; a lot is fully amortised when all cycles are used. A transfer carries the cycles used and joins a matching lot at the destination. |
| Overview | `GET /inventory/overview?project_id=`: stock value, store lines, low / out of stock, assets gross / depreciation / book value, depreciation this financial year, reusable cost and book value, idle or under-repair assets, movements in the last 30 days, figures by project, depreciation outlook, items needing attention, the policies. |
| Reports | `GET /inventory/reports` and `/reports/{kind}`: stock (with days since last movement), low stock and re-order list (re-order up to twice the minimum), movement ledger, asset register, depreciation by year and project (last year to four years ahead), reusable register, and the **over-procurement check** (built 10 Dec, below). |
| Bulk upload | `POST /inventory/bulk/{stock,assets,reuse}` (CSV or Excel, 5 MB). First without `confirm` for the preview (rows read, valid, rejected with reason); with `confirm=true` the valid rows are imported and the rejected ones listed. Columns as in the prototype (Project, Store / Site, Item Code, Description, ...); rates in rupees. An existing store item has its rate and minimum updated and the uploaded quantity added. The file is kept (`documents`, purpose `inventory_upload`) and the upload recorded in the history log. `GET /inventory/bulk/{kind}/template`. |
| Low stock reminder (7 Dec) | A source for the Notification Center's **Low stock** (`low_stock`): every line in an active store that is out of stock (high) or under its minimum (medium) — "… at Main store (EPC-001): 40 Nos on hand vs minimum 100. Raise a requisition or transfer from another site." To that store's own Store Manager (BR-404; every Store Manager when none is named) and the Procurement Officers, in-app, as the prototype. Only for a company with Inventory. |
| Doors for others | `stores_of(project_id)` (Project Teams' pickers), `availability(item_code, project_id)` (the requisition stock guard: own stock, and spare stock above minimum elsewhere), `receive(...)`. |

## Who may do what (role-screen-access.md, `acc_0013`)

| Right | Roles |
|---|---|
| See the screen (`inventory.view`) | CEO, Procurement Manager, Procurement Officer, Project Manager, Engineer-in-charge, Engineering Head, Accounts / Finance, Store Manager, Store In-charge |
| Move stock, record reuse cycles and transfers, upload stock (`inventory.stock.move`) | Project Manager, Engineer-in-charge, Store Manager (and the Super Admin) |
| Edit assets, add reusable lots, upload assets and reusable lots (`inventory.assets.manage`) | Project Manager, Store Manager (and the Super Admin) |
| Set up stores (`inventory.stores.manage`) | Super Admin only |

Store Managers and Store In-charges see and act **only for their own stores** (BR-404); other
roles see the stores of the projects they may see.

## Tables
`inventory_stores`, `inventory_stock_items`, `inventory_reusable_lots`, `inventory_assets`
(change allowed); `inventory_stock_moves`, `inventory_asset_events`,
`inventory_reusable_events` (append only, changes refused by the database). All with forced
row-level security per company. Money in paise, quantities to three decimals.

## Migration note
`project_id` columns are plain ids, not database links to `projects`: depending on the
projects migration made the order of migrations unpredictable and broke the requisitions
migration in some runs. The module checks projects through `projects.public` instead.

## Over-procurement check (built 10 Dec 2026)
Prototype `Inv.overProc`: every **open** requisition whose item is already on hand at its
own project, or spare (above the minimum) at another project's active store.
`GET /inventory/reports/guard` lists them with the requisition number, item, required
quantity, stock at its own project, spare stock elsewhere by project, and the prototype's
assessment: *Stock covers the requirement - issue from store*, *Partly covered - reduce
quantity*, or *Transfer from other project*. The Overview's **Possible over-procurement**
box is their count.

*Open* follows the prototype: a material requisition (with a Material Master item) that is
not rejected, withdrawn or already ordered; it counts as ordered once a purchase order that
is not cancelled exists for its RFQ. Only the requisitions the person may see are listed.

Inventory does not depend on Material Requisitions, so it reads them through a registered
source (`inventory.public.register_demand_source`). Receive Material registers it
(`receiving/demand.py`), as it already depends on the buying chain; no code in
Requisitions, RFQ or Purchase Orders changed. With no source registered the check answers
"not available" (`rows: null`, the box `null`), never a false zero.

## Built since part 1
- **Receipts** from goods receipts and **site purchases** (up to Rs 50,000, BR-406) post
  stock through `receive(...)`: Receive Material, built 8-9 Dec.

## Not built yet
- The **requisition stock guard** on the Material Requisitions screen (BR-202 / BR-203)
  is Material Requisitions' side: the door `availability(item_code, project_id)` is ready.
