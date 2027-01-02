# Module specification — `planner` (AI Procurement Planner)

Owner: **Ayush** (taken from the later pool, 29 Dec 2026) · Kind: optional
(`planner.schedule`) · Depends on: **nothing** · Owns `procurement_plan_items`,
`procurement_plan_nudges` · Source: screen 6 (`screen-specifications.md` §11, JM p.20–22,
screenshots 11 and 11b), BR-207, BRG-C1/C2/C3 · Built 29 Dec 2026.

## What it is

One screen answering one question for a project: *what must I start buying now so that it
reaches site in time?*

Three facts per material answer it — **how much**, **the day it is needed on site**, and
**how long the vendor takes**. Everything else the screen shows is arithmetic on those
three, and every piece of that arithmetic is a rule somebody wrote down.

## Where the three facts come from, honestly

| Fact | Source | State |
|---|---|---|
| Material, unit, description | Material Master's project lines, **copied when the row is added** — as a purchase order copies its terms, so a later edit upstream does not rewrite a plan somebody worked to | Built |
| Quantity | Typed by the person keeping the plan | Built |
| Needed on site | **BRG-C2 is unanswered** — nobody has said whether it comes from the BOQ, the project schedule or a person — so it is typed in | Open question, works today |
| Lead time | **BRG-C1, answered 11 Dec 2026: the vendor fills it in**, and later the system predicts one from history. A vendor can quote `delivery_days` only once an RFQ exists, which is *after* this screen's moment, so today it is typed in and each row records `lead_time_source` (`entered` or `vendor`) | Half open; nothing changes here when vendors can supply one |

## The arithmetic

- **Release the RFQ by** = needed on site − lead time − the company's buffer. The buffer is
  the company's own, set by its Super Admin (**BRG-C3**, answered 11 Dec 2026) through
  Organisation Setup (`rfq_buffer_days`). Where no buffer is set the date is the plain
  subtraction and the row says `release_rule: "plain"` — the behaviour the register
  recorded until somebody decided.
- **Status**: `overdue` (the date has passed), `due_soon`, `upcoming`, or
  `requisition_raised`. There is **no due-soon bucket until the company says how near is
  near** (`plan_due_soon_days`); until then a row is overdue or it is not.
- **Delay at risk** = `(today + lead time) − needed on site`, never below zero: how late
  the material lands if the RFQ goes out today. The reference prototype adds a further 21
  days for the sourcing itself. **That is not copied** — nothing in this system measures
  how long sourcing takes, and 21 days invented here would read as this company's own
  figure. It is named in `not_available` as `sourcing_time`, the same gap the Dashboard
  names as `cycle_time`.
- **Liquidated-damage exposure** = **BR-207**: 0.5% of the project's contract value per
  week of delay, capped at 5%. A project with no contract value recorded has **no**
  exposure figure — not a zero.

## Telling engineering

`POST /planner/items/{id}/notify` sends the project's team a notice read straight off the
row: what it is, how much, when the RFQ should go out, the lead time, the day it is needed.
It is labelled `deterministic`, because nothing on this screen is written by a model. Every
nudge is kept in `procurement_plan_nudges` with what was sent and to how many people — the
reference's Notification log tab — and a nudge is never edited or withdrawn. A project with
nobody on its team is refused, naming the reason, rather than quietly telling no one.

## What this screen cannot show

| id | Why |
|---|---|
| `ai_suggestion` | The screen is called the AI Procurement Planner and the reference draws a suggestion per row. With no provider approved (**D24**) there is nothing to suggest with, and a sentence invented here would be this module giving commercial advice of its own. |
| `sourcing_time` | Nothing records how long this company takes from released RFQ to order. |
| `vendor_lead_time` | Named while any row's lead time was typed by a person rather than supplied by a vendor (BRG-C1). |
| `central_consolidation` | The reference's second tab, grouping the same material across projects into one buying decision. It needs a rule for when two projects' needs may be bought together — whose budget, whose date — and nobody has written one. |

## Endpoints (`/api/v1/planner`)

```
GET    /projects/{id}            the plan, its counts and its absences   planner.view
GET    /projects/{id}/log        the Notification log tab                planner.view
POST   /projects/{id}/items      put a material on the plan              planner.manage
PATCH  /items/{id}               change quantity, dates, lead time, note planner.manage
DELETE /items/{id}               take it off the plan                    planner.manage
POST   /items/{id}/notify        tell the project's team                 planner.notify
```

A vendor company gets 403; a company without the licence gets 404.

## Depends on nothing

Material Master says what materials a project has; Requisitions says what has already been
asked for, so a row somebody has acted on stops being chased. A company can plan what it
must buy without having bought either, so both are read through ports the composition root
wires (`wire_planner`), and each answers `None` without that licence. When Requisitions
cannot be asked, `requisition_raised` is **null, not false** — *nobody is recording
requisitions* is not *nothing has been requested*. A **rejected or withdrawn** requisition
does not count: nothing will be bought on it, so the row is chased again.

## Access (acc_0024)

Seeing the plan is the screen table's row: Super Admin and the eight designations ticked.
Telling engineering follows the documented "Send notifications" action, narrowed to those
who can open this screen. **Keeping the plan has no row in the action table at all**: it is
given to the people who raise requisitions, because a plan row is the thing that becomes
one. That is a reading, not an instruction — see the question below.

## Questions

| # | Question | Now |
|---|---|---|
| P-1 | Who may keep a project's plan — add a material, move a date, change a lead time? The action table has no row for it. | The five designations that raise requisitions and can open the screen. The Store Manager raises requisitions but cannot open this screen, so they are left out. |
| P-2 | Where does the needed-on-site date come from (**BRG-C2**) — the BOQ, the project schedule, or a person each time? | Typed in. |
| P-3 | Should a plan row allow staged deliveries of the same material? | One row per material per project; two rows would double every count on the screen. |
| P-4 | Should the planner itself raise the requisition, rather than asking engineering to? | It tells engineering; raising it stays a person's act, as every other requisition is. |

## Added for the approved design v2.5 (2 Jan 2027)

- **Plan from the BOQ** (`POST /projects/{id}/from-boq`): adds approved items not yet planned,
  with the same assumed dates as Project Setup. What is already planned is left alone.
- **All projects** (`GET /all`): the same material for several projects on one line.
- **Remind about all due items** (`POST /projects/{id}/notify`): one message, and an item already
  mentioned is not mentioned again.
- P-4 still holds: "Ask for it" opens a requisition **draft**; a person raises it.
