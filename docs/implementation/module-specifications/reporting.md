# Module specification — `reporting` (optional): Past Data & Forecast

Owner: **Aarya** · Kind: optional (`reporting.insights`) · Depends on: nothing (platform only) ·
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
| Live purchases | `reporting.public.register_purchase_source(module, fn)`: a module that records purchases (purchase orders) offers its lines; the analysis and forecast count them with the imported ones. This module never reads another module's tables. |
| Rights (acc_0012) | `reporting.view`: CEO, Procurement Manager, Procurement Officer, Accounts / Finance (role-screen-access.md). `reporting.import`: Super Admin only ("Import past data"). |

Money is in paise; dates are the Indian day.

## Tables (`rep_0001`, all append-only, forced RLS on `org_id`)
`reporting_import_batches` (file, sha256 unique per company, lines, skipped rows),
`reporting_import_removals` (one per removed batch, reason), `reporting_purchase_history`
(one row per imported line).

## Waiting
| Part | Waits for |
|---|---|
| Live purchase orders in the figures | `purchase_orders` (Ayush) calling `register_purchase_source` |
| "Live-project BOQ balance" column of the forecast | approved minus ordered quantity on live projects: purchase orders (always `null` until then) |
| AI assistant questions on the screen | `ai_gateway` / AI Procurement Assistant |
| Analytics & Reports screen | built last, in this module |
