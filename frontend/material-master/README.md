# Material Master — on the real API

The company's material catalogue on the real back end. **Phase 1** reads it; **phase 2**
adds and edits materials, switches them off and on, and manages categories. Plain HTML,
CSS and JavaScript with no build step and no dependencies, following
`../notification-center/`. The prototype in `../prototype/` is only the reference and is
not touched.

## How to run it

Two terminals, from the repository root:

```bash
cd backend && make db && make migrate sync && make run
```

```bash
python3 frontend/material-master/serve.py
```

Open **http://127.0.0.1:5174** and sign in as a real user of a company on that back end.
`--api http://127.0.0.1:9000 --port 8080` points it elsewhere. The port differs from the
Notification Center's (5173), so both can run together. They share one session cookie:
signing in or out on one does the same on the other.

`serve.py` is a development-only stand-in for a reverse proxy: the API has no CORS
settings and signs people in with a cookie, so the page must come from the same origin. It
is the Notification Center's `serve.py` with a different name and port, copied so that
each screen stays self-contained.

A new company starts with an empty catalogue: use **Categories** and **Add material**.

## Back-end endpoints used

All under `/api/v1`.

| Part of the screen | Call |
|---|---|
| Sign in, sign out, who is signed in | `POST /auth/login`, `POST /auth/logout`, `GET /auth/session` |
| Category drop-down and category names | `GET /materials/categories` |
| The list, search, filters, total, "Load more" | `GET /materials/items` with `search`, `category_id`, `status`, `limit=25`, `after_code` |
| One material | `GET /materials/items/{item_id}` |
| Add a material | `POST /materials/items` |
| Edit a material | `PATCH /materials/items/{item_id}`, with only the changed fields |
| Deactivate, activate | `POST /materials/items/{item_id}/deactivate` and `/activate` |
| Add a category, rename one | `POST /materials/categories`, `PATCH /materials/categories/{category_id}` |

"Load more" sends back the `next` cursor from the last reply, and ends when it is `null`.
The count is the back end's `total`.

## Permissions required

* **`materials.view`** to see anything. Without it the back end answers 403 and the page
  says the account has no access.
* **`materials.manage`** to change anything.
* The company needs the **`materials.catalogue`** licence. Without it the back end answers
  404 on purpose, so the page says Material Master is not available for the company and
  does not claim to know why.

A Super Admin holds both permissions by default.

**No endpoint tells an ordinary user what they may do** (`/me/capabilities` lists the
company's licences, and `/access/users/{id}/permissions` needs `access.manage`). So, like
the Notification Center, this page offers the controls and believes the back end: at the
first 403 it says nothing was saved, removes every control that changes something, and
stays read only until it is loaded again. It never guesses from a person's role.

## What it does

**Phase 1:** sign-in and session restore; list; search by item code, description and
specification; category and status filters; matching total; pagination; details; refresh;
clear filters; phone layout; separate loading, empty, error, no-permission, no-licence and
expired-session states.

**Phase 2**

| Field | Rule (the back end's own, also checked in the form) |
|---|---|
| Item code | required, at most 40 characters, once per company; typed by a person, never generated; cannot be changed later |
| Description | required, at most 300 |
| Unit of measurement | required, at most 16 |
| Specification | optional, at most 1000; the back end turns line breaks into spaces |
| Category | optional, one of the company's own |
| HSN code | optional, digits only, at most 8 |
| Approved brands | optional, at most 20, each at most 120 characters |
| Category code, name | both required, at most 32 and 120; the code is used once and cannot be changed |

* Optional fields can be cleared; description and unit cannot.
* Editing starts from a fresh read and sends only what the person changed, so a colleague's
  change to another field survives.
* Deactivating and activating ask first and name the material. Nothing can be deleted,
  here or in the back end.
* After a change the list is read again with the same filters and as many rows as before
  (up to 200).
* Unsaved typing is never dropped without asking.
* One change is sent at a time, so a double click cannot save twice.

Rules it keeps:

* No sample data and no fallback. A field with no value shows "—".
* The session is the back end's HttpOnly cookie. The token in the login reply is ignored
  and nothing is kept in browser storage. Every write sends `X-Goxl-Csrf: 1`.
* Text from the back end is only put on the page as text, never as HTML.
* Before every change the page checks that the session is still the person it was loaded
  for. The cookie is shared by all windows, so without this a form filled in for one
  company could be saved in another.
* Signing out, or a 401, removes the company's data and any half-filled form.
* If the back end stops answering after a change was sent, the page says it may or may not
  have been saved.

## Left out on purpose

* Project rates, approved, ordered and pending quantities (`/materials/projects/...`).
* Purchase price history (its own licence, `materials.price_history`).
* Bulk upload from Excel or CSV.
* "Raise requisition", which is another module's screen.

## Tests

```bash
cd backend && make db
```

```bash
frontend/material-master/tests/run.sh
```

About 25 seconds. It needs Node with the `playwright` package and its Chromium, which this
repository does not install. It creates its own database (`goxl_material_ui_test`), fills
it with invented companies, runs the real back end and drops the database at the end; the
development database is never used. The project's CI does not run it, and skips changes
that only touch `frontend/`.

Results on 30 December 2026, Chromium:

| Suite | Passed | Failed | Blocked |
|---|---|---|---|
| `tests/phase2.js`: adding, editing, status, categories, permissions, isolation, failures, phone, keyboard | 64 | 0 | 0 |
| `tests/phase1.js`: every phase 1 check, as regression | 43 | 0 | 0 |
| The back end's own four `test_material*.py` files | 108 | 0 | 0 |

Not tested: Firefox, Safari, screen readers and very large catalogues.

## Known limits, all in the back end

* **Two people editing the same field:** the last save wins. The back end has no version
  check, so this page cannot warn about it.
* **Reference categories:** the back end lets a manager rename any category and has no
  separate rule for reference ones. None exist yet (BRG-O2). The page labels them, if they
  appear, and follows the back end.
* **Codes differ by capital letters:** `STL-001` and `stl-001` are two different codes.
* **`%` and `_` in the search box act as wildcards**, because the back end passes the text
  to `ILIKE` unescaped: `STL_003` also finds `STL-003`. It stays within the company's own
  data.
