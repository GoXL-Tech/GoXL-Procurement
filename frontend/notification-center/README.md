# Notification Center — on the real API

One screen of the suite, talking to the real back end instead of to demo data. Two tabs:

* **My alerts** — the signed-in person's **alert inbox** and the **unread badge** (phase 1);
* **Upcoming events** — what needs a reminder now, and sending it (phase 3);
* **Sent log** — what really went out, with the dashboard counters (phase 4);
* **Reminder rules** — the **company's** reminder settings (phase 2).

It is deliberately small — one HTML file, one stylesheet, one script, no build step, no
framework, no dependencies. The suite has no front-end application yet (see **The blocker**
below), and this is not an attempt to start one; it is the smallest honest thing that can
show real notifications in a browser.

The prototype at `../prototype/meridian-procurement-suite.html` is **not touched**. It
stays the reference for the whole suite, demo data and all.

## What it does

| Part of the screen | Back-end call |
|---|---|
| The list of alerts, newest first | `GET /api/v1/notifications?limit=20` |
| "Load more" | the same, with the `before` / `before_id` cursor the reply returned |
| "Unread only" | the same, with `unread_only=true` |
| The unread badge on the bell, and the two counters | `GET /api/v1/notifications/summary` |
| "Mark read" on one alert | `POST /api/v1/notifications/{id}/read` |
| "Mark all read" | `POST /api/v1/notifications/read-all` |
| Sign in / sign out, and knowing whether anybody is signed in | `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/session` |

### Reminder rules (phase 2)

| Part of the tab | Back-end call |
|---|---|
| The settings in force, and whether they were ever saved | `GET /api/v1/notifications/rules` |
| What may be offered: the event types and their labels, the channels and which of them delivers, the lead times, the 0–90 day limit, whether scanning runs | `GET /api/v1/notifications/rules/options` |
| "Save rules" | `PUT /api/v1/notifications/rules` |

Every event type the back end supports is listed with the back end's own label — eleven
today, including **Vendor certificate expiry** — so an event added later appears here with
no change to this page. Channels say per channel whether they deliver anything today; the
three that do not are marked "stored only — nothing is sent", and this page implements no
messaging provider. Lead times are the four the back end keeps, held to its 0–90 day limit
in the form as well as by the back end. The automatic-scanning box shows the stored
preference and says when due reminders go out; nothing here starts a scheduler.

**Only what changed is sent.** The form is compared field by field with what
`GET /rules` returned, and the `PUT` carries only the parts that really differ, so saving
one lead time cannot quietly write back ten event settings a colleague changed meanwhile.
The reply is then treated as the new truth, not the typed values.

**Who may save.** Every buyer user may read the rules; saving needs `notifications.setup`,
which a Super Admin holds. No endpoint tells this page which permissions the signed-in
person has, so the form is offered and a **403** from the save is believed: the change is
rolled back, the panel turns read-only, and it says why. The back end refuses either way —
the page never decides this.

Loading, empty and error states are all distinct, and **no alert on this page is invented**:
if the back end cannot be reached, or answers with an error, the page says so and shows
nothing. There is no local store and no demo mode.

## How to run it

Two terminals, from the repository root.

```bash
cd backend && make db && make migrate sync && make run
```

```bash
python3 frontend/notification-center/serve.py
```

Then open **http://127.0.0.1:5173** and sign in as a real user of a company on that back
end. `serve.py --api http://127.0.0.1:9000 --port 8080` points it somewhere else.

To see anything in the inbox there must be alerts for that person. Nothing in this folder
can create one: an alert is only ever written by another back-end module through
`notifications.public.notify(...)`, and there is no endpoint that makes one (by design —
see the module specification). So either use an account that has been alerted by real
activity, or write a few from a Python shell against your local database.

### Upcoming events and sending (phase 3)

| Part of the tab | Back-end call |
|---|---|
| What needs a reminder now, with its type, priority, due date, project, recipients and channels | `GET /api/v1/notifications/events` (with `kind` when a type is chosen) |
| The counters, and the event types no module supplies yet | `GET /api/v1/notifications/events/summary` |
| Which channels really deliver | `GET /api/v1/notifications/channels` |
| "Send all" and "Send selected" | `POST /api/v1/notifications/events/send` |

The back end works this list out when asked, from each owning module's own data. Nothing
is stored here and nothing is carried over between visits, so the list is **read again
after every send** rather than patched in place — what is still outstanding is the back
end's to say.

**The result panel shows exactly the numbers the back end returned** — sent, waiting for a
provider, failed, already sent today, attempts exhausted — under its own names, together
with its own note. Nothing is inferred, rounded or assumed: if the back end reports two
failures, the panel says two failures.

**Sending twice does nothing twice.** The back end keeps one delivery per company, event,
recipient, channel and day, so asking again on the same day is reported as "already sent
today". The buttons are also disabled while a send is in flight, so a double click cannot
start a second one.

**Who may send.** Reading is open to any buyer user; sending needs `notifications.send`.
As with the rules, no endpoint says who holds it, so a **403** is believed: the buttons and
the tick boxes are disabled, nothing is claimed to have been sent, and the reason is shown.

Only **in-app** reminders really arrive. E-mail, SMS and WhatsApp are marked "no provider"
on each event and in the strip above the list, and a reminder on those channels is recorded
by the back end as waiting for a provider — never as sent.

