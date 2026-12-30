# Material Master — on the real API

The company's material catalogue, read from the real back end. **Phase 1 is read only.**
Plain HTML, CSS and JavaScript with no build step and no dependencies, following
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

No screen or endpoint seeds materials. Add some with `POST /api/v1/materials/categories`
and `POST /api/v1/materials/items` (needs `materials.manage`).

## Back-end endpoints used

All under `/api/v1`.

| Part of the screen | Call |
|---|---|
| Sign in, sign out, who is signed in | `POST /auth/login`, `POST /auth/logout`, `GET /auth/session` |
| Category drop-down and category names | `GET /materials/categories` |
| The list, search, filters, total, "Load more" | `GET /materials/items` with `search`, `category_id`, `status`, `limit=25`, `after_code` |
| One material | `GET /materials/items/{item_id}` |

"Load more" sends back the `next` cursor from the last reply, and ends when it is `null`.
The count is the back end's `total`.

## Permissions required

* The person needs **`materials.view`**. A Super Admin has it by default. Without it the
  back end answers 403 and the page says the account has no access.
* The company needs the **`materials.catalogue`** licence. Without it the back end answers
  404 on purpose, so the page says Material Master is not available for the company and
  does not claim to know why.

The back end decides both; this page only shows the answer.

## Done in phase 1

Sign-in and session restore; list; search by item code, description and specification;
category and status filters; matching total; pagination; read-only detail; refresh; clear
filters; separate loading, empty, error, no-permission, no-licence and expired-session
states; phone layout.

Rules it keeps:

* No sample data and no fallback. A field with no value shows "—".
* The session is the back end's HttpOnly cookie. The token in the login reply is ignored
  and nothing is kept in browser storage. Every POST sends `X-Goxl-Csrf: 1`.
* Text from the back end is only put on the page as text, never as HTML.
* Signing out, or a 401, removes the company's data from the page. On returning to the tab
  the session is checked again, in case another tab signed in as somebody else.
* If signing out fails, the page says the person is still signed in.

## Left out on purpose

* Adding, editing, activating and deactivating materials; managing categories.
* Bulk upload from Excel or CSV.
* Project rates, approved and ordered quantities. They belong to a project, not to the
  company-wide catalogue (`/materials/projects/...`).
* Purchase price history (its own licence, `materials.price_history`).
* "Raise requisition", which is another module's screen.

## Testing (30 December 2026)

Run in Chromium against the real back end and a throwaway local PostgreSQL database with
invented companies: **43 checks passed, 0 failed, 0 blocked.** The script was not
committed, because the repository has no front-end test setup.

| Area | Checked |
|---|---|
| Session | wrong password, sign-in, restore on reload, sign-out, expired session |
| List | loading state, total, search by each of the three fields, category, status, both together, empty result, empty catalogue |
| Pagination | 61 materials over 3 pages compared with the database: none repeated or missing; also with a filter on |
| Detail | every field; a material that is not available |
| Access | no permission, no licence, a second company sees only its own, another company's material by id is 404, company changed in another tab |
| Failures | back end stopped while in use, on load and during sign-out; recovery with "Try again" |
| Safety | HTML in a material stays text; an older slow search cannot replace a newer one |
| Browser | no JavaScript exceptions; no console errors in normal use beyond the browser's own line for an expected 401 |

The delayed replies used for the loading and slow-search checks were real replies held
back. Not tested: Firefox, Safari, screen readers and very large catalogues.

## Known limits

* **`%` and `_` in the search box act as wildcards**, because the back end passes the text
  to `ILIKE` unescaped: `STL_003` also finds `STL-003`, and `%` finds everything. It
  stays within the company's own data. It needs a small back-end fix, which this phase
  does not make.
* A material added or removed by somebody else while the list is open appears after
  **Refresh**.
