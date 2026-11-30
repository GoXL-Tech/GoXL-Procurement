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

## Not built yet (next phases)

| Gap | Note |
|---|---|
| Scanning procurement data | No job looks at bills, RFQs, deliveries, approvals, POs, bulk orders, invoices, GST or stock, so no reminder is created from the rules yet. This is the next phase. |
| Email, SMS and WhatsApp delivery | Phase 1 and 2 are in-app only; the channel choice is stored but nothing is sent. Sending out goes through `app.integrations.messaging` and the `jobs` module, with a `notification_deliveries` table (`docs/architecture/database-architecture.md`). |
| Per-person preferences | `notification_preferences` (screen 68, Notification Configuration): which alerts a person wants, and by which channel. Phase 2 settings are company-wide. |
| Listening to events instead of direct calls | Modules publish events (e.g. `workflow.approval_step_pending.v1`, `projects.members_changed.v1`); a subscriber would turn those into alerts so senders need no notification code at all. Phase 1 uses the direct call, which is simpler and already repeat-safe. |
| Recipient groups by role or scope | Today the caller passes user ids (`notify_many`). Resolving "every Purchase Manager of project X" belongs with `access` scopes. |

## Tests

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
