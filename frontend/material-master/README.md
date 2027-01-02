# Material Master — on the real API

The company's material catalogue on the real back end. **Phase 1** reads it; **phase 2**
adds and edits materials, switches them off and on, and manages categories. **Phase 3**
puts materials on projects, with their rates and quantities, and shows what was paid.
**Phase 4** uploads many materials, or many project rates, from one Excel or CSV file.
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
| Choose a project | `GET /projects` |
| The materials on a project | `GET /materials/projects/{project_id}/items` |
| Assign a material, edit its rates or approved quantity | `PUT /materials/projects/{project_id}/items/{item_id}` |
| Ordered, received, cancelled, movements | `GET /materials/projects/{project_id}/items/{item_id}/quantities` |
| Purchase prices | `GET /materials/items/{item_id}/prices` with `limit=50`, then `200` |
| Upload templates | `GET /materials/imports/columns` |
| Check a file | `POST /materials/imports`, multipart: `file`, `kind`, `project_id` for project rates |
| Previous uploads, one report | `GET /materials/imports` with `limit=20`, then `100`; `GET /materials/imports/{import_id}` |
| Confirm, cancel | `POST /materials/imports/{import_id}/confirm` and `/cancel` |

A project line comes without specification or category. The page completes it from
`GET /materials/items`, up to 2,000 materials, and says "Not loaded" beyond that.

"Load more" sends back the `next` cursor from the last reply, and ends when it is `null`.
The count is the back end's `total`.

## Permissions required

* **`materials.view`** to see anything. Without it the back end answers 403 and the page
  says the account has no access.
* **`materials.manage`** to change anything.
* The company needs the **`materials.catalogue`** licence. Without it the back end answers
  404 on purpose, so the page says Material Master is not available for the company and
  does not claim to know why.

* **Projects:** `projects.view` shows the projects a person is on the team of, and
  `projects.view_all` lists and reads every project (since 30 December 2026). To change a
  project's materials the person must also be on it (a Super Admin is on all).
* **Purchase prices:** `materials.view` and the separate **`materials.price_history`**
  licence.

* **Bulk upload:** `materials.view` reads the templates, the history and the reports;
  `materials.manage` uploads, confirms and cancels. A project upload also needs the person to
  be on that project, when checking and again when confirming.

A refusal stays where it happened. No prices, or one closed project, does not switch off
anything else. Only a refused *change* makes the page read only.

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

**Phase 3** (`projects.js`)

* Projects come only from the back end, and none is chosen for the person.
* Changing project clears the rows at once. A late answer for the old project is dropped.
* **Rates** are typed in rupees and sent as whole paise. The text is cut at the decimal
  point and never becomes a fraction, so nothing is rounded: `72,000.50` is `7200050`. More
  than two decimals, or an unclear number such as `1,5`, is refused.
* **Approved quantity** stays decimal text, with at most 4 decimals.
* **Empty is not zero.** Empty shows "—" and is sent as `null`; zero shows 0.
* **Editing one value keeps the others.** The back end replaces the whole line and resets
  whatever is left out, the source included. So the page reads the line again just before
  saving and sends back everything the person did not touch, `source` and `source_ref` too.
  If a colleague changed the same value, it shows theirs and asks for a second Save.
* **No duplicates.** A material already on the project cannot be chosen, and this is checked
  again just before saving, because the back end would take a second assignment as an edit.
* **Quantities** are read only and every total is the back end's own:
  net ordered = ordered − cancelled; awaiting delivery = net ordered − received.
* **Purchase prices** load when asked for and are labelled as the whole company's, not the
  project's.

**Phase 4** (`uploads.js`)

Choose the type → download the template → choose the file → **Upload and validate** → read
the report → **Confirm** or **Cancel**. Checking changes nothing. An upload that is not decided waits
under "Previous uploads".

| | Material catalogue (`items`) | Project rates and quantities (`project_lines`) |
|---|---|---|
| Needed | `item_code`, `description`, `uom` | `item_code`, and a project chosen on the page |
| Optional | `specification`, `category_code` (the exact code), `hsn_code` (digits, at most 8), `approved_brands` (`;` between brands) | `tender_rate_paise`, `capex_rate_paise`, `benchmark_rate_paise` (**whole paise, not rupees**), `approved_qty` (at most 4 decimals, no commas) |
| On confirm | **adds** new materials; a code already in the catalogue is an invalid row, never an update | **replaces the whole line** of each material; it adds the line if there is none |
| An empty cell | is an empty field | **clears the value stored now** |

* **Files:** `.xlsx` or `.csv` (UTF-8, commas), at most 5 MB and 2,000 rows, first sheet only,
  column names on the first line. Formulas are not worked out.
* **Templates** hold only the column names the back end publishes. The Excel one is made in the
  page without a library, and formats every column as text so that codes keep their zeros.
  Text that could run as a formula is made harmless.
* **The report** gives the counts, every invalid row with the back end's reason, and the valid
  rows. The row number is the one Excel shows.
