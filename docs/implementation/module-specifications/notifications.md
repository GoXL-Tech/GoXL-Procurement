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

## Not in Phase 1 (next)

| Gap | Note |
|---|---|
| Email and SMS delivery | Phase 1 is in-app only. Sending out goes through `app.integrations.messaging` and the `jobs` module, with a `notification_deliveries` table (`docs/architecture/database-architecture.md`). |
| Per-person preferences | `notification_preferences` (screen 68, Notification Configuration): which alerts a person wants, and by which channel. |
| Listening to events instead of direct calls | Modules publish events (e.g. `workflow.approval_step_pending.v1`, `projects.members_changed.v1`); a subscriber would turn those into alerts so senders need no notification code at all. Phase 1 uses the direct call, which is simpler and already repeat-safe. |
| Recipient groups by role or scope | Today the caller passes user ids (`notify_many`). Resolving "every Purchase Manager of project X" belongs with `access` scopes. |

## Tests

`backend/tests/test_notifications.py` — 19 tests: the inbox and paging, the badge, marking
one and all read, 404 for another person's alert, a person cannot see or mark another
person's alerts, one company cannot see another's, a module cannot alert a user of another
company, raw SQL cannot plant a row across companies, the words of a sent alert cannot be
changed and alerts cannot be deleted, vendor users have their own inbox, repeat-safe
sending, and refusal of bad input from a sending module.
