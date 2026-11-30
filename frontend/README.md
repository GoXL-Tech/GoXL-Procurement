# Front end

## `prototype/meridian-procurement-suite.html`

The reference prototype of the whole suite (supplied 25 Nov 2026): one HTML file, plain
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

For now the front end and the back end are built **separately** (decision, Aarya,
25 Nov 2026). The prototype is only the reference for which features the back end must
support; it is **not** connected to the back end. Only once every back-end component and
service has been built and checked will its in-browser data layer (`DB`) be replaced,
screen by screen, with calls to the back end API (`backend/`, `/api/v1/...`). Until then it
stays as supplied.