* **Project rates are compared with what is stored now**, and once more before the question. The
  report says how many values would be cleared and in which columns, and lists those rows first.
  When the stored values cannot be read, confirming is locked and "Try again" is offered.
* **Paise and rupees:** each rate shows the rupee amount and the paise from the file. One example
  is spelt out above the rows and in the question. Whole paise are still what is sent and stored.
* **Silent mistakes are pointed out:** the back end ignores a column it does not know, so the
  page says when no valid row has a value for a column, and how many stored values that clears.
* **Confirming** is all or nothing and always asks first. Then the catalogue, categories, open
  project and history are read again.
* **Cancelling** changes nothing. The page says that the back end keeps a copy of the file.
* **A lost answer:** the page reads the upload's status. If it is still waiting, both buttons
  stay locked until it is read again at least a minute later, because the back end may still be
  working.
* The file goes to this back end only. The page forgets it after the check and on signing out.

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

* **"Pending to order" (approved − ordered).** The prototype shows it. The back end does not
  send it, and orders are not reported to Material Master yet (see below), so it would always
  say that everything is still to be ordered.
* **Remaining budget.** The rule is not decided (BRG-M6).
* **Prototype behaviour that needs a decision first:** making up item codes (BRG-M1), guessing a
  category or HSN code, working out a missing CAPEX rate, updating existing materials from an
  upload, one sheet for several projects, and typing in an already-ordered quantity.
* Taking a material off a project: the back end has no way to do it.
* "Raise requisition", which is another module's screen.

## Not built yet

**BOQ lines waiting for a decision.** When a project is created, a BOQ line that does not match a
material by its exact code and unit waits in the back end (`GET /materials/boq-proposals`, with
`/accept` and `/dismiss`). No screen shows them, so they can only be decided through the API.

## Tests

```bash
cd backend && make db
```

```bash
frontend/material-master/tests/run.sh
```

About a minute; add `phase1`, `phase2`, `phase3`, `phase4` or `phase5` to run only that one. It needs Node
with the `playwright` package and its Chromium, which this repository does not install.
The project's CI does not run it, and skips changes that only touch `frontend/`.

Each run makes its own database on `localhost` under a new random name, fills it with
invented companies and deletes that one at the end. It cannot reuse or delete a database
that was there before: making one under a taken name fails, and cleaning up is switched on
only after the run's own database was made. Settings that point to another server are
ignored. Ports are free ones, so runs side by side do not meet. This checks that promise:

```bash
frontend/material-master/tests/database_test.sh
```

If a run is killed outright (`kill -9`), its `goxl_material_ui_...` database stays behind.

Results on 31 December 2026, Chromium:

| Suite | Passed | Failed | Blocked |
|---|---|---|---|
| `tests/phase5.js`: the corrections of the final check | 38 | 0 | 0 |
| `tests/phase4.js`: templates, checking, confirming, cancelling, history, permissions, isolation, failures, phone, 2,000 rows | 125 | 0 | 0 |
| `tests/phase3.js`: every phase 3 check, as regression | 81 | 0 | 0 |
| `tests/database_test.sh`: the test database is safe | 9 | 0 | 0 |
| `tests/phase2.js`: every phase 2 check, as regression | 64 | 0 | 0 |
| `tests/phase1.js`: every phase 1 check, as regression | 43 | 0 | 0 |
| The back end's own `test_material*.py` files | 139 | 0 | 0 |

In these tests the orders, receipts, cancellations and prices are written through the back
end's own `ledger` functions, so that every case can be made exactly.

Not tested: Firefox, Safari, screen readers, very large catalogues and Microsoft Excel itself
(the template was opened, filled and saved with the openpyxl library).

## Known limits, all in the back end

* **Bulk upload:**
  * Rates must be in paise. A rupee amount without decimals is accepted as paise, so look at
    the rupee amounts in the report before confirming.
  * If somebody changes the project while the question is open, the upload replaces that too.
  * If a column name appears twice, the last one counts.
  * Only the first 200 reasons are kept, and the valid rows only until the decision.
  * The history has at most 100 uploads and shows the whole company's, project uploads included.
* **Purchase orders issued before 30 December 2026 are not counted,** and are not filled in
  later. "Awaiting delivery" goes below zero when goods arrive for one (the page explains it).
* **Project lines have no version check** either. The page reads just before it writes, so
  only two saves within the same moment can still overwrite each other.
* **Two people editing the same catalogue field:** the last save wins. The back end has no version
  check, so this page cannot warn about it.
* **Reference categories:** the back end lets a manager rename any category and has no
  separate rule for reference ones. None exist yet (BRG-O2). The page labels them, if they
  appear, and follows the back end.
* **Codes differ by capital letters:** `STL-001` and `stl-001` are two different codes.
* **`%` and `_` in the search box act as wildcards**, because the back end passes the text
  to `ILIKE` unescaped: `STL_003` also finds `STL-003`. It stays within the company's own
  data.
