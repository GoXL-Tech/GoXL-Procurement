# Module specification — `notifications` (platform: the Notification Center)

Owner: Savitri · Consumers: every module that has to tell a person something (approvals,
requisitions, bills, deliveries, vendors) · Sources: screen 29 "Notification Center",
`docs/product/feature-catalogue.md` (`core.notifications`), requirement R-217
(the right notice reaches the right person, once) and R-005 (no cross-tenant leak).

One shared inbox. A module never builds its own alerts table and never reads this one: it
calls `notifications.public.notify(...)` and the person reads the result through the
endpoints below.

## Phase 1 — built (30 Nov 2026)

| Area | What it does |
|---|---|
| One alert | Belongs to exactly one person in one company: who sent it (`source_module`, `event_type`), a `kind` (`info`, `action` — you must do something, `alert` — something is wrong), a `title`, a `body`, what it is about (`subject_type`, `subject_id`), the screen path to open (`link_path`), when it arrived and when it was read. |
| Sending | `notifications.public.notify(...)` and `notify_many(...)`, called by other back-end modules inside their own transaction, so an alert exists only if the change that caused it was saved. **There is no endpoint that creates an alert**, so nothing a browser sends can make one. |
| Repeat-safe | An optional `dedupe_key` makes sending safe to repeat: the second call with the same key for the same person and module stores nothing and returns `None`, so a retried job never alerts a person twice. The same key still reaches each different person. |
| My inbox | `GET /notifications` — my alerts, newest first, with `unread_only`, `limit` (1–50) and a `next` cursor (`before`, `before_id`) for the following page. The reply also carries my current unread count. |
| Badge | `GET /notifications/summary` — `{"total", "unread"}` for the bell. |
| Marking read | `POST /notifications/{id}/read` (someone else's alert answers 404; marking twice is allowed and changes nothing) and `POST /notifications/read-all` → `{"marked": n}`. |

## Public interface

```
notify(db, *, org_id, recipient_user_id, source_module, event_type, title,
       body="", kind="info", subject_type=None, subject_id=None,
       link_path=None, dedupe_key=None)       -> notification id, or None if deduplicated
notify_many(db, *, org_id, recipient_user_ids, ... same arguments ...)
                                              -> ids of the alerts that were created
```

`InvalidNotification` (a `ValueError`) is raised if the caller gets it wrong. The checks
before anything is written:

1. `org_id` must be the company of the transaction already in progress;
2. the person must be a user of that company (looked up under row-level security through
   `identity.public.user_status`);
3. `source_module` must be a module that is really installed — the sender names itself;
4. `kind` must be known, `title` must not be blank, and no field may be over its length.

## Data (one table, forced RLS)

| Table | Holds | Changes |
|---|---|---|
| `notifications` | one alert for one person | only `read_at`, and only by that person |

Protection, in layers:

| Layer | What it stops |
|---|---|
| `SELECT` policy: `org_id = app_current_org()` **and** `recipient_user_id = app.user_id` | Reading anybody else's alerts, in your company or another. |
| `UPDATE` policy: the same condition | Marking somebody else's alert as read. |
| `INSERT` policy: `org_id = app_current_org()` | Planting a row in another company, even with raw SQL. |
| `GRANT UPDATE (read_at)` only — no table-wide `UPDATE`, no `DELETE` | Rewriting the words of an alert that was already sent, or deleting one. |
| Service checks (1–3 above) | A module alerting a person who is not in the company it is working in. |

Indexes: `(org_id, recipient_user_id, created_at DESC, id DESC)` for the inbox page, the
same partial index for unread only, and a unique partial index on
`(org_id, recipient_user_id, source_module, dedupe_key)` for repeat-safe sending.

## Phase 2 — built (30 Nov 2026): reminder rules

The company's settings behind the Notification Center's **Rules tab** of the prototype
(`frontend/prototype/meridian-procurement-suite.html`, `settings.remind`). Phase 2 **stores
the settings only**: nothing scans bills, RFQs, deliveries or approvals, and nothing is sent
by e-mail, SMS or WhatsApp.

| Area | What it does |
|---|---|
| Events watched | The prototype's ten reminder events, each on or off: overdue bill payment, bill due soon, RFQ quotation deadline, delivery due, approval pending, PO acknowledgement pending, bulk order validity, invoice mismatch, GST filing / ITC risk, low stock. |
| Channels | `inapp`, `email`, `sms`, `whatsapp`, each on or off. Only `inapp` delivers anything today (the Phase 1 inbox); the other three are stored as a preference and **send nothing**. `GET …/rules/options` says so per channel (`delivers`). |
| Lead times (days) | `bill`, `delivery`, `rfq`, `approval` — how many days ahead a reminder should start. 0–90. |
| Automatic reminders | `auto_scan` is remembered. **No scanner runs in Phase 2**, so the flag has no effect yet; `options.automatic_reminders_run` is `false`. |
| Defaults | A company that has never saved has no row and gets the prototype's values: every event on, `inapp`/`email`/`sms` on and `whatsapp` off, lead times 5 / 3 / 2 / 2, `auto_scan` true. `source` in the reply is `defaults` or `company`. |
| Who may change | `notifications.setup`, declared in the manifest. A Super Admin holds every company-level permission of the installed modules, so a Super Admin has it and nobody else does unless it is granted. Everyone in the company may **read** the rules, so people can see which reminders they will get. |
| Saving | A change saves only the parts that are sent; anything left out keeps its value. Every change is written to the history log as `notifications.rules_changed`, with what changed before and after. |

### Endpoints

| Endpoint | Who | What it does |
|---|---|---|
| `GET /notifications/rules` | any buyer user | the rules in force, with `source`, `updated_at` and `updated_by` |
| `GET /notifications/rules/options` | any buyer user | the event types, channels and lead times with labels, and what delivers today |
| `PUT /notifications/rules` | `notifications.setup` | change any part of the rules |

### Data (both tables: forced RLS on `org_id`)

| Table | Holds | Notes |
|---|---|---|
| `notification_rules` | one row per company: four channel switches, four lead times, `auto_scan`, who saved and when | `CHECK` lead times 0–90; `CHECK` at least one channel on |
| `notification_rule_events` | one row per watched event (`org_id`, `event_type`, `enabled`) | `CHECK` on the ten event types; a new event type needs no schema change |

Vendor organisations have no reminder rules (403): reminders are a buyer company's setting,
even though vendors receive some of them.

### Business rules that need approval

| # | Rule as built | Why it needs a decision |
|---|---|---|
| B-1 | Lead times are limited to 0–90 days. | The prototype has no limit. A limit stops a typo such as 9999 days, but the real maximum is a business choice. |
| B-2 | At least one channel must stay switched on. | The prototype allows all four off and then quietly falls back to in-app. Refusing the save is clearer, but it is a new rule. |
| B-3 | `auto_scan` still defaults to **true**, while nothing scans. | Taken from the prototype. If a company should opt in instead, the default must change before the scanner is built. |
| B-4 | Only a Super Admin may change the rules; everybody may read them. | Matches the prototype ("Super Admin can change / view only"). Confirm no other role (e.g. Procurement Manager) should be able to change them. |
| B-5 | Rules are company-wide. | The prototype has no per-project or per-person rules. Per-person preferences are the separate Notification Configuration screen (68). |
| B-6 | An event a company has never answered for counts as **on**. | Matches the prototype (`kinds[k] !== false`). |

## Phase 3 — built (30 Nov 2026): upcoming events and delivery

The Notification Center's **Upcoming Events** tab and the act of sending a reminder.

### Part A — upcoming events

The Notification Center knows nothing about bills, RFQs or stock. Each owning module
registers an **event source** that looks at its own tables and returns the reminders it
wants; this module applies the company's Phase 2 rules, shapes and sorts the events, sends
them and keeps the log. Nothing here reads another module's tables.

```
register_source("payables", ("bill_due", "bill_overdue"), my_source)

def my_source(db, ctx) -> Sequence[ReminderEvent]: ...
    # ctx: org_id, today, lead_days (the company's), kinds (still switched on)
```

A `ReminderEvent` carries exactly what the screen shows: `kind`, a stable `key`, `title`,
`message`, `recipients`, `priority` (`high` / `medium` / `low`), `due_date`, `project`,
`reference` and the `channels` the module suggests. A `Recipient` is a `user` (one person
of this company), a `role` (everybody holding it, resolved with
`access.public.role_holders`) or a `vendor` organisation.

All ten event types of the prototype are supported by the pipeline and covered by tests
(`bill_overdue`, `bill_due`, `rfq_deadline`, `delivery`, `approval`, `po_ack`,
`bulk_expiry`, `invoice_issue`, `gst_risk`, `low_stock`). **No real source is registered
yet**, because the modules that own that data are not built — see the dependency table
below. Until then those event types simply return nothing, and
`GET …/events/summary` lists them in `event_types_without_a_source` so the gap is visible
rather than hidden.

What the Notification Center does to every event it collects:

| Step | Rule |
|---|---|
| Event type switched off in the company's rules | left out, even if a module offers it |
| Channels | what the module suggests, kept to what the company switched on; if that leaves nothing, the in-app inbox is used (as in the prototype) |
| Order | highest priority first, then the earliest due date, then the key |

### Part B — delivery

| Area | What it does |
|---|---|
| Manual sending | `POST /notifications/events/send` by a person holding `notifications.send`. **Nothing is sent automatically**: there is still no scheduler. |
| In-app | Really delivered: the reminder becomes a Phase 1 inbox row for each person, so `status = sent` is true and the log keeps the `notification_id`. |
| E-mail / SMS / WhatsApp | **No provider is connected** (decision D07 is open). The attempt is recorded as `pending_provider` with the reason, and the system never says the message was delivered. `GET /notifications/channels` says per channel whether it `delivers`. |
| Duplicate prevention | One row per company, event, recipient, channel and **day** (a unique index). Asking twice on the same day sends nothing again and is reported as `skipped`. |
| Failures | Recorded as `failed` with `last_error` and the attempt count. |
| Safe retry | Sending again retries a failed row **in place** (no second row). After three attempts it stops and is reported as `attempts_exhausted`, so a person looks at it. |
| Vendor recipients | A vendor has no inbox inside the buyer's company, so a vendor reminder cannot be delivered yet; it is recorded as `failed` with the reason, never as sent. |
| Future channels | A new provider is one class with a `deliver(...)` method added to `CHANNEL_PORTS` in `delivery.py`. Nothing else changes. |
| History log | Every send writes `notifications.reminders_sent` with the counts. |

### Endpoints

| Endpoint | Who | What it does |
|---|---|---|
| `GET /notifications/events` | any buyer user | everything that needs a reminder now (filter with `kind`) |
| `GET /notifications/events/summary` | any buyer user | totals per event type and priority, plus event types with no source |
| `GET /notifications/channels` | any buyer user | what each channel really does today |
| `POST /notifications/events/send` | `notifications.send` | send now: all of them, or `keys` / `kinds` |
| `GET /notifications/deliveries` | any buyer user | the delivery log, newest first, with `delivered` per row |

### Data

| Table | Holds | Database checks |
|---|---|---|
| `notification_deliveries` | one row per company, event, recipient, channel and day: status, attempts, `last_error`, the inbox row for in-app, who asked and when | status is `sent` / `pending_provider` / `failed`; only an in-app row that was sent may carry a `notification_id`; attempts 1–10; unique key stops a second send the same day |

Forced RLS on `org_id`. Vendor organisations get 403 on all Phase 3 routes.

### Dependencies on modules that do not exist yet

| Event type | Needs | Owner | Status |
|---|---|---|---|
| `bill_overdue`, `bill_due`, `invoice_issue` | bills / payables and invoices | Aarya | not built |
| `rfq_deadline` | RFQs and quotations | Ayush | not built |
| `delivery`, `po_ack` | purchase orders, delivery / GRN | Ayush + Aarya | not built |
| `approval` | a **public list of pending approval steps**; `workflow.public` today offers only `start`, `resubmit`, `withdraw`, holds and `for_subject` | Aarya | **change request needed** — the engine's inbox is private, and this module must not read its tables |
| `bulk_expiry` | bulk orders / call-offs | Aarya | not built |
| `gst_risk` | GST verification | Aarya | not built |
| `low_stock` | inventory | Aarya | not built |
| project names on an event | `projects.public` | Ayush | not built (a source passes the project as text for now) |
| vendor-facing delivery | a vendor-side inbox or a real e-mail / SMS provider, and a decision on cross-company delivery | Savitri + founder | open |

### Business rules that need approval (Phase 3)

| # | Rule as built | Why it needs a decision |
|---|---|---|
| B-7 | If the company switched off every channel a module suggested, the reminder still goes to the in-app inbox. | Matches the prototype's fallback, but it overrides the company's choice. |
| B-8 | A reminder is sent at most once per recipient, channel and **day**. | Matches the prototype. Confirm the window is a day and not, say, 12 hours for overdue bills. |
| B-9 | Three attempts, then it stops. | New rule; the prototype never retries. |
| B-10 | A role reminder counts as delivered if it reached at least one holder of the role. | Needs confirming for roles held by several people. |
| B-11 | Sending is a separate right (`notifications.send`), which only a Super Admin holds by default. | The prototype uses a `notify` right that other roles can have; who should get it must be decided in Users & Access Control. |

## Phase 4 — built (30 Nov 2026): Sent Log and dashboard

The Notification Center's **Sent Log** tab and the four counters at the top of the screen.
Both only read what Phase 3 already writes: no new table, no second way of sending, and
still nothing automatic.

### Part A — Sent Log

`GET /notifications/deliveries` (added in Phase 3) now answers everything the tab shows.

| The screen shows | Where it comes from |
|---|---|
| date and time | `sent_at` (and `sent_on` for the day) |
| event type and title | `event_kind`, `event_label` (the words the prototype shows), `title` |
| recipient | `recipient` (kind, id, name) |
| channel | `channel` |
| the message | `message` — **new in Phase 4** (migration `not_0004` adds the column; Phase 3 kept only the title) |
| what really happened | `status` and `delivered` |
| why it did not | `failure_reason` (status `failed`) or `waiting_reason` (status `pending_provider`); `last_error` is the raw text of either |

The three outcomes are always told apart:

| `status` | `delivered` | Means |
|---|---|---|
| `sent` | `true` | it really went out (in Phase 3–4 that means the in-app inbox) |
| `pending_provider` | `false` | the company wants that channel, but no e-mail / SMS / WhatsApp provider is connected, so **nothing was sent** |
| `failed` | `false` | it was tried and did not work; `failure_reason` says why, and it may be retried |

Pages and filters (all optional): `limit` (1–200), `status`, `kind` (repeatable),
`channel`, `recipient_kind`, `reference`, `date_from`, `date_to`, and the cursor
`before` / `before_id`. The reply is `{"items": [...], "next": ..., "counters": {...}}` —
`next` is the cursor for the following page, `null` on the last one. An unknown filter value
is refused with 422.

**Change of shape:** in Phase 3 this endpoint returned a bare list. It now returns the page
object above, because the tab needs paging. The front end is not connected yet, so nothing
else had to change.

### Part B — dashboard

`GET /notifications/dashboard` answers the whole tile strip in one call.

| Tile | Field | How it is worked out |
|---|---|---|
| Events needing a reminder | `events_needing_reminders` | the Phase 3 event pipeline, with the company's Phase 2 rules applied |
| …of which high priority | `high_priority` (and `by_priority`) | the same list, counted by priority |
| Sent today | `sent_today` | deliveries with `status = sent` and today's date |
| Total sent | `total_sent` | deliveries with `status = sent` |
| Automatic mode | `automatic_mode` | `configured` is the company's `auto_scan` rule; `running` is **always false** today, with a `note` saying there is no scheduler |

`not_delivered` reports the waiting and failed counts separately, for today and in total.
**A reminder that is waiting for a provider, or that failed, is never added to `sent_today`
or `total_sent`.** `channels` repeats what each channel really does, and
`event_types_without_a_source` names the event types whose module is not built.

### Who may see it

Everybody in the buyer company may read the Sent Log and the dashboard: they are the
company's own history, and reading needs no `notifications.send`. Vendor organisations get
403. Forced RLS on `org_id` keeps one company's history and counters out of another's
answers, filters included.

### Missing business-module integrations (unchanged from Phase 3)

The counters are honest about an empty system: with no event source registered, "events
needing a reminder" is 0 and `event_types_without_a_source` lists all ten. Bills, RFQs,
purchase orders, deliveries, bulk orders, invoices, GST and stock still have no module, and
the approval event still needs a public list of pending steps from Aarya's engine.

### Business rule that needs approval (Phase 4)

| # | Rule as built | State |
|---|---|---|
| B-12 | "Today" is the **Indian day** (Asia/Kolkata), the same business timezone the history log uses. | **Decided and fixed in Phase 5.** It was the server's day (UTC) in Phase 4, which both mis-counted "sent today" and let the same reminder go out twice inside one Indian day. See the verification report. |

## Phase 5 — verification and day-boundary fix (30 Nov 2026)

A full check of Phases 1–4 against the prototype, written up in
`docs/implementation/notification-center-verification.md`: what is fully built, what is
partial, what is missing, what waits for another module, and what waits for a business
decision. Three real bugs came out of it, all about **which day it is**.

| Fix | What was wrong |
|---|---|
| One business day, in `notifications/clock.py` | The delivery row was stamped with the application container's day (UTC) but the counters compared it with the database server's own `current_date` — two clocks for one question, so "sent today" could be wrong on any server not set to UTC. |
| That day is **Asia/Kolkata** | With a UTC day, reminders between midnight and 05:30 IST counted towards the previous day, and a reminder at 23:00 IST and again at 01:00 IST fell on two UTC dates, so the once-a-day rule let it go out **twice** in one Indian day. |
| Migration `not_0005` | The `sent_on` default was `current_date`; it is now the Indian day, so a row inserted without an explicit day cannot disagree with the counters. Existing rows are untouched. |

The business day is used in exactly four places — the delivery stamp, the once-a-day rule,
the in-app duplicate key and the scan day given to event sources — and the dashboard now
returns `day: {date, timezone}` so a reader can see which day the counts mean. Per-company
timezones were considered and not built: there is no company setting for one, and its right
home would be `organisation_settings` (a change request to the organisations module), not a
second timezone of ours.

`backend/tests/test_notification_day.py` — 10 tests, including the day boundaries by hand
and one that fails if the counters ever go back to the database's own clock.

## Not built yet (next phases)

| Gap | Note |
|---|---|
| Real event sources | The pipeline is ready and tested, but no module registers a source yet, so no real bill, RFQ, delivery, approval, PO, bulk order, invoice, GST or stock reminder can be found. See the dependency table in Phase 3. |
| Automatic scanning | Still nothing runs on a timer: a person presses send. `auto_scan` is only remembered. |
| Email, SMS and WhatsApp delivery | In-app only. The channel choice is stored and every attempt is logged as `pending_provider`; nothing is sent. Sending out goes through `app.integrations.messaging` and the `jobs` module, with a `notification_deliveries` table (`docs/architecture/database-architecture.md`). |
| Per-person preferences | `notification_preferences` (screen 68, Notification Configuration): which alerts a person wants, and by which channel. Phase 2 settings are company-wide. |
| Listening to events instead of direct calls | Modules publish events (e.g. `workflow.approval_step_pending.v1`, `projects.members_changed.v1`); a subscriber would turn those into alerts so senders need no notification code at all. Phase 1 uses the direct call, which is simpler and already repeat-safe. |
| Recipient groups by role or scope | Today the caller passes user ids (`notify_many`). Resolving "every Purchase Manager of project X" belongs with `access` scopes. |

## Tests

`backend/tests/test_notification_log.py` — 19 tests (Phase 4): the empty log, a sent
reminder showing every field the screen needs, the three outcomes told apart, each filter,
refused filter values, paging with no row seen twice, newest first, the counters following
only what really went out, events and high-priority counts, an event type switched off,
automatic mode configured but not running, which channels deliver, the log page carrying the
same counters, reading allowed for any member, 401 without signing in, 403 for a vendor, and
one company never seeing another's history or counters (filters included).

`backend/tests/test_notification_events.py` — 29 tests (Phase 3): all ten event types
listed with every detail, counts by type and priority, ordering, an event type switched off,
channels following the rules, the lead times reaching a source, a source that misbehaves,
invalid events refused, in-app delivery really arriving, e-mail / SMS / WhatsApp never
claimed as delivered, role reminders reaching every holder, vendor reminders not claimed,
no second send the same day, sending only chosen reminders, failure recorded and retried
three times then stopped, the history-log entry, who may send, and isolation between
companies (log, inbox and raw SQL).

`backend/tests/test_notification_rules.py` — 28 tests (Phase 2): defaults, the ten event
types, only in-app delivering, reading by any member, saving part of the rules, the history
log entry, the module interface, every validation refusal, the database check constraints,
who may change the rules (Super Admin yes, ordinary member and Procurement Manager no,
vendor 403), and isolation between two companies for both tables.

`backend/tests/test_notifications.py` — 19 tests (Phase 1): the inbox and paging, the badge, marking
one and all read, 404 for another person's alert, a person cannot see or mark another
person's alerts, one company cannot see another's, a module cannot alert a user of another
company, raw SQL cannot plant a row across companies, the words of a sent alert cannot be
changed and alerts cannot be deleted, vendor users have their own inbox, repeat-safe
sending, and refusal of bad input from a sending module.
