# Module specification — `requisitions` (Material Requisitions)

Owner: **Ayush** · Kind: optional (`requisitions.core`) · Depends on: `materials`
(hard); `workflow`, `projects`, `relay` as platform · Consumers: RFQ management, the
planner, analytics · Source: founder journey PDF p.21–22, screenshot 12 and 12a.

## What it is

The start of the buying flow. Someone on a project asks for a material, the company's
approval ladder decides, and once approved it can go to RFQ. This module owns the request
and nothing else: the approval is `workflow`'s, the material and its approved quantity are
Material Master's, the project and its departments are `projects`'. Each is asked through
its public interface; none of their tables is read.

## Built

| Area | What it does |
|---|---|
| One item per requisition | As the screen's table is laid out: requisition, material, quantity, required by, priority, estimated budget, status, department and raiser. |
| Kinds | `material` (an item from Material Master, on a project line), **`service`** (work: a description, an SAC code and the scope) and `small_store` (consumables, PPE, tools, stationery, which have no master record). |
| Service requisitions | A service requisition asks for **work**, and the founder's form is its own: work description, SAC, scope (JM p.22). It names no catalogue item, so this module does **not** depend on Service Master — which answers O-7 without forcing a materials-only customer to licence services. A later phase may add an optional link to a Service Master item. The database keeps the kinds honest: a service carries no material and no project line, and only a service carries an SAC or a scope. |
| Bulk upload | `POST /requisitions/bulk` reads a CSV or the first sheet of an .xlsx with the shared reader (`app.core.sheets`), and creates one **draft** per row. **All or nothing**: every row is checked first and a single bad row refuses the whole upload, naming the row and what is wrong. Nothing is submitted for approval by an upload. `GET /requisitions/template` names the columns. (Material Master imports in two steps because a catalogue import is large; a requisition sheet is a handful of lines, so one step with a clear refusal is kinder than a staging table.) |
| Drawings and specifications | Attached through `documents`, with purposes `drawing`, `specification` and `other`. Only the raiser attaches, and only while the request is theirs to change: once it is with the approvers, the papers it is being judged on stay as they are. |
| The form | Project, requesting department, material, quantity, required-by date, store (`store_id`, an open store of the project) or a delivery place in words (`location`, the store's name when left empty), priority (critical / urgent / normal), estimated rate, specification, remarks. The description and unit come from the material; the rate defaults to the project's CAPEX rate, then the tender rate. |
| **The value picks the chain** | The estimated value is stored on the row when it is submitted and the engine bands on that, so a later price change cannot move an in-flight request to a different ladder. |
| **Approved quantity is checked** | A material on a project has an approved quantity; what is already ordered, less what was cancelled, counts against it. Asking for more than is left is refused with the reason: extra quantity needs a scope change, not a requisition. Requisitions that are merely raised do not count — nothing is committed until an order exists. |
| Numbering | `REQ-EPC001-0001`, unique per company and taken under an advisory lock, so two people submitting at once cannot collide. Not unique globally: two companies may both have `REQ-EPC001-0001`. |
| Submitting | `workflow.public.start(ladder="requisition", ...)`. The engine skips steps for roles the raiser holds, and approves at once if every step is skipped. |
| The decision comes back by event | The engine publishes `workflow.approval_decided`; the relay delivers it to this module's handler, which moves the requisition. Neither module calls the other. The handler is safe to run twice. |
| Never out of date | The stored status is moved by the relay, and no worker runs the relay yet, so the detail endpoint also reads the engine live (`workflow.public.for_subject`). The screen therefore shows the truth even when the stored status is behind. |
| Who sees what | `requisitions.view_all` sees every requisition of the company (procurement, finance, the CEO). Everyone else sees the requisitions of the projects they are on. A requisition you may not see answers **404, not 403**, so another project's requisitions cannot be probed. |
| Reminders | None of this module's own, and none needed: the approval belongs to `workflow`, which already alerts the approvers when a step becomes theirs and registers the Notification Center's `approval` reminder source. A second source here would double every reminder. |
| Only the raiser changes it | Submitting and withdrawing are the raiser's; a Super Admin cannot submit someone else's request. Approving is the approvals screen's business, not this one's. |

## Endpoints (`/api/v1/requisitions`)

```
GET    /requisitions                  list (project, status, mine)   view / view_all
POST   /requisitions                  raise one as a draft           requisitions.raise
GET    /requisitions/{id}             detail + the live approval     view / view_all
POST   /requisitions/{id}/submit      send for approval              raiser only
POST   /requisitions/{id}/withdraw    take it back                   raiser only
```

Status: `draft` → `pending_approval` → `approved` / `rejected` / `clarification` /
`withdrawn`. Later statuses of the reference screen (RFQ Issued, PO Issued, Delivered)
belong to the modules that cause them and are not stored here.

## The stock guard (BR-202, BR-203), built 25 Dec 2026

Inventory & Assets arrived on 5 Dec and publishes `availability(item_code, project_id)`,
written for this guard. It is read here through `stock.py`'s door, registered by the
composition root (`wire_requisitions`), because stock is a module a company buys
separately and a customer with Material Master alone must still be able to raise a
requisition. `requisitions` therefore does **not** depend on `inventory`.

What happens when a material requisition is raised:

| This company's `stock_guard` | Project holds enough | What happens |
|---|---|---|
| off (or no settings row) | — | Nothing is checked. The answer says `checked: false` and why. |
| nobody to ask (no Inventory & Assets, or not licensed) | — | The same, with its own reason. Silence is never read as an empty store. |
| `warn` (Simple, Small) | yes | The requisition is raised. The answer carries the stock, what is spare elsewhere, and `justification_required: true`. |
| `block` (Mid-size, Large) | yes | **Refused (409)**, naming the quantity held, unless the raiser gives a `stock_justification`. |
| either | no | Nothing is asked for. |

Two columns record what happened: `stock_on_hand`, the reading at the moment the
requisition was raised — stock moves afterwards, and a justification has to be read
against the number the raiser was shown — and `stock_justification`, their reason. Both
are null where the guard did not run, so a null means *not checked*, never *no stock*.

**One reading to confirm.** BR-203 says "if stock covers the need, a justification is
required; Simple/Small warn, Mid-size/Large block". It does not say what `warn` does with
a missing justification. The reading here: `warn` asks and records but refuses nothing,
`block` refuses without one. If the founder means something stricter — `warn` also
refusing, or `block` refusing outright whatever the reason — that is a change in one
function.

## Not built yet

1. ~~**The stock guard.**~~ **Built 25 Dec 2026** — see below. What is still open is the
   **prediction** half of BR-202: nothing warns that a requisition will arrive too late,
   because no lead time is stored (BRG-C1, BRG-C3).
2. **Service requisitions.** The screen offers Service / work as a third kind. It would
   make Service Master a hard dependency of this module, so a customer who licensed
   materials alone would be forced to license services too. That is a licensing decision,
   not a technical one — see O-7.
3. **A link from a service requisition to Service Master.** Deliberately absent, as above.
   If the team later wants a service requisition to pick a catalogue service, that is a
   licensing decision first (O-7) and a small change here second.

## Questions

| # | Question | Now |
|---|---|---|
| O-7 | Should a service requisition be able to pick a service from Service Master? | **Answered 4 Dec 2026 for now:** it does not. The founder's form asks for a description, an SAC and a scope, not a catalogue pick, so the two modules stay separable and nobody is forced to licence both. Revisit if the team wants catalogue services. |
| R-1 | Does an approved requisition expire if no RFQ follows? | No rule; it stays approved. |
| R-2 | May a rejected requisition be re-raised, or must it be a new one? | A new one; the engine's own resubmit covers clarification. |
| R-3 | Should the approved-quantity check count requisitions already approved but not yet ordered? | No — only what is ordered is committed. Worth confirming with the founder. |

## Added for the approved design v2.5 (2 Jan 2027)

- **Several items on one form** (`POST /package`): each line is its own requisition under one
  shared reference, and the package is approved once. Everything after that follows the package.
- **How far it has come**: every requisition carries its stage, from asked for to delivered,
  read from RFQ, Quotations, Purchase Orders and Receiving through ports.
- **Before asking** (`GET /before-asking`): quantity left on the project and stock held, shown
  while the form is filled. `GET /small-items` offers store items asked for before.
