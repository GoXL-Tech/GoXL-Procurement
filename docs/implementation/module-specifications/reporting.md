# Module specification — `reporting` (optional): Past Data & Forecast

Owner: **Aarya** · Kind: optional (`reporting.insights`) · Depends on: purchase_orders, vendors ·
Source: prototype screen "history" (tabs Analysis, AI forecast, Import data; `Hist.*`),
role-screen-access.md rows "Past Data & Forecast" and "Import past data", ownership register
("reporting — Analytics & Reports, Past Data & Forecast").

## Built (5 Dec 2026)

| Area | What it does |
|---|---|
| Import (Super Admin only) | `POST /reporting/history/import`: an Excel / CSV file (columns Date, Description, Category optional, Qty, UoM, Rate, Amount optional, Vendor, Project — the prototype's) or pasted rows "date, description, uom, qty, rate, vendor, project". `confirm=false` is a preview that saves nothing; `confirm=true` imports the readable lines. Unreadable rows (no date, a future date, zero or unreadable numbers) are listed with their line number and left out, as the prototype does. The same file or text twice: **409**. The file is kept in file storage (purpose `purchase_history`, 5 MB). |
| Category guess | No category: guessed from the description with the **prototype's keyword list, in its order** (cement, TMT/rebar, steel, cable…, fallback "Tools & Consumables") and marked `category_guessed`. |
| Wrong import | `POST /reporting/history/imports/{id}/remove` with a reason: the import leaves every figure; its lines stay on record (append-only tables, history log entry). Twice: 409. |
| Lists | `GET /reporting/history/imports` (with removed / reason), `GET /reporting/history/lines` (latest imported lines), `GET /reporting/history/template` (CSV template). |
| Analysis | `GET /reporting/history/analysis?year&category&project`: total value, lines, and — only for one category, since bags and tonnes cannot be added — quantity, weighted average / min / max rate; value and average price vs the previous year; monthly value by year (the prototype's three years plus any older imported year); spend by category, or one category's monthly average price; the category table with share, value YoY, average-price YoY and top vendor. |
| AI forecast | `GET /reporting/forecast?category`: the prototype's `Hist.forecast` — last 24 complete months, seasonal index per month (min 0.4), straight-line trend on the de-seasonalised quantity, straight-line price trend on the last 18 monthly prices held between 0.85× and 1.2× of the latest price; the next 12 months. Per category: forecast quantity, average price, amount, vs last 12 months. "All categories" adds the categories' values (no quantity). Checked against the prototype's JavaScript on the same data: same totals. |
| Purchase orders made in the suite (8 Dec 2026) | On `purchase_orders.po_issued` this module keeps its own copy of each order line (order date, description, unit, quantity, basic rate and value, vendor name, project code; category guessed from the description like an import) read through `purchase_orders.public.po_lines`. On `purchase_orders.po_cancelled` the order leaves every figure; its lines stay on record. One copy per order line, so a repeated delivery changes nothing. The copy is taken even while the screen is switched off, so switching it on later shows the orders already made. The analysis says where its lines come from (`lines_by_source`: `imported`, `purchase_orders`). |
| Other live purchases | `reporting.public.register_purchase_source(module, fn)`: any other module that records purchases (e.g. service orders) can offer its lines; they are counted the same way. |
| Rights (acc_0012) | `reporting.view`: CEO, Procurement Manager, Procurement Officer, Accounts / Finance (role-screen-access.md). `reporting.import`: Super Admin only ("Import past data"). |

Money is in paise; dates are the Indian day.

## Tables (`rep_0001`, all append-only, forced RLS on `org_id`)
`reporting_import_batches` (file, sha256 unique per company, lines, skipped rows),
`reporting_import_removals` (one per removed batch, reason), `reporting_purchase_history`
(one row per imported line). `rep_0002`: `reporting_live_purchases` (one row per purchase
order line, unique per order and line), `reporting_live_cancellations` (one per cancelled
order, with the reason).

## Live-project BOQ balance (built 10 Dec 2026)
The forecast's **Live-project BOQ balance** and **Plan check** columns (prototype
`Hist` forecast table). Balance = approved quantity minus quantity on purchase orders that
are not cancelled, over the Material Master lines of the **active** projects the person may
see, per category. The category is guessed from the material's description with the same
keyword list as imports and purchase orders, and only lines in the forecast's own unit are
added (bags and tonnes cannot be added). Plan check, as the prototype: no balance - "No live
BOQ - rely on forecast"; balance under half the forecast quantity - "Expect additional
demand from new projects"; else "BOQ balance covers most of the forecast". Without Material
Master both columns are `null` ("not available"), never 0.

## Analytics & Reports (built 10 Dec 2026)

Prototype screen "reports": three tabs. **Audit log** is the history log (`/history/*`,
platform `history`, Super Admin by default). The other two are here, read only, nothing
stored: every figure is read when asked for, from the module that owns it.

| Endpoint | What it gives |
|---|---|
| `GET /reporting/analytics[?project_id]` | **Management analytics**: total procurement value (live orders ex-GST + imported past purchases), savings vs tender (live orders with a tender rate), average requisition-to-PO days, the requisition funnel (submitted, RFQ issued, quotes received, negotiation, pending approval, PO issued, delivered; "negotiation" is counted from Negotiation & Auction through the `in_negotiation` reader, 25 Dec 2026), committed value by category (top 8), and savings by project. |
| `GET /reporting/analytics/more[?project_id]` | This system's own charts, shown below those of the final design: price distribution, cycle time per stage, top vendors, purchases by year (`reporting.view`) and by category. |
| `GET /reporting/reports` | The **eleven** report cards of the prototype, each marked available or not, with the reason. |
| `GET /reporting/reports/{id}[?project_id]` | One report: `columns` (key, label, kind: text / int / qty / paise / bp / date) and `rows`. |
| `GET /reporting/reports/{id}/export.csv` | The same as a spreadsheet file (money in rupees, percentages as %, formula-looking text made safe). Every export is recorded in the history log (`reporting.report_exported`). |

| Report | Reads |
|---|---|
| Project-wise procurement | projects, requisitions, RFQs, purchase orders, imported past purchases ("legacy"), tender rates |
| Vendor comparison, L1 / L2 / L3 | each RFQ's comparative statement (`quotations.public.comparison`) |
| Purchase order register | purchase orders and their lines |
| Material consumption | Material Master project lines (approved), order lines (ordered), Receive Material (received) |
| Budget variance | CAPEX plans (tender estimate, approved CAPEX) and committed value (live orders and released service orders ex-GST, plus imported) |
| Savings | tender rate x quantity minus the landed (ex-GST) value of each order line; freight is spread over the lines by basic value |
| Pending procurement | requisitions not yet ordered (not rejected or withdrawn) |
| Delivery delay | open orders past their due date, with the quantity still to arrive |
| Vendor performance | the vendor score (founder decision VP-1, below), one row per vendor with a live order: POs, score, price, on-time %, quality %, terms |
| Bulk order utilisation | Bulk Orders' sites: released vs balance and savings |

**Not shown, with the reason served to the screen:** the AI score and "AI recommended"
column (no AI provider, D24), the cycle-time **target** (the prototype's 15.5 days is a
number in its code, not this company's service level), savings on imported purchases (no
tender rate), and the Negotiation stage of the funnel for a company without Negotiation & Auction. Without a Receive
Material licence, on-time % and quality % are left out and say why.

## Vendor score (founder decision VP-1, 10 Dec 2026) — built

The rule is in `vendors/score.py` (published as `vendors.public.score_card`), so the
reports and the Vendor Portal score the same way. Each part is a percentage:

| Part | Weight | How it is measured |
|---|---|---|
| Price | 30 | For every ranked quote the vendor placed: L1 rate ÷ its rate. 100 = always L1. |
| Delivery | 25 | Orders fully received by their due date ÷ orders that count. An order counts once everything has arrived, or once its due date has passed (still short = late). Cancelled orders never count. |
| Quality | 30 | Accepted ÷ received at goods receipt. |
| Terms | 15 | The prototype rule on each order: 6 − advance % ÷ 12.5 + credit days ÷ 15, kept within 0–10. 60 days' credit and no advance = full marks. |

A part with nothing to measure yet is left out and the other weights scale up, so a new
vendor is not given a zero. The Management analytics tab shows on-time % over every order
that counts and the "Vendor score distribution" chart in the prototype's bands
(< 70, 70-79, 80-89, 90+). Receipt dates come from Receive Material through a new reader,
`deliveries` (`receiving.public.deliveries_by_order`).

**Where the figures come from.** `depends_on` now names the whole buying chain
(`purchase_orders, quotations, rfq, requisitions, vendors`); purchase orders already needed
all of them, so nothing new has to be licensed. CAPEX, Material Master and Receive Material
are bought separately, so they are not dependencies: `app.main.wire_reports` registers
their public functions (`readers.py`), each answering None for a company without that
licence, and the report that needs it says "not available" rather than showing a zero.

**As in the final design (2 Jan 2027).** Three tabs: Management analytics, Reports, Audit log
(see history.md). Total value and the category chart are orders of this system plus what each
project had bought before it: its opening figures (capex) when entered, split by category with
the opening quantities (`material_openings`, materials.md), else the imported past purchases. Savings add
the opening savings. On-time delivery is the average record of vendors with more than 10
orders. Service orders have a column of their own. AI score and "AI recommended" wait for the
AI Quotation Comparison; the cycle time target is shown only in the demonstration.

**Who sees it** (`acc_0019`, role-screen-access.md row "Analytics & Reports"):
`reporting.reports.view` - CEO, Procurement Manager, Accounts / Finance (and the Super
Admin). Everything is limited to the projects the person may see.

## Waiting
| Part | Waits for |
|---|---|
| "Ask the AI assistant" button | it opens the **AI Procurement Assistant** screen (`procurement_assistant`, later pool); the Past Data screen itself has no question box in the prototype |
