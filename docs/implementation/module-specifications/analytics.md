# Module specification — `analytics` (Dashboard, CEO Summary)

Owner: **Ayush** · Kind: optional (`analytics.dashboard`) · Depends on: **nothing** ·
Owns no tables · Source: prototype screens 2 and 3
(`frontend/prototype/meridian-procurement-suite.html`, the four dashboards of `viewOf` and
the CEO Summary), `role-screen-access.md` rows 2 and 3 · Built **9 Dec 2026** (Y12).

## What it is

Two read-only screens: the **Dashboard** a person lands on when they sign in, and the
**CEO Summary**, one page for the whole company. This module writes nothing, owns no
table and keeps no copy of anybody's numbers. Every figure is fetched, when the screen is
asked for, from the module that owns it, through that module's public interface.

Two things follow from that, and both are deliberate.

**A figure is either real or named as missing.** Where no module publishes a figure, or
nobody has built the thing that would produce it, the panel is left out and
`not_available` carries its id and the reason. Nothing is filled with a zero, an estimate
or a figure of a different kind standing in: a budget column showing 0 committed reads as
*nothing has been bought*, which is a false statement about the company when the truth is
*goods receipts are not built*.

**Committed is not spent.** `committed` is the value of purchase orders placed. `spend`
(30 Dec 2026) is purchase invoices accounts has accepted, with how much of it is paid. The
two are never mixed.

## Why it depends on nothing

Architecture rule 2 says a module may import another only through its `public` and only if
it declares it as a hard dependency. A dashboard that read a dozen modules would therefore
have to **hard-depend on a dozen modules** — and a licence for the dashboard would become
a licence for everything it can show.

So the readers are **registered at start-up** instead, by `app.main.wire_analytics`, from
whatever the installation actually has (the same pattern as `wire_project_directory` and
`wire_reference_rates`). Each reader is the owning module's own public function, nothing
more. A module that is not installed registers nothing; a module that is installed but not
licensed by this company refuses the read with `NotAvailable`. Both mean the same thing
here: the panel is not drawn, the screen still answers 200, and `not_available` names it.

`sources.READERS` is the whole list, and `register` refuses a name that is not on it — a
typo would otherwise show as a permanently absent panel nobody could explain.

| Reader | Owner | What it gives |
|---|---|---|
| `projects`, `departments`, `sourcing_rules` | platform | the projects this person may see, a project's departments and shares, the company's minimum quotations |
| `capex_plans`, `tender_risk` | `capex` | tender value, approved CAPEX, planned saving; tender conditions by the risk a person set |
| `requisitions`, `awaiting_rfq` | `requisitions` | counts and values per project and department; approved and not yet sent to RFQ |
| `rfqs`, `quote_counts` | `rfq`, `quotations` | RFQs and their status; live quotes per RFQ |
| `po_counts`, `po_committed`, `po_listing` | `purchase_orders` (and `service_orders` for `po_committed`, 30 Dec 2026) | the four count boxes, committed value per project and month (purchase orders and released service orders), the orders themselves |
| `vendors` | `vendors` | this company's vendors and their relationship status |
| `approvals`, `approvals_mine` | `workflow` | what is open, counted and valued, and how much waits for this one person (O-11) |
| `invoices` | `invoices` | purchase invoices with their status: spend, what to verify, what is ready to pay |
| `payables` | `payables` | unpaid, overdue and accrued bills |
| `service_orders` | `service_orders` | live work orders, billed and waiting |
| `stock` | `inventory` | stock and asset totals |
| `negotiations` | `negotiation` | rounds and what they saved |
| `performance`, `past_purchases` | `reporting` | savings against tender rates, vendor delivery and scores; what was bought each year |
| `plan` | `planner` | planned materials past the date to send their RFQ |
| `store_list`, `stock_lines` | `inventory` | the stores this person may see and who runs each (`projects.view`); what they hold (`inventory.view`) |
| `store_receipts` | `receiving` | one store's goods receipts, with the name of the challan's copy |
| `store_requests` | `requisitions` | the requisitions, also for whoever keeps a store (`inventory.view`); the store page shows no price |

**The rows from `invoices` down need more than the dashboard permission** (30 Dec 2026).
Those figures are company-wide or commercial on their own screens, and any reader may ask
for any view, so each needs its owner's licence **and** its own screen's permission. A
person without it finds the figure in `not_available`, in words that do not say which of the
two is missing.

Two of these were added for this module, each in its owner's module and each useful beyond
this screen: `purchase_orders.public.committed` (per project and per month, which Projects
& Budget and Department Views also needed) and `capex.public.tender_risk_counts`.

