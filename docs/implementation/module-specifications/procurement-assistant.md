# Module specification — `procurement_assistant` (AI Procurement Assistant)

Owner: **Ayush** (taken from the later pool, 29 Dec 2026) · Kind: optional
(`procurement_assistant.chat`) · Depends on: **nothing** · Owns `assistant_conversations`,
`assistant_messages` · Source: the prototype's assistant screen, `ai-architecture.md`,
role-screen-access.md · **The part that needs no AI provider**, built 29 Dec 2026.

## What it is

A person asks a question about the company's buying and gets an answer from what they may
already see. It is **read-only**: it approves nothing, sends nothing and changes nothing.
The prototype's assistant also sends reminders and places GST holds; those are not copied.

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
   publishes company-wide).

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

This sets the most it may ever do, not that it does all of it. Today it only answers. If it
is later to *act* for its owner, that person's own rights are the ceiling, and the standing
rule still holds: AI never approves, awards, commits or pays (`ai-architecture.md`).

## The questions

| id | Answers from |
|---|---|
| `pending_procurement`, `urgent` | Requisitions; RFQs and Purchase Orders where open |
| `over_capex`, `lowest_landed` | RFQs and the comparative statement |
| `no_quotations` | RFQs, invited vendors, quotation counts |
| `late_deliveries`, `unacknowledged_orders`, `committed` | Purchase Orders |
| `savings` | CAPEX plans - the **planned** saving only |
| `approvals` | Approval Workflow, scoped as the inbox is |
| `market_rates` | Market Rate Intelligence |
| `bulk_orders` | Bulk Orders |

The prototype counts anything needed within 15 days as urgent. Nobody has given that rule,
so here urgent is what the raiser marked critical or urgent, or what is past its date.

## How a question ends

`answered` · `unclear` (fits more than one question, so it asks which) · `needs_ai` ·
`not_open` · `not_connected` (nothing publishes the figure to it yet) · `read_only` (it was
an instruction). All six are ordinary 200 replies.

## What it cannot answer yet

| What | Why |
|---|---|
| Free-form questions, a recommended next step | Need an approved AI provider (D24) |
| Saving achieved | Recorded nowhere |
| Bills, invoices, spend | `payables` publishes no read of its pending bills |
| Stock and assets | `inventory` publishes one item at a time, no total |
| GST, vendor scores, past purchases and forecast | Not published in a form that can be read here |

## Endpoints (`/api/v1/assistant`)

```
GET    /questions                  the questions this person can ask today
POST   /ask                        {text | question_id, project_id?, conversation_id?}
GET    /conversations              their own conversations, newest first
GET    /conversations/{id}         its questions, without answers
DELETE /conversations/{id}         remove it and its questions
GET    /messages/{id}/answer       answer an earlier question again, now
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
| A-4 | Beyond answering, may it ever do something for its owner - raise a requisition draft, send a reminder - and with whose confirmation? | It only answers. |
| A-3 | May an AI-written answer be stored, and who may read it? | Nothing is stored. |
