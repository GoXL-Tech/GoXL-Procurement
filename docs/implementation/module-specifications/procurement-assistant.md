# Module specification — `procurement_assistant` (AI Procurement Assistant)

Owner: **Ayush** (taken from the later pool, 29 Dec 2026) · Kind: optional
(`procurement_assistant.chat`) · Depends on: **nothing** · Owns `assistant_conversations`,
`assistant_messages`, `assistant_actions` · Source: the prototype's assistant screen, `ai-architecture.md`,
role-screen-access.md · **The part that needs no AI provider**, built 29 Dec 2026.

## What it is

A person asks a question about the company's buying and gets an answer from what they may
already see. It can also do **three small tasks, each only after the person has seen exactly
what will happen and said yes** (founder, 29 Dec 2026). It never approves, awards, orders or
pays. The prototype's assistant acts at once on a sentence, and places GST holds; neither is
copied.

No AI provider is approved (**D24**), so no model is called. The answers are read and
arranged by rule and labelled `deterministic`. A question in free words that no rule
recognises is told so, not guessed at.

## The one promise: never show what the person may not see

Other modules' public functions limit their rows to the person's projects, but whether the
person may open that module's screen **at all** is checked in the module's own route, which a
call from here does not pass. So every read goes through one gate (`sources.py`) that checks,
with the asker's own identity:

1. the **licence** the owning module needs;
2. the **permission** its own screen accepts;
3. the **projects**, applied by the owning module (and here for CAPEX plans, which it
   publishes company-wide). Bills, GST and service orders are
   company-wide on their own screens, so they are here too.

`app.main.wire_assistant` registers each source with its licence and permissions. A question
that is closed says only "not open to you" - never whether the licence or the permission is
missing. A part that is closed is named in `not_available` and left out.

**An answer is never stored.** The history keeps the question; opening it answers it again,
as things stand now and under today's permissions. Somebody taken off a project cannot read
about it in an old conversation. A conversation is private to the person who had it, by
row-level security: their Super Admin cannot open it either.

## Whose powers it has

**Founder, 29 Dec 2026: what the assistant can do depends on the roles and responsibilities
of the person it works for, and the Super Admin sets those.** It has no rights of its own
and no separate settings: the Super Admin changes a role, or makes an exception for one
person, in Users & Access Control, and the assistant follows from the next question.

The person's rights are the ceiling. The standing rule still holds above them: AI never
approves, awards, commits or pays (`ai-architecture.md`), whoever its owner is.

## The small tasks

| id | What a yes does | Needs |
|---|---|---|
| `draft_requisition` | Saves a **draft** material requisition in the person's name. They check it and submit it themselves | `requisitions.raise` |
| `remind_vendors` | Marks an open RFQ as reminded in its vendors' portals. **No email or SMS is sent** | `rfq.create` or `rfq.release` |
| `tell_engineering` | Sends the planner's notice to the in-app inbox of the project's team | `planner.notify` |

1. **Prepare.** The owning module's own function runs inside a savepoint and is undone, so
   the preview is its real answer and its refusals (too much quantity, enough in stock, a
   closed RFQ) come before the question.
2. **Yes or no.** Valid for 15 minutes, once, and only from the person who was asked.
3. **Confirm.** Licence, permission and project are checked again and the task is run as the
   person. If the result differs from what was shown, nothing is done and they are asked to
   prepare it again. The owning module audits the act; the assistant adds
   `procurement_assistant.action_confirmed`, so it is known how it came about.

Typing an instruction does not prepare anything: it offers the task, and the person picks
what it is about. Only an RFQ named by its number is filled in. Adding a task to the list is
a founder's decision, and a test holds the list as it is.

## The questions

| id | Answers from |
|---|---|
| `pending_procurement`, `urgent` | Requisitions; RFQs and Purchase Orders where open |
| `over_capex`, `lowest_landed` | RFQs and the comparative statement |
| `no_quotations` | RFQs, invited vendors, quotation counts |
| `late_deliveries`, `unacknowledged_orders`, `committed` | Purchase Orders |
| `savings` | CAPEX plans (planned), Reporting (achieved against tender rates, where open) |
| `approvals` | Approval Workflow, scoped as the inbox is |
| `market_rates` | Market Rate Intelligence |
| `bulk_orders` | Bulk Orders |
| `bills` | Payables: every unpaid bill |
| `invoices`, `actual_spend` | Purchase invoices and their three-way match |
| `gst` | Payables: GST compliance and credit at risk per vendor |
| `stock` | Inventory: the stores the person may see |
| `expected_deliveries` | Receive Material: ordered material still to come |
| `service_orders` | Service Orders, with what was billed |
| `negotiations` | Negotiation |
| `to_procure` | Procurement Planner |
| `forecast`, `vendor_performance` | Reporting |

The prototype counts anything needed within 15 days as urgent. Nobody has given that rule,
so here urgent is what the raiser marked critical or urgent, or what is past its date.

## How a question ends

`answered` · `unclear` (fits more than one question, so it asks which) · `needs_ai` ·
`not_open` · `not_connected` (nothing publishes the figure to it yet) · `action` (it can
prepare this) · `refused` (an instruction it cannot carry out). All are ordinary 200 replies.

## What it cannot answer yet

| What | Why |
|---|---|
| Free-form questions, a recommended next step | Need an approved AI provider (D24) |

## Endpoints (`/api/v1/assistant`)

```
GET    /questions                  the questions this person can ask today
POST   /ask                        {text | question_id, project_id?, conversation_id?}
GET    /conversations              their own conversations, newest first
GET    /conversations/{id}         its questions, without answers
DELETE /conversations/{id}         remove it and its questions
GET    /messages/{id}/answer       answer an earlier question again, now
POST   /actions/{task}/prepare     show what a yes would do; does nothing
POST   /actions/{id}/confirm       yes: done once, as the person
POST   /actions/{id}/decline       no
GET    /actions                    what they were asked and what they said
```

All need `procurement_assistant.use`. A company without the licence gets 404.

## When a provider is approved

The sources and their gate are what a model would call as its tools, so it could reach
nothing the person cannot. Still to build then: a capability in `ai_gateway`, whose five
present ones are single extractions and not a conversation, and which **stores its inputs and
results** - so the rule above, that an answer is never kept, needs deciding again (A-3).

## Questions

| # | Question | Now |
|---|---|---|
| A-1 | Most designations hold no default right to see projects, requisitions, RFQs, quotations or purchase orders (the open half of **D-16**, `permission-gap-register.md`). Which should they have? | The Super Admin decides, per role or per person (founder, 29 Dec 2026). The **defaults** a new company starts with are still open, so until its Super Admin grants them most people are offered few questions. |
| A-2 | How long is the history kept? | Until the person deletes it. |
| A-4 | May it do things for its owner? | **Answered (founder, 29 Dec 2026): small tasks, after the owner says yes.** Which three is a reading; others can be added. |
| A-3 | May an AI-written answer be stored, and who may read it? | Nothing is stored. |

## Added for the approved design v2.5 (2 Jan 2027)

- Five more questions: past purchases (by year, quarter, project or vendor), assets, what is due
  this week, tax by HSN code, and each project's summary. Each keeps its owner's licence and right.
- Years and quarters are **calendar** ones, as on Past Data & Forecast.
- An answer shows its figures and links to the screen that holds the records.
