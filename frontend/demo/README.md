# Demo: three pages on the real back end

Analytics & Reports, Past Data & Forecast and Market Rate Intelligence, inside a copy of the
prototype. The other pages of that copy keep the prototype's own demo data; the prototype
file itself is unchanged. Made while the front end waits (31 Dec 2026), for showing.

Two ways, from `backend/` with the local PostgreSQL running (`make db`):

```bash
uv run python ../frontend/demo/demo.py record ~/goxl-demo.html
```

One HTML file that opens on any computer, without a server or internet. It holds the back
end's own answers for every filter, taken on that day; it does not change by itself.

```bash
uv run python ../frontend/demo/demo.py live
```

http://127.0.0.1:5180, where every filter asks the back end again and past purchases can be
uploaded. It signs every visitor in as the sample company's Super Admin, so it is for this
computer only and must never be put on the internet.

Both **wipe the test database** (`GOXL_TEST_DB`, default `goxl_test`) and fill it with a
sample company, and download the government's price files, so `GOXL_WPI_EXTRA_CA_FILE` is
needed (see `docs/implementation/module-specifications/market-rates.md`).

| File | What it holds |
|---|---|
| `screens.js` | The three pages. `api()` is the only place that knows live from recorded |
| `demo.py` | The sample company, the recording, the local server |
| `../../backend/app/demo/past-purchases.csv` | The prototype's own past purchases (invented) |
| `check.js` | Opens the page in a browser and uses every filter, tab and button |

What is real: the government index and everything calculated. What is sample: the company,
its purchases, orders, vendors and quotes.

Not here: the prototype's audit log tab, which has no back-end route yet.

For the application (`frontend/suite/`, when merged): its Market Rates page still needs the
month / year forecast, today's price and the low-high range. `monthly()`, `yearly()` and
`GET /market-rates/materials/{code}/forecast` here show what it takes.