### Sent log and the counters (phase 4)

| Part of the tab | Back-end call |
|---|---|
| The delivery history: title and event type, recipient, channel, date and time, status, the reason it failed or is waiting, and the attempt count | `GET /api/v1/notifications/deliveries` |
| The filters: status, event type, channel, recipient kind, reference, date from and to | the same call's query parameters |
| "Load more" | the same, with the `before` / `before_id` cursor the reply returned |
| The six counters at the top | `GET /api/v1/notifications/dashboard` |

**The three outcomes are kept apart everywhere**, because they are not the same thing:

| Shown as | Means |
|---|---|
| **Sent** | it really went out — today that means the in-app inbox |
| **Waiting for a provider** | the company wants that channel but none is connected, so **nothing was sent**. It is never shown or counted as delivered. |
| **Failed** | it was tried and did not work; the reason is shown |

"Sent today" and the day beside it come from the back end's own **business day**
(`Asia/Kolkata`), not from the browser's clock — the counter and the label always agree.
"Automatic mode" follows the company's *Automatic reminders* rule, with the back end's own
note saying when due reminders go out. It shows what is scheduled, not whether the server
is running the scheduler.

Pages are 25 rows. Filters are sent only when chosen — an empty box is not a filter — and
a filter the back end refuses (**422**, such as a date range the wrong way round) is
reported with its reason **while the filter controls stay on screen**, because those are
exactly what has to be corrected.

Sending reminders on the Upcoming events tab writes to this log and moves these counters,
so the log is read again after a send rather than left showing what was true before.

## Authentication, and why `serve.py` exists

Sign-in gives the browser an **HttpOnly session cookie**, and the back end requires the
header `X-Goxl-Csrf: 1` on any cookie-authenticated write. The API has no CORS settings,
so the page has to be served from the **same origin** as the API
(`docs/implementation/frontend-backend-fit.md`, "Same site").

The back end serves no static files, and this work must not change the back end, so
`serve.py` stands in for the reverse proxy a real deployment would have: it serves these
files and forwards `/api/...` to the back end, so the browser sees one origin. It is
~120 lines of standard library, binds to the loopback address and is **for local
development only** — not a production proxy.

What the page does with credentials:

* it sends `credentials: 'same-origin'`, so the cookie goes with each call and nothing else;
* it sends `X-Goxl-Csrf: 1` on every POST;
* the login reply also carries a bearer token. The page **ignores it on purpose** — the
  cookie already authenticates, and a token kept in `localStorage` or a variable is a
  credential a script could read. Nothing is stored in the browser;
* a `401` from any call is treated as "not signed in": the list is cleared and the sign-in
  card comes back. It is never shown as a failure, and never papered over with sample data.

**One cookie, many tabs.** Somebody can sign in as another person, or to another company, in
a second tab, and this tab is not told. Until 31 December 2026 it then went on showing the
first company while everything it sent was carried out in the second: rules saved, reminders
sent, alerts marked read. The back end was right each time; the page was out of date. Now:

* before every change the page asks `GET /auth/session` who is signed in, and sends nothing
  if that is not the person it was loaded for;
* after every read it asks the same, so one company's answer never lands on another's page;
* it asks again whenever the tab is looked at;
* on a difference, a sign-out or an expired session, everything on the page is wiped,
  answers still on their way are dropped, and the page says what happened.

What is left is the instant between the question and the change. Only the back end could
close that, by refusing a change that names a different person than the cookie does.

The back end decides what a person may see; this page has no say in it. Every row comes
from `GET /notifications`, which filters to the signed-in person, and the database enforces
the same rule again with row-level security.

## The blocker (not invented here)

There is still **no decision on a front-end application** for the suite: no framework,
build, router, session handling, shared component library or deployment story. The agreed
position (`frontend/README.md`, and the fit check of 25 Nov 2026) is that front end and
back end are built separately until the back end is complete.

This screen therefore does not introduce one. It does not add a package manifest, a
bundler or a dependency, and nothing else should import from it. When the real application
is decided, this folder is a worked example of the three things that will have to be solved
properly — same-origin serving, cookie plus CSRF, and cursor pagination — not a foundation
to build on.

## What is not here

* **Per-person notification preferences** (screen 68) and anything beyond the four tabs.
  The whole of the module's phases 1 to 4 is now read by this page.
* A way to tell, before trying, whether the signed-in person may save the rules. That needs
  a back-end endpoint for the current user's permissions, which does not exist
  (`/access/users/{id}/permissions` needs `access.manage`, which an ordinary user has not).
  Until there is one, the 403 is the answer.
* `link_path` is shown as part of an alert's data but is not turned into navigation, because
  there is nowhere to navigate to yet.
* Live updates. The counters refresh when you act or press Refresh; there is no polling and
  no websocket. Due reminders go out daily from the server's scheduler, or when a person presses send.
* Anything that would let this page decide who may send or save. It asks, and believes the
  answer.
* Any build or lint configuration for front-end code — none exists in this repository, so
  there is nothing to hook into.

## Tests

```bash
cd backend && make db
```

```bash
frontend/notification-center/tests/run.sh
```

33 browser checks of the session rules above, about 45 seconds, on the real back end with
two invented companies in a throwaway database. The kit, and what it needs, is Material
Master's (`../material-master/tests/`). CI does not run it.