`capex.plans` and `capex.tender_risk_counts` are keyed by project but take no principal, so
they return the whole company. `analytics` narrows both to the projects
`projects.listing` gave this person: a roll-up must not be the one screen that shows
somebody a project they may not open.

## The four dashboards

The prototype has four, chosen by designation in its own `viewOf` map, and that map is
copied designation for designation rather than invented here:

| Designation | Lands on |
|---|---|
| Super Admin, Project Manager | `management` |
| Procurement Manager, Procurement Officer | `procurement` |
| Engineering Head, Engineering Officer, Engineer-in-charge, Department Head | `engineering` |
| Accounts / Finance | `finance` |

A person holding several designations gets the first in `management, procurement,
engineering, finance` order, so a Procurement Manager who is also an Engineer-in-charge is
not quietly moved to engineering. The map chooses a **default**, it does not fence anybody
in: `?view=` serves any of the four to anyone whose permission covers the screen, because
the view is not a permission and the figures inside it are scoped the same way whichever
one is asked for.

| View | Panels |
|---|---|
| `management` | budget (tender value, approved CAPEX, planned saving), committed and its share of CAPEX with a monthly series, one row per project, RFQ counts, purchase-order counts, spend, achieved savings, vendor performance, the plan, past purchases |
| `procurement` | requisitions awaiting RFQ, RFQ counts against the company's own minimum, purchase orders, requisition counts and values, negotiations, achieved savings, the plan |
| `engineering` | requisitions by project and department, awaiting RFQ, deliveries (live, overdue, due within 10 days), stock and assets, the plan |

An RFQ counts as awarded while its award stands, and is then no longer *ready to compare*. An order is late only while goods are still to come: once Receive Material has accepted everything on it, it is not late, even before it is closed.

Every one of the four also carries **approvals**: what is open, what it is worth, and how many wait for the person reading it. `workflow` scopes that exactly as it scopes the inbox, so the same box is right for a Super Admin and for an engineer. Narrowed to a category, it counts only requests about a requisition, an award or an invoice of that category.
| `finance` | committed and its share of CAPEX, the monthly series, purchase orders, spend, invoices, bills, service orders |

`ready_to_compare` counts RFQs that have reached **this company's** `min_quotations`
(organisation settings), never a fixed 2. A project's `elapsed_bp` is how much of its own
duration has passed; a project with no start date or no duration has **no** elapsed figure
rather than 0%, which would read as "it has not started".

## The CEO Summary

The headline figures, the deterministic summary, one row per project, the department
scorecard, and what is absent.

The prototype shows the summary card as **"AI summary (simulated)"**, but there is nothing
AI about it there either: every bullet is computed from the figures above it. So it is
served as plain sentences read off the headline, labelled `method: "deterministic"` on the
page and on every line, and no provider is involved. **A sentence whose figure is missing
is not written at all** — a summary saying "0% committed" when nothing publishes committed
value would be a false statement, not a blank panel.

The department scorecard carries each department's CAPEX share, its allocation in paise
and what it has raised. What a department has **committed** is absent: a purchase order
carries its project, not a department.

## What these screens cannot show, and why

Every entry below is served to the screen with its reason (`sources.ABSENT`), so the
person reading it knows the difference between a nil figure and an unbuilt one.

| id | Why |
|---|---|
| `committed_by_department` | An order carries its project, not a department. |
| `cycle_time` | No target is recorded for any stage; the prototype carries fixed numbers in its own code, and copying them would be inventing this company's service levels. |
| `price_distribution` | `quotations` publishes one comparison per RFQ. |
| `project_health` | No rule says what makes a project red, and a traffic light invented here would be read as the company's own judgement. |

Every other figure is named here only when it is closed to the reader, its module is not
used, or there is nothing to work it out from (no tender rate, an empty plan, no order due).
Who *holds* each approval is still not published: that box counts, it does not name people.

The CEO holds the other screens by default but **not** `projects.view_all`, so until the
Super Admin grants it (or puts them on projects) a CEO's summary covers no project. Spend is
then named as missing, not shown as nothing.

## Endpoints (`/api/v1/analytics`)

```
GET /dashboard[?view=management|procurement|engineering|finance]   analytics.dashboard.view
GET /ceo-summary                                                   analytics.ceo_summary.view
GET /start[?project_id=]                                           anybody in the company
```

`/start` is the first page after signing in (final design, 2 Jan 2027): what is open at each
step from a requisition to a paid bill, and what waits for this person. Each step needs the
permission of its own screen and is left out without it. For a Super Admin every open
approval waits, because they may decide in anybody's place.

