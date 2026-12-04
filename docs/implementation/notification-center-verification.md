# Notification Center — backend verification against the prototype

Status: checked 30 Nov 2026 against `main` (Phases 1–4 merged: PRs #30, #31, #32, #34) and
the prototype's Notification Center screen (`frontend/prototype/`, screen 29: the
**Upcoming events**, **Sent log** and **Rules** tabs, and the four counters above them).
Owner: Savitri. Back end only; the front end is not connected yet.

**The honest summary.** Every button, field and counter the screen needs has a back-end
answer, with permissions and company isolation enforced and tested. What the screen would
*show* today is nevertheless empty, because the modules that own bills, RFQs, purchase
orders, deliveries, bulk orders, invoices, GST and stock do not exist yet, so nothing can be
found to remind anybody about. An API existing is not the same as the feature working
end to end, and this report keeps the two apart.

## 1. Comparison with the prototype

Legend: **Full** = built and tested · **Partial** = built, with a named limit ·
**Missing** = not built · **Blocked** = waiting for another module ·
**Decision** = waiting for a business decision.

### Upcoming events tab

| What the screen needs | State | Notes |
|---|---|---|
| The list of events needing a reminder | **Full** | `GET /notifications/events`; highest priority first, then earliest due date |
| All ten event types | **Full** (pipeline) / **Blocked** (data) | the ten types are supported, validated and tested end to end with a test source; **no real source is registered**, so a live system lists nothing — see §2 |
| Event title and message | **Full** | |
| Recipient details | **Partial** | the kind (person / role / vendor), the id and the name the sending module gives. A role's **display label** ("Accounts / Finance") is not resolved — see §2 |
| Priority | **Full** | `high` / `medium` / `low` |
| Due date | **Full** | |
| Channels per event | **Full** | what the module suggests, kept to what the company switched on |
| Project and reference | **Full** | |
| "Send" on one event | **Full** | `POST /notifications/events/send` with `keys` |
| "Send all reminders" | **Full** | the same call with an empty body |
| "Run AI scan now" | **Partial** | the list is recomputed live on every read, which is what the button does. There is no AI drafting of the text: the sending module supplies the words |

### Rules tab

| What the screen needs | State | Notes |
|---|---|---|
| Ten event switches | **Full** | |
| Four channel switches | **Full** | stored; only in-app delivers — §3 |
| Four lead times (bill, delivery, RFQ, approval) | **Full** | 0–90 days |
| Automatic reminders switch | **Full** (stored) / **Missing** (effect) | remembered; nothing runs. The API says so plainly (`running: false`) |
| "Super Admin can change / view only" | **Full** | `notifications.setup`; everyone may read |
| Saving | **Full** | part-changes allowed; every change in the history log |

### Sent log tab

| What the screen needs | State | Notes |
|---|---|---|
| Date and time | **Full** | |
| Event type and title | **Full** | with the label the screen shows |
| Recipient | **Full** | |
| Channels | **Full** | one row per channel |
| Message | **Full** | stored since Phase 4 |
| Delivery status | **Full** | `sent` / `pending_provider` / `failed`, plus `delivered` as a plain true/false |
| Failure reason | **Full** | `failure_reason`, and `waiting_reason` when a channel has no provider |
| Paging and filters | **Full** | status, event type, channel, recipient kind, reference, date range, keyset pages |

### The four counters

