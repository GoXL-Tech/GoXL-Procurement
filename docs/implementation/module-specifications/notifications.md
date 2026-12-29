# Module specification — `notifications` (platform: the Notification Center)

Owner: Savitri · Consumers today: `workflow` (approval alerts and the `approval` reminder
source), `payables` (the `bill_due` / `bill_overdue` reminder source), `vendors` (the
`vendor_doc_expiry` reminder source), `purchase_orders` (acknowledgement notice) and
`vendor_portal` (RFQ and purchase-order notices written in the vendor's own company). It
also consumes `negotiation`'s two events itself, through the relay (Phase 7) ·
Sources: screen 29 "Notification Center",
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

### Who already sends instant alerts (verified on `main`, 7 Dec 2026)

Separate from the reminder pipeline of Phase 3: these are sent the moment something
happens, inside the transaction that caused it.

| Module | Alerts it writes |
|---|---|
| `workflow` | a step becomes current → everyone who can act on it (the company's Super Admins when nobody holds the role); approved, rejected, sent back or withdrawn → the raiser |
| `purchase_orders` | the vendor acknowledged an order → the buyer (`po_acknowledged`) |
| `vendor_portal` | written **in the vendor's own company**, to its active users: a new RFQ, an RFQ closed, and a new purchase order to acknowledge |
| `notifications` itself | the two Negotiation alerts (25 Dec 2026, below): a round started → the invited vendors, in each vendor's own company; a shortlist proposed → the buying company's Engineering Head and Procurement Manager |

So the inbox is in real use, and vendor users do receive in-app alerts in their own
company. That is a different path from a `vendor` recipient of a buyer's **reminder**,
which still cannot be delivered (Phase 3, Part B).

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
by e-mail, SMS or WhatsApp. Both are **still true of automatic sending today**: Phase 3
added the pipeline and manual sending, but no scheduler runs and no provider is connected.
What has changed since is only that two modules now offer events when somebody asks (see
Phase 3).

| Area | What it does |
|---|---|
| Events watched | The prototype's ten reminder events, each on or off: overdue bill payment, bill due soon, RFQ quotation deadline, delivery due, approval pending, PO acknowledgement pending, bulk order validity, invoice mismatch, GST filing / ITC risk, low stock — and, since 11 Dec 2026, vendor certificate expiry (`vendor_doc_expiry`, founder decision V10), which behaves exactly like the other ten. |
| Channels | `inapp`, `email`, `sms`, `whatsapp`, each on or off. Only `inapp` delivers anything today (the Phase 1 inbox); the other three are stored as a preference and **send nothing**. `GET …/rules/options` says so per channel (`delivers`). |
| Lead times (days) | `bill`, `delivery`, `rfq`, `approval` — how many days ahead a reminder should start. 0–90. |
| Automatic reminders | `auto_scan` controls the two daily jobs: the vendor certificate reminder (Phase 8) and the company's own reminders (Phase 9). `options.automatic_reminders_run` is `true`. |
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
| `notification_rule_events` | one row per watched event (`org_id`, `event_type`, `enabled`) | `CHECK` on the eleven event types; a new event type needs no new column, table or data change — only a migration that widens this `CHECK` and the one on `notification_deliveries` (`not_0006`) |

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

All **eleven** event types are supported by the pipeline and covered by tests: the ten of
the prototype (`bill_overdue`, `bill_due`, `rfq_deadline`, `delivery`, `approval`, `po_ack`,
`bulk_expiry`, `invoice_issue`, `gst_risk`, `low_stock`) and `vendor_doc_expiry` ("Vendor
certificate expiry"), added on 11 Dec 2026 for founder decision V10. A new event type goes
at the **end** of the list in `rules.py`, so the order of the events a company has already
answered for never moves and its saved on / off rows are left exactly as they are.

**Four of the eleven now have a real source registered** (verified on `main`, 11 Dec 2026):

| Event type | Registered by | Where |
|---|---|---|
| `bill_due`, `bill_overdue` | `payables` | `register_source("payables", ("bill_due", "bill_overdue"), …)` in `payables/bills.py`. It reads its own unpaid bills plus whatever other modules have offered through `payables.public.register_bill_source` (today Service Orders' RA bills), applies the company's `bill` lead time, and sends to the Accounts / Finance and Procurement Manager roles. |
| `approval` | `workflow` | `register_source("workflow", ("approval",), …)` in `workflow/alerts.py`. A step still waiting after the company's `approval` lead time is offered to the people who can act on it, high priority once it has waited twice as long. |
| `vendor_doc_expiry` | `vendors` | `register_source("vendors", ("vendor_doc_expiry",), …)` in `vendors/expiry.py` (Aarya). Every current vendor document with an expiry date inside 30 days, or already expired (V10). The owning module decides the whole business rule and the Notification Center does not copy or second-guess any of it: the 30-day window, weekly until the last 7 days and then daily, high priority inside those 7 days, and the recipients — the managers the buyer company chose in `GET / PUT /vendors/alert-settings` (default: the Procurement Manager) or, in a vendor company's own scan, its `vendor_admin` and `vendor` roles. |

The other **seven return nothing**, because no module has registered a source for them yet
— the data behind several of them does now exist (see the table below). While that is so,
`GET …/events/summary` lists those seven in `event_types_without_a_source`, so the gap is
visible rather than hidden.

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

### Where each event type stands (verified on `main`, 7 Dec 2026)

Three things are deliberately told apart, because they are not the same thing:

* **Module built** — the module that owns the data exists and keeps it.
* **Source registered** — that module calls `register_source(...)`, so the event really
  appears in Upcoming Events.
* **Integration pending** — the data exists but nobody has written a source for it yet. The
  Notification Center cannot do this itself: it must not read another module's tables, so
  only the owning module can register the source.

| Event type | Module built? | Source registered? | What is still needed | Owner |
|---|---|---|---|---|
| `bill_overdue`, `bill_due` | yes — `payables` (bills, party ledger, payments, bank statements) | **yes** | nothing | Aarya |
| `approval` | yes — `workflow` (the approval engine) | **yes** | nothing. The earlier change request is **closed**: no public list of pending steps was needed, because the engine registers its own source and reads only its own tables. | Aarya |
| `vendor_doc_expiry` | yes — `vendors` (vendor documents with an expiry date, the 30-day scan and the company's alert settings, built 10 Dec 2026) | **yes** (11 Dec 2026) | nothing for a buyer company. The vendor-team half of V10 is **still pending**: the source produces the vendor's own reminder correctly, but no authorised path delivers it (see the row below). | Aarya (source) + Savitri (the event) |
| `rfq_deadline` | yes — `rfq` (RFQ Management, built 4 Dec 2026). An RFQ stores a `quotation_deadline`, so the data is there. | no | a source in `rfq` that offers RFQs whose deadline falls inside the company's `rfq` lead time, and a decision on who is reminded (the raiser, the Procurement Manager, the invited vendors) | Ayush |
| `po_ack` | yes — `purchase_orders`. An order carries `status` (`issued` / `acknowledged`), `acknowledged_at` and publishes `purchase_orders.po_acknowledged`, so an order waiting for acknowledgement is already known. | no | a source in `purchase_orders` that offers orders still `issued` after the lead time. Note the **instant** notice already works: `po_acknowledged` writes an in-app alert to the buyer, and `vendor_portal` writes "please acknowledge" into the vendor's own company when the order is issued. | Ayush |
| `invoice_issue` (invoice mismatch) | **partly** — `payables` GST Verification part 1 checks each invoice against GSTR-2B and marks `value_mismatch`, `not_in_gstr2b`, `gstin_cancelled` / `gstin_suspended`, `awaiting_gstr1`, `reconciled_manual` (BR-505). Invoices arrive from the modules that own them through `register_gst_invoice_source` (today Service Orders' RA bills and payables' own bills). | no | a source in `payables` that offers the invoices in a bad state, and agreement on which of those states is worth a reminder | Aarya |
| `gst_risk` (GST filing / ITC risk) | **partly** — same module: GSTR-2B upload and matching, ITC eligible against ITC at risk, and the payment hold a mismatch causes (BR-504, `payables.public.hold_reason`). "GST not paid by the vendor" (GSTR-3B) is **not** built: it needs a GST data provider, which is GST Verification part 2. | no | a source in `payables` over ITC at risk, and part 2 for anything that depends on GSTR-3B | Aarya |
| `low_stock` | yes — `inventory` (stores and sites, stock and movements, built 5 Dec 2026). Each stock item carries a `min_qty` and the overview already works out the shortfall. | no | a source in `inventory` over items at or below their minimum, and a decision on who is reminded (the store manager and in-charge, the Procurement Manager) | Aarya |
| `delivery` (delivery due) | **no** — delivery / goods receipt (GRN) is not built. `inventory.public.receive(...)` is the door waiting for it. | no | the Delivery & GRN module itself, then a source in it | Aarya |
| `bulk_expiry` (bulk order validity) | **no** — Bulk Orders & Call-offs is not built. `purchase_orders` already reports `call_off_id` as not available for exactly this reason. | no | the Bulk Orders module itself, then a source in it | Aarya |
| project names on an event | yes — `projects.public` exists (`get`, `visible`, `require_visible`) | n/a | a source that looks the name up. `payables` passes the project **id** as text today, and `workflow` passes none, so Upcoming Events shows no project name yet. | the owning module |
| vendor-facing **reminder** delivery | — | — | still open, and `vendor_doc_expiry` is the first event that needs it. Two separate gaps: (a) a `vendor` recipient of a **buyer's** reminder has no inbox inside the buyer's company, so it is recorded as `failed`, never as sent; (b) a reminder a vendor company's own scan produces for its own team (V10, second level) cannot be sent, because every Notification Center endpoint is buyer-only (`_buyer`, 403 for a vendor org) and there is no scheduler. Nothing founder-approved authorises a vendor-facing Rules tab or send endpoint, so none was built; `vendor_portal` separately **does** reach a vendor's team by writing instant alerts inside the vendor's own company, which is a different path and not a substitute for this decision. | Savitri + founder |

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
| Automatic mode | `automatic_mode` | `configured` is the company's `auto_scan` rule; `running` is the same since both daily jobs are scheduled (Phase 9), with a `note` saying when |

`not_delivered` reports the waiting and failed counts separately, for today and in total.
**A reminder that is waiting for a provider, or that failed, is never added to `sent_today`
or `total_sent`.** `channels` repeats what each channel really does, and
`event_types_without_a_source` names the event types that no module offers yet — seven of
the ten today, some of them because the module that owns the data has not registered a
source, not because the module is missing.

### Who may see it

Everybody in the buyer company may read the Sent Log and the dashboard: they are the
company's own history, and reading needs no `notifications.send`. Vendor organisations get
403. Forced RLS on `org_id` keeps one company's history and counters out of another's
answers, filters included.

### Business-module integrations (corrected 7 Dec 2026)

The counters are honest about whatever is really registered. They are no longer zero by
construction: a company with overdue bills or a waiting approval step now has real events
to count, because `payables` and `workflow` register sources.
`event_types_without_a_source` lists the remaining **seven** (`rfq_deadline`, `delivery`,
`po_ack`, `bulk_expiry`, `invoice_issue`, `gst_risk`, `low_stock`), so the tile strip shows
what is covered and what is not.

Most of those seven are no longer waiting for a module: RFQs, purchase orders, inventory
and GST Verification part 1 are built and hold the data. What is missing is the source
registration in each owning module, which only that module can write. Delivery / GRN and
Bulk Orders & Call-offs are the two that still have no module at all. See the table in
Phase 3.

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

## Phase 6 — the eleventh event: vendor certificate expiry (11 Dec 2026)

Founder decision **V10** (10 Dec 2026): a vendor's certificate — GST certificate, PAN card,
ISO and any other document with an expiry date — is reminded about one month before it
expires, at two levels. The Vendors module (Aarya) built the whole of the detection on
10 Dec 2026 and asked the Notification Center to list the event; until it did,
`vendors/expiry.py` caught the `ValueError` from `register_source` and simply did not
register, so nothing was sent while both of its own lists worked.

**What this module added, and nothing more:**

| Change | What it is |
|---|---|
| The event | `vendor_doc_expiry` → "Vendor certificate expiry" in `rules.EVENTS`, at the end of the list, so the ten before it keep their order. |
| Migration `not_0006` | Widens the two `CHECK` constraints that name the event types — `ck_notification_rule_events_type` and `ck_notification_deliveries_kind` — from ten values to eleven. Nothing else: no column, index, policy or grant, and **no row is read, written or deleted**. The ten events a company has already saved keep their rows and their on / off value. The downgrade puts the ten-value list back and deliberately **fails** if a company has already saved the new event or a reminder for it has been logged, rather than quietly dropping a company's setting or its history. |

Everything else was already general: Aarya's source now registers, and from that moment the
event behaves exactly like the other ten — it is offered in the Rules tab, it can be
switched off per company, it appears in Upcoming Events and in the `by_kind` summary, it is
sent by `POST /notifications/events/send` to the in-app inbox (e-mail stays
`pending_provider`), it is written to the Sent Log with its label and can be filtered by
`kind=vendor_doc_expiry`, and it obeys the once-a-day rule on the Indian business day.

**The business rule stays in the Vendors module.** The 30-day window, "weekly until the
last seven days, then daily", high priority inside those seven days, and who is alerted
(the roles and people the company picks in `GET / PUT /vendors/alert-settings`, default the
Procurement Manager) are read from Aarya's source and are neither copied nor overridden
here.

**What still does not work — the vendor-team half of V10.** V10 asks for the reminder to
reach the vendor's own team as well, inside the vendor's own account. The source produces
that reminder correctly (its own documents only, addressed to its `vendor_admin` and
`vendor` roles) and
`backend/tests/test_notification_vendor_expiry.py` proves it at the service level. It
cannot be **delivered**, for two reasons, and neither is fixed by this change:

* every Notification Center endpoint is buyer-only (`_buyer` → 403 for a vendor
  organisation), and no founder decision authorises a vendor-facing Rules tab or send
  endpoint — so none was built, rather than opening buyer-shaped screens to vendor
  accounts;
* there is still no scheduler, so nothing scans a company on its own; a person presses
  send, and only a buyer user can.

No message is claimed as sent on that path: with no delivery there is simply no row in the
Sent Log for it. The decision needed is recorded in the Phase 3 table
("vendor-facing **reminder** delivery") and in "Not built yet".

## Phase 7 — the two Negotiation alerts (25 Dec 2026)

Negotiation publishes `negotiation.round_started` and `negotiation.shortlist_proposed`.
Both are consumed here, through `relay.public.on`, and turned into instant in-app alerts.
This module reads none of Negotiation's tables and never imports it.

| Event | Who is told | What they are told |
|---|---|---|
| `negotiation.round_started` v1 | every vendor **invited to that round**, in the vendor's own company, to its **active** users | the RFQ number, the round number and kind, that a revised rate is asked for, and the deadline. Links to `/negotiations/me/requests`, the vendor's own list of requests — there is no per-round vendor screen to link to. |
| `negotiation.shortlist_proposed` v1, **only** while `awaiting_approval` is true | the buying company's **Engineering Head** and **Procurement Manager**, active holders only | that the shortlist on that RFQ is waiting for the Engineering and Procurement approvals before a round can start. Links to the negotiation. |

**What a vendor is never told.** No rate, no internal target note, no other vendor's name,
id, rate or rank. The alert carries only what that vendor already knows from its own
screen, and a test pins each of those words out of the title and body (BR-311).

**Proof, not the payload's word.** The event names the invited vendors, but a payload is
the publisher's data, never proof. An alert is written for a vendor only when that
vendor's **own** context shows the round — Negotiation's `vendor_requests`, under its own
row-level security. A forged or stale extra vendor id in a payload therefore reaches
nobody, which a test pins.

That proof needs a function this module may not import: `notifications` is platform and
`negotiation` is optional, so neither may import the other (ADR-0013, boundary rule 2).
The composition root joins them — `wire_negotiation_alerts` in `app/main.py` registers
Negotiation's reader into `notifications/ports.py`, the same port pattern as Project Teams
and its stores. **With nothing registered, nothing is sent**: the absence of proof is never
read as permission.

| Rule | How it is kept |
|---|---|
| Company isolation | a vendor's alert is written in the vendor's own company and the buying company's context is put back afterwards; the buyer gets no copy, and no other company is touched |
| Retry-safe | each alert has a stable dedupe key (`negotiation_round_started:{round_id}`, `negotiation_shortlist_proposed:{negotiation_id}`), so a replayed delivery alerts nobody twice. A second round is a new key, so it is news again. |
| Transactional | the alerts are written in the transaction the relay shares with the delivery record: if anything raises, both roll back and the event is retried |
| Only real recipients | the recipients come from `identity.public.tenant_users` (active only) and `access.public.role_holders`; a vendor with no active user, or a company where nobody holds either role, is simply not alerted and nothing is invented |
| Licence | the relay re-checks `negotiation.core` against the company at delivery time |

`relay` is declared in this module's manifest `depends_on` as a result; it does not depend
on this module, so there is no cycle.

`backend/tests/test_negotiation_alerts.py` — 16 tests: both invited vendors told, with the
deadline and nothing confidential; a vendor the payload names but the round never invited
told nothing; replays alerting nobody twice; a second round being its own alert; a vendor
with no active user; nothing registered meaning nothing sent; the two approvers told; no
one else in the company told; `awaiting_approval` false alerting nobody; a disabled
approver skipped while the active one is told; no alert reaching another company; the
vendor's alert living in its own company; the vendor reading and marking it read through
its own inbox while another vendor gets 404; and the vendor's own negotiation screen
working exactly as before.

## Phase 8 — automatic vendor certificate-expiry reminders (26 Dec 2026)

Founder decision V10's second level: a vendor's own team is reminded, in its own Vendor
Portal inbox, that one of its certificates is about to expire. Until now the source
produced those reminders and nothing could deliver them — that gap is closed here.

**The Vendors module still decides everything about *what* and *when*.** The 30-day
window, weekly until the last seven days and daily after that, the high priority inside
those seven days, and the Indian business day are all Aarya's, read through the ordinary
scan. Nothing about expiry detection is repeated or second-guessed in this module.

### The job

`notifications.vendor_doc_expiry`, registered with `jobs.public.job` under the
**`vendors.management`** capability, which the job runner re-checks against the company
before the handler is entered and never takes from the payload. The payload is not read at
all.

**It runs for a buying company**, not for a vendor. Only a buyer organisation holds
entitlements (`entitlements.service`: "only buyer organisations hold entitlements"), so
`run_job` can never admit a vendor organisation. The handler therefore visits each vendor
the company works with in turn: into the vendor's own tenant context, run the Notification
Center's ordinary `events.collect` for `vendor_doc_expiry` there, write the alerts to that
vendor's own team, and put the buying company's context back — in a `finally`, so a
failure never leaves the wrong company in context.

The list of vendors comes from a port, because `notifications` is platform and `vendors`
is optional and neither may import the other (ADR-0013, boundary rule 2):
`wire_vendor_expiry_reminders` in `app/main.py` registers `vendors.public.party_refs`,
which is that company's vendors at **any** relationship status, read under its own
row-level security. No status rule is copied here. With nothing registered — Vendors not
installed — the job does nothing at all rather than guessing at a vendor.

`jobs` is declared in this module's manifest `depends_on` as a result; it does not depend
on this module, so there is no cycle.

### Who is told, and who is not

| | |
|---|---|
| Told | the **active** users of that vendor company holding `vendor_admin` or `vendor` — the two roles Aarya's source names — resolved through `access.public.role_holders` and `identity.public.tenant_users` |
| Not told | another vendor (each scan is one vendor's own context and its own documents), the buying company (no copy is written there), a disabled user, and anybody at all where no active user holds either role |
| Unchanged | the buying company's own reminders. The job sends only the vendor's half; the company's managers are still reminded by a person pressing **Send** in the Notification Center, exactly as before. |

The alert is an ordinary in-app notification in the vendor's inbox: the vendor reads and
marks it read through its own endpoints, and no buyer-only reminder endpoint was opened to
a vendor account.

**Duplication.** The dedupe key is Aarya's own event key, which already carries the
document and the Indian business day, so the same reminder reaches a person once however
often the job runs — including when several buying companies work with the same vendor and
each runs its own job, and when a failed job is retried.

**The Sent Log is untouched.** `notification_deliveries` is the buying company's record of
what **it** sent; these alerts are not that, so the job writes no row there and the log
keeps exactly the meaning it had. Each run that alerted anybody writes one
`notifications.vendor_expiry_reminded` entry to the company's history instead.

### It runs every day by itself

Scheduled on 29 Dec 2026 with the suite's scheduler (`docs/implementation/scheduler.md`):
**daily at 09:00 India time**, `each_company`, so once per active buying company that has
the `vendors.management` licence. The deployment must run `python -m app.cli run-scheduler`
(cron every five minutes, or `--loop`); without that command nothing happens.

* **`auto_scan`** — a company that switched *Automatic reminders* off in its Rules is left
  out. A vendor that also works with another company is still reminded through that one.
* **Wiring** — the command is its own process and never calls `create_app`, so it calls
  `main.wire_modules` itself. Without it the vendor list is missing and the job would
  report success while telling nobody; a test pins this.

The company's **own** reminders have their own job (Phase 9).

`backend/tests/test_vendor_expiry_job.py` — 23 tests: a certificate 30 days out reaching
the team; the weekly and daily rhythm left to her source (a document in the window but not
due today is not sent); high priority and `action` inside the last seven days; an expired
certificate still chased; a document with no expiry date never chased; the whole team
told; another vendor of the same company told nothing; another company's vendor told
nothing; a disabled user not alerted; no alert written in the buying company; running the
job three times alerting nobody twice; a retry after a failure not duplicating; the job
refused for a company without the licence and for an unknown company; nothing sent where
Vendors is not installed; the buying company's own reminders and Sent Log unchanged and
its manual send still working; no delivery row written; the run recorded in the company's
history; the vendor reading and marking it read while the buyer gets 404; every buyer-only
reminder endpoint still answering 403 to a vendor; the daily schedule; the scheduler
command reaching the vendor from an unwired process; and `auto_scan` off respected.

## Phase 9 — a company's own automatic reminders (29 Dec 2026)

`company_reminders.remind_company(db, org_id)` does for one company what pressing **Send**
does, with nobody pressing it. It is written as a **company task** for the suite's
scheduler (`jobs.public.company_task`, `docs/implementation/scheduler.md`).

**Scheduled daily at 09:00 India time** (approved 29 Dec 2026), as
`notifications.company_reminders`. The deployment must run `python -m app.cli
run-scheduler`; without that command nothing happens.

`automatic_reminders_run` is `true`, and `automatic_mode.running` follows the company's
`auto_scan`. They say what is scheduled: the application cannot see whether the server
runs the command (`python -m app.cli scheduler-status` shows the last run).

| Rule | How |
|---|---|
| `auto_scan` off | nothing is read and nothing is sent |
| Event types, channels, lead times | the company's own rules, through the same `events.collect` |
| Right company | runs in that company's tenant context; an inactive company, or an id from another context, is left alone |
| Licence | only sources of modules the company is licensed for are asked (`payables` and `vendors` rely on their screens for this check, and an automatic run has no screen). Manual sending is unchanged. |
| Who sent it | `SystemPrincipal`: no user id, no permissions. `requested_by` is empty in the Sent Log; the `notifications.reminders_sent` history entry has no actor and says `"automatic": true`. A run with nothing new to do writes no entry. |
| Once a day, three attempts | the same delivery rows as manual sending, so the two never repeat each other |
| Same moment | if a person presses Send while the run is going, the second writer counts the reminder as skipped instead of failing on the unique key |
| Channels | in-app delivers; e-mail, SMS and WhatsApp stay `pending_provider` |

`backend/tests/test_company_reminders.py` covers each row, and runs the task through the
real scheduler.

`auto_scan` is **on** by default, so a company that never saved its rules is included (B-3).

## Not built yet (next phases)

| Gap | Note |
|---|---|
| The remaining seven event sources | Three modules now register sources — `payables` (`bill_due`, `bill_overdue`), `workflow` (`approval`) and `vendors` (`vendor_doc_expiry`). The other seven event types find nothing until the module that owns the data registers one: `rfq_deadline`, `po_ack`, `invoice_issue`, `gst_risk` and `low_stock` need only the registration (the data is built), while `delivery` and `bulk_expiry` need the Delivery / GRN and Bulk Orders modules first. See the table in Phase 3. Not this module's work: it must not read another module's tables. |
| Reminding a vendor's own team | **Delivered since 26 Dec 2026** by the job in Phase 8, into the vendor's own inbox, daily at 09:00 IST through the scheduler. A vendor-facing reminder *screen* is still not built and still needs a founder decision. |
| Project names in Upcoming Events | `projects.public` exists, but no source looks the name up: `payables` passes the project id as text and `workflow` passes none. |
| Automatic scanning | **Runs since 29 Dec 2026** (Phase 9), daily at 09:00 IST, where the server runs the scheduler. |
| Email, SMS and WhatsApp delivery | In-app only. The channel choice is stored and every attempt is logged as `pending_provider`; nothing is sent. `app.integrations.messaging` exists but has **only a simulated adapter** (no real provider is implemented, decision D07; a simulated provider is refused at production start-up) and no WhatsApp port at all, and the Notification Center does not use it yet. Sending out is planned through it and the `jobs` module (`docs/architecture/database-architecture.md`). |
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

`backend/tests/test_notification_vendor_expiry.py` — 13 tests (Phase 6): the event listed
with its label and last in the order, Aarya's source really registering and no longer
reported as missing, her 30 days untouched, both database constraints accepting the new
event while still refusing an unknown one, the ten saved events keeping their setting when
the eleventh is saved, an expiring certificate reaching the managers the company chose
(title, priority, due date, recipients, key, the `by_kind` summary, the in-app inbox, the
Sent Log with its label, the Indian business day and no second send on the same day), an
already expired certificate, a company that switches the event off, sending needing
`notifications.send`, a vendor account refused on every Notification Center route while its
own inbox still works, one company never seeing another's vendor certificates, and the
vendor-team reminder shaped correctly at the service level.

`backend/tests/test_notification_events.py` — 29 tests (Phase 3): every event type
listed with every detail, counts by type and priority, ordering, an event type switched off,
channels following the rules, the lead times reaching a source, a source that misbehaves,
invalid events refused, in-app delivery really arriving, e-mail / SMS / WhatsApp never
claimed as delivered, role reminders reaching every holder, vendor reminders not claimed,
no second send the same day, sending only chosen reminders, failure recorded and retried
three times then stopped, the history-log entry, who may send, and isolation between
companies (log, inbox and raw SQL).

`backend/tests/test_notification_rules.py` — 28 tests (Phase 2): defaults, every event
type offered, only in-app delivering, reading by any member, saving part of the rules, the history
log entry, the module interface, every validation refusal, the database check constraints,
who may change the rules (Super Admin yes, ordinary member and Procurement Manager no,
vendor 403), and isolation between two companies for both tables.

`backend/tests/test_notifications.py` — 19 tests (Phase 1): the inbox and paging, the badge, marking
one and all read, 404 for another person's alert, a person cannot see or mark another
person's alerts, one company cannot see another's, a module cannot alert a user of another
company, raw SQL cannot plant a row across companies, the words of a sent alert cannot be
changed and alerts cannot be deleted, vendor users have their own inbox, repeat-safe
sending, and refusal of bad input from a sending module.
