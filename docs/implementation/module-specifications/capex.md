# Module specification — `capex` (Project & CAPEX Setup)

Owner: **Ayush** · Kind: optional (`capex.setup`) · Depends on: `projects`, `documents`,
`organisations` (all platform) · Consumers: Projects & Budget, Department Views ·
Source: founder journey PDF p.14–17, screenshots 07a–07d.

## What it is

The four-step wizard that brings a project into existence with its money already attached.
It ends in **one act**: the project, its departments, its CAPEX plan and every department's
allocation are created in a single transaction. A project that exists with no budget, or a
budget with no departments, is not a state anyone should have to clean up.

What this module owns is the *setting up*. The project itself belongs to `projects` and is
created through its public interface, never by writing its tables.

## Built

| Step | What it does |
|---|---|
| 1 — the project | A draft: business model, code, name, client, contract value, duration, start date, state, location, target saving. Everything is optional while it is a draft, because a draft is unfinished by definition. |
| 2 — the BOQ | Import a CSV or the first sheet of an .xlsx with the documented columns — **Description, UoM, Quantity, Rate**, optionally Category, Item Code, Department and Type — or paste the same as text. **All or nothing**: one bad row refuses the whole import, naming the row and what is wrong. A rate is typed in rupees, as the screen shows it, and stored in paise. |
| 3 — review and CAPEX | Add or remove lines by hand, with the **quantity formulator**: driver quantity × factor, plus waste. The formula is stored as it was typed, so the number can be explained later. Totals: tender value, CAPEX budget after the target saving, planned saving. |
| 4 — departments and create | Tick the departments, name each head, set each CAPEX share (must total 100%), then create. The project, its departments, the plan and the allocations land together, and the project goes live. |
| Documents | The tender copy, the BOQ file and anything else are kept with the draft through `documents`. |
| Afterwards | `GET /capex/projects/{id}/plan` gives the plan and every allocation in paise — the figures Projects & Budget and Department Views were missing. |

## Money (BRG-Q2)

Every amount is rounded to the **nearest paisa, half up**, the common Indian accounting
practice. On allocations the remainder goes to the **largest share**, so a project's
allocations add up to its CAPEX budget exactly and to 100%.

The rule lives in one file, `money.py`. **This was decided on 4 December 2026 on the
founder's behalf and is still to be confirmed;** if the answer is different, that file is
the only thing that changes.

## Endpoints (`/api/v1/capex`)

```
GET    /drafts                          open drafts                 capex.view
POST   /drafts                          start one (step 1)          capex.manage
GET    /drafts/{id}                     draft + lines + totals      capex.view
PATCH  /drafts/{id}                     edit step 1                 capex.manage
GET    /boq-template                    the columns a BOQ needs     capex.view
POST   /drafts/{id}/boq                 import a sheet (step 2)     capex.manage
POST   /drafts/{id}/boq/paste           paste BOQ lines             capex.manage
POST   /drafts/{id}/lines               add a line (step 3)         capex.manage
DELETE /drafts/{id}/lines/{line}        remove a line               capex.manage
GET    /drafts/{id}/totals              tender, budget, saving      capex.view
PUT    /drafts/{id}/departments         step 4's shares             capex.manage
POST   /drafts/{id}/create              create everything           capex.manage
GET    /projects/{id}/plan              the plan afterwards         capex.view
GET/POST /drafts/{id}/documents         tender copy, BOQ file       capex.view / manage
```

## Not built yet

1. **Reading the tender.** The reference reads the tender copy and suggests the completion
   period, LD, defect liability and EMD. That needs `ai_gateway`, which is not built. The
   file is stored; nothing is extracted from it.
2. **The setup workbook** of step 1 — one file carrying Project, BOQ and Departments
   sheets. Only the BOQ sheet's columns are documented; the other two are an open gap
   (**BRG-P4**), and guessing a company's column names would be worse than asking.
3. **Demo projects** ("try a ready-made one"). Which organisations may have them, and how
   they are kept away from real workspaces, is **BRG-P5**. Nothing is offered until that
   is decided.
4. **Writing the BOQ into Material Master.** The founder's "Builds: item list" means the
   BOQ should become catalogue items and project lines. Material Master publishes reads
   but no way to create an item, so this module cannot do it without Savitri exposing one.
   The BOQ lives here in the meantime, which is enough for the plan and the figures.
5. **The procurement calendar.** Listed under "Builds" on the screen; no dates are
   modelled yet.
6. **Changing a plan after it is created.** A plan is made once. Revising a budget is a
   real need and a real decision — who may, what happens to allocations already committed
   against — and nobody has taken it.

## Questions

| # | Question | Now |
|---|---|---|
| C-1 | Who may revise a CAPEX budget after the project is live, and what happens to commitments already made against an allocation? | A plan is created once and not changed. |
| C-2 | Should the BOQ become Material Master items automatically, or should somebody review them first? | It stays in `capex`; Material Master has no create interface for another module. |
| C-3 | Is the target saving a percentage of the tender value, or a figure a person types? | A percentage, as the screen shows. |
