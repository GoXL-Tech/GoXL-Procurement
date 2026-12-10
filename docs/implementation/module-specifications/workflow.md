# Module specification — `workflow` (platform: the approval engine)

Owner: Aarya · Consumers: requisitions, purchase orders / vendor award (Ayush), bills and
payments (Aarya) · Sources: journey PDF p.2–3 and screens 4, 12, 17, 18;
`docs/founder-requirements/approval-matrix.md`.

One shared engine decides **who must approve a record, and in what order**. Modules never
build their own approval logic and never read the engine's tables: they call its public
interface and listen to its events.

## Built

| Area | What it does |
|---|---|
| Ladders | Three: `requisition` (before the RFQ), `order` (vendor award, before the PO), `payment` (before the accountant releases payment). |
| Rules | Per ladder: up to 8 amount bands, limits rising, last band open-ended ("up to X" includes X); each band has its chain of roles in order. Company rule, plus an optional rule for one project ("revert to company default"). Every change is a new version; old versions are kept and cannot be edited. Requests in progress keep the version they started with. |
| Reference defaults | A company that has not set rules gets the defaults of its rule preset (Simple when none chosen): the requisition, order and payment ladders of the approval matrix. `POST /approvals/presets/{preset}` replaces all three ladders with a preset (simple, small_business, mid_size, large_enterprise). |
| Starting a request | `workflow.public.start(...)` by the owning module: ladder, record (module, type, id), amount in paise, optional project and title. The band for the amount gives the chain. At most one open request per record. |
| Raiser's role skipped | Steps for roles the raiser holds are marked `skipped` (journey PDF screen 12). If every step is skipped the request is approved at once. |
| Acting | The current step can be acted on by a person who holds its role (project roles — Project Manager, Engineer-in-charge — only for their own project, from access scopes) and is not the raiser. **Approve** moves to the next step; after the last one the request is approved. **Reject** and **Clarify** need a comment and send it back to the raiser. |
| Resubmit / withdraw | The raiser resubmits after Clarify or Reject (a new round, same rule, new amount if the record changed); the raiser or Super Admin withdraws an open request. |
| One person, two steps | **Never allowed (founder, W5, 10 Dec 2026)** — for anyone, the Super Admin included. Someone who approved one step of a request cannot approve another step of it in the same round, in their own name, as Super Admin or through a hand-over. A rule can no longer switch this off (`same_person_many_steps: true` is refused with 422). |
| Leave hand-over (founder, W6, 10 Dec 2026) | The company (`workflow.setup`, Super Admin) hands one person's approvals to a colleague for chosen days: `POST /approvals/delegations` (`from_user_id`, `to_user_id`, `starts_on`, `ends_on`, optional `reason`), `GET /approvals/delegations` (Super Admin: all; others: the ones that name them), `POST /approvals/delegations/{id}/cancel`. While it runs, the stand-in sees the absent person's steps in their inbox, gets the "Waiting for your approval" alert, and can approve them; the step records `on_behalf_of` (the absent person) and the history says so. The stand-in still cannot approve their own request or a second step of the same request. Refused: handing to yourself, end before start, days already over, a hand-over that overlaps another one for the same person, a stand-in who is themself on leave then, or a stand-in outside the company. Every hand-over and cancel is in the audit log. Table `approval_delegations`; column `approval_steps.on_behalf_of`. |
| Super Admin | May act on any step; recorded as `as_super_admin`. Is asked (inbox) only when nobody else can act on the step; such a step is logged `no_approver` and the event says so. |
| Holds | The owning module can put a request on hold (e.g. an invoice on GST hold or a 3-way mismatch blocks payment approval) and release it. Approve is refused while on hold. |
| Inbox and lists | `GET /approvals/inbox` (waiting for me), `GET /approvals/summary` (in progress, waiting for me, approved, value in approval), `GET /approvals` (all — `workflow.view_all`; or `mine=true`), `GET /approvals/{id}` (steps, full history, the rule used, and whether you can act). |
| Setup screen | `GET /approvals/rules` (everyone: who will approve), `PUT /approvals/rules/{ladder}`, `GET …/history`, `DELETE /approvals/rules/{ladder}/projects/{id}`, `GET /approvals/presets` — changes need `workflow.setup` (Super Admin). |
| Requisition approval switch (9 Dec 2026) | Prototype, Approval Workflow Setup, requisition tab: "Require approval before procurement acts". `GET /approvals/settings` (everyone) → `{"requisition_approval": true}`; `PUT /approvals/settings` (`workflow.setup`, Super Admin) switches it. Off: a requisition sent from then on is approved at once — every step `skipped` with the reason `approval_off`, and `workflow.approval_decided` = approved goes out as usual, so the requisitions module needs no change and the requisition goes straight to procurement. Requests already in progress keep their chain. Only the requisition ladder has the switch (award and payment always need approval). Applying a preset switches it back on (prototype). On by default; kept in `approval_settings`, one row per company. |
| Alerts (Notification Center) | Instant in-app alerts through `notifications.public`: "Waiting for your approval" to everyone who can act on the new current step ("Nobody can approve this step" to the Super Admins when nobody holds the role); "approved", "rejected" (with the reason) and "a question about your request" to the raiser. Nobody is alerted about their own action. Reminders: an approval still waiting after the company's "approval age" lead time (default 2 days) is offered to the Notification Center as an `approval` reminder, high priority after twice that; the company's reminder rules decide whether and how it is sent. |
| Events | `workflow.approval_step_pending.v1` (new current step: role, eligible approvers, `no_approver`) for notifications; `workflow.approval_decided.v1` (approved, rejected, clarification_requested, withdrawn) for the owning module. |

