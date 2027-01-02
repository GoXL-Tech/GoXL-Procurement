# Front end

## `prototype/meridian-procurement-suite.html`

The reference prototype of the whole suite (first supplied 25 Nov 2026, replaced by the final version on 2 Jan 2027): one HTML file, plain
JavaScript, no build step. Open it in a browser. It loads Chart.js and SheetJS from
cdnjs.

- **Data:** everything is demo data generated in the browser and kept in the browser's
  `localStorage` (`DB.data`). Nothing is sent to a server. "Reset demo data" in the
  sidebar starts over.
- **Sign-in:** demo accounts with visible passwords (e.g. `admin` / `Admin@123`) and a
  "Login as" switch in the top bar. These exist only in the prototype; the real system
  signs people in through the back end (`/api/v1/auth`), and passwords are never shown.
- **Screens:** 33 pages in 7 menu groups plus the sign-in page — see
  `docs/reference/procurement-suite-screen-flow.html` for the screen flow and
  `docs/implementation/frontend-backend-fit.md` for which back-end parts each screen will
  use.

### Plan

The prototype was only the reference while the back end was built (decision, Aarya,
25 Nov 2026). It stays as supplied. The connected screens are in `suite/` below.

## `suite/`

**The whole product on the real back end**: every screen of the prototype for the company,
the vendor's portal and GoXL's own page, in one app with one sign-in and one menu
(30 Dec 2026). Material Master and the Notification Center keep their own folders and open
inside it. Start here: `suite/README.md`.

## `notification-center/`

The first screen connected to the real back end. Four tabs: the signed-in person's
**notification inbox and unread badge** (14 Dec 2026), **upcoming events and sending
reminders**, the **sent log with the dashboard counters**, and the company's **reminder
rules** (25 Dec 2026), reading `/api/v1/notifications` and its `events`, `deliveries`,
`dashboard` and `rules` routes. Plain
HTML, CSS and JavaScript, no build step and no dependencies, with a small development
server that serves it from the same origin as the API so the session cookie works. See
`notification-center/README.md` for how to run it and what it deliberately leaves out.

It can be opened by itself, and `suite/` shows it as one of its screens.

The prototype itself is untouched by it and stays as supplied.

## `demo/`

Three pages (Analytics & Reports, Past Data & Forecast, Market Rate Intelligence) on the real
back end, for showing: one HTML file that opens anywhere, or live on this computer. See
`demo/README.md`.