The achieved saving on the procurement dashboard is also shown to whoever holds
`quotations.award`, without the vendors' scores (asked for by the founder for the
Procurement Officer, 2 Jan 2027). The category filter lists the whole catalogue.


All need the `analytics.dashboard` licence; an unlicensed company gets **404**, not 403,
so it cannot probe what it has not bought. There is no write route and no body anywhere in
this module. A vendor company gets 403: it has no roll-up of its customer's numbers.

Access (acc_0017, from `role-screen-access.md` rows 2 and 3): `analytics.dashboard.view`
goes to the **eight** designations ticked on the Dashboard row — Procurement Manager and
Officer, Project Manager, Engineer-in-charge, Engineering Head, Engineering Officer,
Department Head, Accounts / Finance — and `analytics.ceo_summary.view` to the **CEO**. The
founder's matrix gives the CEO no Dashboard tick and the other eight no CEO Summary tick,
and that is exactly what the defaults say; a Super Admin holds both, as it holds every
company-level permission.

## Public interface

```
CAPABILITY                       the licence these screens need
dashboard(db, actor, view=…)     one of the four dashboards
ceo_summary(db, actor)           the CEO's page
default_view(db, actor)          which dashboard this person lands on
register(name, reader)           wiring, called only by app.main.wire_analytics
```

## Not built yet

1. **Everything in the table above**, each waiting on its owner or on a decision.
2. **A date filter.** The prototype's dashboards are "as of now"; no screen offers a
   period, and the monthly series is the whole history this system has issued.
3. **Per-department committed** — blocked on nothing being published, not on effort.

## Questions

| # | Question | Now |
|---|---|---|
| A-1 | Should the Dashboard be one screen whose panels follow a person's permissions, instead of four named views? | Four named views, as the prototype has them, on the founder's instruction of 9 Dec 2026. The permission check is still per panel's source, so a person sees only what their modules and project scope allow. |
| A-2 | Should the CEO Summary's narrative be written by a model once a provider is approved (**D24**)? | Deterministic sentences, labelled as such. Nothing here would change but the label, and the figures would still be read off the records. |

## Added for the approved design v2.5 (2 Jan 2027)

- **Needs CEO attention** lists the records themselves (`desk.attention`): items past their RFQ
  date, late orders, bids above the CAPEX rate, invoices that do not match. **Also worth a look**
  (`also_attention`) adds what has no single record: orders over the approved CAPEX, penalty at
  risk, conditions a person rated high, overdue bills, low stock.
- **Project health** is red with three items late to buy or any late order, watch with one or two
  items late, otherwise on track. It is the design's rule, not one the founder has set.

## The bell (2 Jan 2027)

`GET /analytics/bell?project_id=` — what waits for this person now: `{from, count, items}`, each
item with `kind`, `title`, `about`, `link_path` and `finished`. Nothing is stored; a line leaves
the moment the work is done. It reads the same readers as the dashboard, so a person without a
screen's permission, or a company without the module, has no such line, and only the company's
own records are listed.

Who sees what is **one table**, `SHOWS` in `app/modules/analytics/bell.py` (founder, 2 Jan 2027;
chosen for the demonstration, and to become a company setting later):

| Designation | Lines |
|---|---|
| Super Admin | time to procure, approvals, new requisitions, quotes to compare, orders to acknowledge, invoices, late deliveries, own reminders |
| Procurement Manager, Procurement Officer | the same without invoices and deliveries |
| Accounts / Finance | approvals, invoices, own reminders |
| Engineer-in-charge, department heads | time to procure, approvals, late deliveries, own reminders; a department head only for the departments they head |
| Everyone else (CEO, Engineering Head, Project Manager, stores …) | their unread messages; one already done is marked "Done" |

Own reminders are the person's unread ones of the last 7 days, at most 10. The final design also
counts records of the other demonstration companies; ours never does.

## Department Views (2 Jan 2027)

`GET /analytics/departments?project_id=` and `GET /analytics/departments/stores/{id}?project_id=`
(`places.py`), for anybody of the company with `projects.view`. They keep nothing of their own.

- **Open** is a requisition sent for approval and not yet delivered. By type and by store it is
  one not yet ordered, as in the prototype.
- **Awaiting approval** counts the request's own approval and that of its award.
- **Committed** is the landed value of the live orders that answer the department's requisitions,
  through their RFQ or call-off. An order raised without a requisition belongs to no department.
- **Allocation** is the CAPEX budget by the shares as they are now, here and in the CAPEX plan.
- **A store's** requisitions are those with its `store_id`; older ones are matched by name.
  Its deliveries are the orders that answer those requisitions.
- A department head, and whoever is limited to departments, sees only those. Store people see
  only their own stores. A part the person may not open is `null`, never zero.