## Public interface

```
start(db, actor, *, ladder, owner_module, subject_type, subject_id, amount_paise,
      project_id=None, title=None)
resubmit(db, actor, request_id, *, comment=None, amount_paise=None)
withdraw(db, actor, request_id, *, reason=None)
set_hold(db, actor, request_id, *, owner_module, reason) / release_hold(...)
for_subject(db, *, owner_module, subject_type, subject_id)
approvals_summary(db, actor)   # O-11, added 9 Dec 2026
waiting_for(db, actor)         # O-11, added 9 Dec 2026
```

**Approvals summary (O-11, 9 Dec 2026)** — for the Dashboard and the CEO Summary
("Pending approvals: N, ₹X in the chain", prototype). Read-only, no new tables.

| Function | Returns |
|---|---|
| `approvals_summary(db, actor)` | Open approvals (pending or waiting for clarification), **scoped as the inbox is**: with `workflow.view_all` the whole company (`scope: "company"`), otherwise the open requests this person raised, acted on or can act on now (`scope: "mine"`). `open`, `open_value_paise`, `pending` / `clarification` with their values, `on_hold` (open with a hold such as GST, BR-504), `by_ladder` (requisition / order / payment: count and value), `oldest_open_at`, and `waiting_for_me` with its value. A vendor gets zeros with `scope: "none"`. |
| `waiting_for(db, actor)` | `count`, `value_paise` and `oldest_at` of this person's "My approvals" inbox — including the steps only a Super Admin can approve because nobody else holds the role. |

## Data (forced RLS on every table: a company sees only its own approvals)

| Table | Holds | Changes |
|---|---|---|
| approval_policies | rule versions per ladder (company or project) | only `active` true → false |
| approval_policy_bands | bands of a version | never |
| approval_requests | one request per record | status, round, current step, hold |
| approval_steps | the chain of each round | status and who acted |
| approval_actions | everything that happened, with person, time, comment | never |
| approval_settings | the requisition approval switch, one row per company (no row = on) | the switch, who and when |
| approval_delegations | leave hand-overs: from, to, days, reason | only cancelled (who and when) |

## How the owning modules will use it

- **Requisitions (Ayush):** on submit, `start(ladder="requisition", ...)`; on
  `approval_decided` = approved, the requisition can go to RFQ.
- **Vendor award / PO (Ayush):** `start(ladder="order", ...)`; on approved, the PO is
  created automatically (journey PDF screen 17).
- **Bills and payments (Aarya):** `start(ladder="payment", ...)`; GST hold or 3-way
  mismatch → `set_hold`; on approved, the accountant releases payment and records the UTR.

## Not built yet
1. "The raiser's own manager approves" steps — need the org chart (Ayush).
2. ~~Out-of-office / passing approvals to someone else (D19).~~ **Built 10 Dec 2026** (W6, leave hand-over above).
3. ~~Simple preset, manufacturer: Engineering Head instead of Project Manager on the
   requisition ladder.~~ **Built 9 Dec 2026:** a company whose business type is
   `manufacturer` gets the Engineering Head in the Simple requisition chain — in its
   default rule, when it applies the Simple preset, and in `GET /approvals/presets`
   (approval-matrix.md; business-model-variations.md, JM p.2, p.4, p.5). Every other
   ladder and preset is the same for every business type. Rules already saved are not
   changed: a company that switches to manufacturer applies the Simple preset again.

## Questions for the client — founder answers (10 Dec 2026)

| # | Question | Answer |
|---|---|---|
| W1 | Large company, orders above ₹2 Cr: who approves? (screenshot cut off) | The company decides through its own rules (Setup screen); default stays band 4 chain + Super Admin |
| W2 | Is the payment ladder the same for every company size? | Yes: up to ₹5 L Super Admin; above, Super Admin then CEO |
| W3 | Simple company, orders above ₹25 L: CEO or Engineer-in-charge? | The company decides through its own rules; default stays CEO |
| W4 | Can the CEO / Super Admin release payments, or only the accountant? | The company decides who releases (L2); approval only here |
| W5 | Can one person approve two steps of the same request? | **No, never — Super Admin included. Built.** |
| W6 | Out-of-office hand-over | **The company hands an approver's approvals to someone for chosen days. Built.** |
| W7 | Does CAPEX / budget need its own ladder? | No |
| W8 | May the Super Admin approve any step? | Yes, recorded as "by Super Admin" (still never two steps of one request) |
