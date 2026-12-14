# Notification Center — inbox (first screen on the real API)

One screen of the suite, talking to the real back end instead of to demo data: the
signed-in person's **alert inbox** and the **unread badge**.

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

* The rest of screen 29. The Notification Center screen in the prototype also has reminder
  rules, upcoming events, sending and the sent log (Phases 2–4 of the module). This is
  Phase 1 only: the personal inbox and the badge.
* `link_path` is shown as part of an alert's data but is not turned into navigation, because
  there is nowhere to navigate to yet.
* Live updates. The counters refresh when you act or press Refresh; there is no polling and
  no websocket.
* Any build, test runner or lint configuration for front-end code — none exists in this
  repository, so there is nothing to hook into.