| Counter | State | Notes |
|---|---|---|
| Events needing a reminder (+ high priority) | **Full** | reads 0 on a live system until an event source exists |
| Sent today | **Full** | only `sent` counts; the day is the Indian day — see §3 |
| Total sent | **Full** | only `sent` counts |
| Automatic mode | **Full** | reported as two separate things: `configured` (the company's setting) and `running` (always false today) |

### Inbox, security and safety

| Area | State | Notes |
|---|---|---|
| In-app inbox, unread badge, mark one / all read | **Full** | Phase 1; buyer and vendor users alike |
| Only my own notifications | **Full** | database policy on company **and** recipient; raw SQL cannot cross it |
| Company isolation everywhere | **Full** | forced RLS on all four tables; tested through APIs, filters and raw SQL |
| Who may change rules / send | **Full** | `notifications.setup`, `notifications.send`; a Super Admin holds both, nobody else by default |
| Vendor organisations locked out of buyer screens | **Full** | 403 on rules, events, sending, log, dashboard |
| Duplicate prevention | **Full** | one reminder per recipient, channel and business day |
| Failures and retries | **Full** | reason recorded, retried in place, stopped after three attempts |
| Error handling | **Full** | 401 unsigned, 403 unauthorised, 404 for somebody else's notification, 422 for bad input with a readable message |
| Real e-mail / SMS / WhatsApp | **Missing** by design | no provider connected; nothing is ever reported as delivered on those channels |
| Automatic scanning | **Missing** by design | no scheduler in any phase |

## 2. What the Notification Center still needs from other modules

Our side is ready in every case: a module registers one function and its reminders appear.
Nothing below requires a change to our code.

| # | Needed from | Owner | Public interface we need | Input we would pass | Output we expect | Our side ready? |
|---|---|---|---|---|---|---|
| D-1 | `workflow` (approval engine) | **Aarya** | a public list of pending approval steps, e.g. `pending_steps(db, *, older_than_days)` | the company's `approval` lead time | per step: request id, title, amount, the role or people who must act, how long it has waited, project | **Yes** — a change request; the engine's inbox is private today and we must not read its tables |
| D-2 | `payables` / bills | Aarya | overdue and due-soon bills | `bill` lead time | bill reference, vendor, amount, due date, days overdue, project | Yes |
| D-3 | `invoices` / GST | Aarya | three-way-match failures; vendors whose GST is not filed | — | invoice reference, the problem, the money at risk, vendor | Yes |
| D-4 | `inventory` | Aarya | items below minimum stock | — | item, store, on hand, minimum, project | Yes |
| D-5 | `bulk_orders` | Aarya | call-off orders near their validity date | — | order reference, unreleased quantity, valid until | Yes |
| D-6 | `rfq` | **Ayush** | open RFQs whose deadline is near, and who has not quoted | `rfq` lead time | RFQ id, item, deadline, the invited vendors still missing | Yes |
| D-7 | `purchase_orders` + delivery / GRN | Ayush + Aarya | deliveries due or late, and POs not acknowledged | `delivery` lead time | PO number, vendor, due date, site, acknowledged or not | Yes |
| D-8 | `projects` | Ayush | project names for a project id | project id | code and name | Yes — an event carries the project as text meanwhile |
| D-9 | `access` | shared | a role's display label (e.g. `accounts_finance` → "Accounts / Finance") | role code | label | Yes — `role_holders` already resolves the **people**; only the label for the screen is missing, and the front end can map codes itself |
| D-10 | e-mail / SMS / WhatsApp provider | founder decision D07 | a sender behind our existing channel port | recipient and message | delivered or not, with the provider's own answer | Yes — one class added to `CHANNEL_PORTS`, nothing else changes |

Until D-1…D-7 exist, "events needing a reminder" is genuinely 0 and
`event_types_without_a_source` in the summary lists all ten event types.

## 3. Business decisions

| # | Decision | State |
|---|---|---|
| **B-12** | **Which day is "today"?** | **Decided and fixed in Phase 5: the Indian day (Asia/Kolkata).** The suite's history log already uses that timezone, so the Notification Center now uses the same one, in one place (`notifications/clock.py`). A company-by-company timezone was considered and **not** built: no company setting for it exists, the product is Indian, and the right home would be `organisation_settings` (a change request to its owner), not a second timezone of ours |
| B-13 | Does "Sent today" count **reminders** or **people**? Today it counts one row per reminder, recipient and channel, so a reminder to a role of three people counts once | **Open** — the prototype counts one per person. Say which you want; it is a small change either way |
| B-1 | Lead times limited to 0–90 days | Open (Phase 2) |
| B-2 | At least one channel must stay on | Open (Phase 2) |
| B-3 | `auto_scan` defaults to on while nothing runs | Open (Phase 2) |
| B-4 | Only a Super Admin may change the rules | Open (Phase 2) |
| B-5 | Rules are company-wide, not per project or person | Open (Phase 2) |
| B-6 | An event never answered for counts as on | Open (Phase 2) |
| B-7 | If every suggested channel is off, in-app is still used | Open (Phase 3) |
| B-8 | One send per recipient, channel and day | Open (Phase 3) |
| B-9 | Three attempts, then stop | Open (Phase 3) |
| B-10 | A role reminder counts as delivered if one holder got it | Open (Phase 3) |
| B-11 | Sending is its own right, Super Admin only by default | Open (Phase 3) |

## 4. Bugs found and fixed in Phase 5

| # | Bug | Why it mattered | Fix |
|---|---|---|---|
| 1 | **Two different clocks for one question.** The delivery row was stamped with the day the *application container* was on (UTC), but the counters compared it against the *database server's* own `current_date` | On any deployment where the database session is not UTC — setting it to Asia/Kolkata is the obvious thing to do — "Sent today" silently missed or double-counted rows for part of every day. Both are UTC in the test container, so no existing test noticed | one business day, worked out by the application and passed to the query as a value (`notifications/clock.py`) |
| 2 | **The day was the UTC day, not the Indian day** | Between midnight and 05:30 IST, reminders counted towards the previous day; and a reminder sent at 23:00 IST and again at 01:00 IST fell on two different UTC dates, so the once-a-day rule **let the same reminder go out twice inside one Indian day** | the business day is Asia/Kolkata everywhere: the delivery stamp, the once-a-day rule, the in-app duplicate key, the scan day given to event sources, and the counters |
| 3 | The `sent_on` column default was `current_date`, which could disagree with what the application writes | a row inserted without an explicit day (a future job, a repair script) would land on the wrong day | migration `not_0005` sets the default to the Indian day; existing rows are untouched |
| 4 | The dashboard did not say which day its counts meant | a reader could not tell whether "today" was theirs | the dashboard now returns `day: {date, timezone}` |

Ten tests were added (`backend/tests/test_notification_day.py`), including one that fails if
the counters ever go back to the database's own clock (checked: it does fail against the old
code).

**Checked and found correct, no change needed:** the ten event types and their validation;
priority ordering; rule filtering of events and channels; manual send and send-all; the
three delivery outcomes; duplicate prevention; retry and the three-attempt stop; every
permission guard; the four tables' row-level security; 401 / 403 / 404 / 422 handling; the
`not_0001`–`not_0004` migrations and their data compatibility.

## 5. Is the back end ready for integration?

**Yes, for everything that does not need another module.** A front-end developer can wire up
the inbox, the Rules tab, the Sent Log, the counters and the send buttons today; they will
work, with real permissions and real isolation. The Upcoming Events list will be empty until
D-1…D-7 arrive, and e-mail, SMS and WhatsApp will stay honest about not being connected
until D-10.

**Before production:** at least one event source (D-1 is the most valuable), a real provider
for the outside channels, a scheduler for automatic reminders (deliberately not built), the
per-person Notification Configuration screen (68), and sign-off on the open business rules,
B-13 first because it changes a number people will read.
