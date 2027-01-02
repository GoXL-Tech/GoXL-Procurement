# GoXL Procurement — the whole app on the real back end

One app for everybody: the company (34 screens), the vendor's
portal and GoXL's own page. Plain HTML, CSS and JavaScript modules: no build step, nothing
to install. The menu shows only what the person's role and the company's licence allow; the
back end checks every request again.

## Run it

From the repository root, in three terminals:

```bash
cd backend && make db && make migrate sync && make run
```

```bash
cd backend && while true; do uv run python -m app.cli relay; sleep 5; done
```

```bash
python3 frontend/suite/serve.py
```

Open **http://127.0.0.1:5170**. The second terminal matters: it carries news between the
modules (an approval becomes a purchase order, a receipt moves stock). Without it a purchase
stops after an approval. `serve.py` is for development only; it puts the page and the API on
one address, which the sign-in cookie needs. In production a reverse proxy does the same:
`/api` to the back end, `suite/`, `material-master/` and `notification-center/` as files,
and `/reset-password` (the link in password messages) to `suite/index.html`.

## Where things are

| File | What it holds |
|---|---|
| `js/app.js` | The menus (screen, licence, permission), addresses, sign-out |
| `js/gate.js` | Sign in, forgotten password, setting one, registering a company or vendor |
| `js/api.js` | Every call: the CSRF header, errors in words, the end of a session |
| `js/lookups.js` | Names for ids, and the choices in drop-downs |
| `js/format.js` | Rupees, quantities, dates; what a person types into whole paise |
| `js/ui.js` | Tables, cards, tabs, forms and dialogs that all screens share |
| `js/screens/` | `overview`, `plan`, `source`, `buy`, `stock`, `money`, `insights`, `admin`, `portal` |

## Rules it keeps

- **No demo data.** A figure the back end does not have shows "—", never 0. Its own reasons
  are listed under "Not shown here".
- Text from the back end is only ever text (`textContent`), never HTML.
- Nothing is stored in the browser; the session is the back end's HttpOnly cookie, and the
  token in the login reply is ignored.
- Before every change the page asks who is signed in now. If somebody else signed in from
  another tab, nothing is saved in their name.
- A refusal is shown where it happened, and what was typed stays.
- Rupees become paise digit by digit; a third decimal is refused, not rounded.

## Not there yet

- **AI** works once the server has a key (`docs/implementation/demo-hosting.md`). Without one
  the assistant answers its listed questions and the AI cards say that AI is not switched on.
  Reading quotation and invoice files and matching vendors are not connected to AI yet.
- **Messages** (e-mail, SMS, WhatsApp) and the **government's GSTIN / GST services** need
  providers; the back end simulates or omits them, and the screens say so.
- Exports are CSV.
- Printing uses the browser's print, not a designed PDF.
- Fields the prototype shows and the back end has no source for: see
  `docs/implementation/frontend-backend-fit.md`.

## Tests

With the local PostgreSQL running (`make db` in `backend/`):

```bash
frontend/suite/tests/run.sh
```

It makes its own throwaway database, fills it with invented companies and runs its suites
in a real browser, about a minute in all:

- **journey**: one purchase through the screens only, from requisition to payment, by the
  people who would do it, checked to the paisa.
- **walk**: as nine kinds of person, opens every screen, tab, first record and dialog and
  fails on any error, missing name or page wider than the window. Its writes are stopped
  before the back end, so it does not prove that every button's change is accepted.
- **recovery**: a new Super Admin for a company that lost its own, from the first officer to
  the code, each on their own screen.
- **reconcile**: work done and material used against the norm, as the Super Admin and as a store
  keeper, who sees no money.
- **rules**: the list above, permissions in the menu, a session that ends, a phone.

`SHOTS=/some/folder` keeps screenshots.

## Screens without a back end yet

The final design has screens the back end does not serve yet: Project Schedule, Add your BOQ,
Cost & Margin Control, Our Rules, BOQ Revisions & Extras, Work Done &
Client Billing, Brand & Theme. On a demonstration only, `js/screens/preview.js` runs them from
the design file in a sandboxed frame (`preview.html`) with its own sample data, marked "not
connected yet". Nothing typed there is saved. To connect one: give it a module in
`js/screens/`, put it in the menu in `js/app.js` with its licence and permissions, and take it
out of `PAGES` in `preview.js`.

The browser keeps three things about the look only (`js/keep.js`): menu pinned, groups open,
tour seen.
