# Module specification — `market_rates` (optional): Market Rate Intelligence

Owner: **Aarya** (from the later pool, 8 Dec 2026) · Kind: optional
(`market_rates.intelligence`) · Depends on: nothing (platform only) · Source: prototype
screen "market" (`p-market`), role-screen-access.md row "Market Rate Intelligence",
founder request of 8 Dec 2026 (relayed by Aarya): "the rate of the materials over the past
year, from web sources, so people in the client company can see how prices rise and fall;
free and official sources only".

## Why two screens
Past Data & Forecast (`reporting`) shows **the company's own purchases**: what it paid,
imported history plus purchase orders made in the suite. Market Rate Intelligence shows
**the market**: how prices move in the country, from an official public source. They are
different numbers and are kept on different screens.

## Source (free and official only)
| Source | What it gives | Where |
|---|---|---|
| Wholesale Price Index, item-wise monthly index (base 2022-23 = 100) | Monthly price movement per item since April 2023 | Office of the Economic Adviser, DPIIT, Ministry of Commerce & Industry — https://eaindustry.nic.in/download_data_2223.asp, WPI "Monthly Index — APR-2023 Onwards" (.xlsx) |

An index is **not a rupee rate**. 132.7 means 32.7 % above the 2022-23 average price. The
screen shows movement (month on month, over 12 months, low and high), which is what the
founder asked for. The latest two months are provisional and are revised in the next file;
the screen marks them.

No paid source (MCX / LME / SteelMint), and no copying from websites. Another free official
source can be added in `basket.SOURCES` later.

## Materials followed (`basket.py`)
33 items grouped like Past Data & Forecast's categories: Cement (OPC, PPC, slag, white),
Reinforcement Steel (mild steel long products, wire rods, bright bars), Structural Steel
(angles/channels/sections, flats and sheets, steel structures, pipes and poles), Aluminium
& Copper, Cables & Conductors, Piping & Fittings, Valves, Pumps, Transformers & Switchgear,
Fuel & Lubricants (HSD, furnace oil, bitumen), Civil Materials (bricks, stone chips,
concrete blocks, tiles, paint, plywood, sheet glass). The codes are this suite's
own (they were the 2011-12 series' COMM_CODE) and do not change; `OFFICIAL_ITEM` says which
item of the source gives each one its figures (next section).

## New official series, 2022-23 = 100 (30 Dec 2026)
The source stopped the 2011-12 series at April 2026 and publishes a new one, base 2022-23,
from April 2023. Only the figures changed here: the 33 materials, their names, groups and
codes, the API and companies' links are as before.

- **Codes were reused.** In the new series 1313020003 is refractory cement, not plain bricks,
  and the PPC and slag cement codes were exchanged. So every material is matched by the new
  item's code **and** its official name. An item that is renamed or moved is reported as
  missing (upload preview, and `missing` in the download's result), never read as another.
- **Nearest items.** All 33 are matched and all 33 were found in the official file of
  December 2026. No item of the same name exists for: TMT / mild steel long products (mild
  steel bars and rods), copper wire (copper bars, rods and wire rods), centrifugal pumps (all
  pumps), and three pairs that share one item: aluminium metal and ingot, electric wires and
  PVC cable, steel pipes and GI pipes.
- **Old files.** An old-series file is refused (422). One loaded before the change is read,
  with its own label, only until the first new file is loaded.
- **History starts at April 2023.** A link whose starting month is earlier has no rupee rate
  until a later month is chosen; the line then shows the Material Master benchmark.

## Built (8 Dec 2026)
| Area | What it does |
|---|---|
| Loading (GoXL only) | `POST /platform/market-rates/wpi/import` (`market_rates.publish`, Platform Administrator; companies get 404): the official .xlsx, or the same table as CSV. `confirm=false` previews (months, materials found and missing, latest figures) and saves nothing; `confirm=true` loads it. The same file twice: 409. Not the official layout: 422. |
| One copy for everyone | The figures are public and the same for every company, so they are kept once (no `org_id`): every company may read, only the platform may write (forced RLS). Each new monthly file repeats the whole history with the provisional months revised, so the newest file still in force is what everyone reads. |
| Wrong file | `POST /platform/market-rates/imports/{id}/remove` with a reason: the file before it is read again; nothing is deleted. `GET /platform/market-rates/imports` lists the files, which one is in use, and removals. |
| Cards | `GET /market-rates?group=`: per material the latest index and month, provisional or not, change on the month, change over 12 months, 12-month low and high; the source, its publisher, link and the month it reaches. |
| One material | `GET /market-rates/materials/{code}?year=`: the last 12 months, or January–December of `year`, with first, last, change, low, high, average; the years available. |
| Forecast | Same response: the next 12 months. A straight line through the last 18 months, each month held between 85 % and 120 % of the latest figure — the price part of Past Data & Forecast's model (prototype `Hist.forecast`). A statistical model, not a language model. |
| Rights (acc_0015) | `market_rates.view`: Procurement Manager, Procurement Officer (role-screen-access.md); Super Admin by rule. `market_rates.publish`: Platform Administrator. |
| Vendor quotes vs benchmark (10 Dec) | `GET /market-rates/benchmarks`: one row per material line on the projects the person may see. It shows the benchmark typed into Material Master (BRG-M8; the prototype's "Internal standard rate (no external index)"), the last purchase (landed ex-GST rate per unit of the newest live PO, freight spread by basic value), and the vendor quote. The quote is the L1 landed rate on the newest RFQ for that material that has ranked quotes and no award yet (prototype `bestQuote`). It also gives "vs market" in basis points: above 3 % is `above_market`, above 0 is `slightly_above`, otherwise `at_or_below` (the prototype's colours). |
| Source comparison (10 Dec) | `GET /market-rates/benchmarks/{project_line_id}`: the prototype's seven bars in its order. They are previous purchase, supplier average (all live POs of the material), internal standard (the typed-in benchmark), tender, CAPEX, external benchmark (None, see below) and best vendor quote. A rate nobody has is None, never 0. |
| Where these figures come from | Material Master, Purchase Orders and Quotations, which this module does not depend on. `app.main.wire_market_rates` registers one reader each in `benchmarks.py`, wrapped in the company's licence check. Without a licence the reader answers None and the figure is named in `not_available`. |
| Business model | The general-contractor profile hides this screen (JM p.4, `organisation_business_models`); the capability itself is on by default. |

## Founder decisions (10 Dec 2026) — built
| # | Decision | What the system does |
|---|---|---|
| MR-1 | A rupee rate from the index, starting from the Material Master rate; the company can change it. | The company links a material (Material Master item) to an index item: `PUT /market-rates/links/{item_id}` `{commodity_code, base_month?, base_rate_paise?}`, `GET /market-rates/links`, `DELETE /market-rates/links/{item_id}` (new permission `market_rates.manage`: Procurement Manager by default, and Super Admin; audited). Each line of that material then has a **rupee market rate = starting rate × index (latest month) ÷ index (starting month)**. The starting rate is the line's Material Master benchmark, or the starting rate the company typed in. The starting month defaults to the index's latest month, so the rate starts equal to the Material Master rate and moves with the index. In "Vendor quotes vs market benchmark" this rupee rate is the benchmark (`benchmark_source` "Official index: …"; the typed-in one stays in `internal_standard_rate_paise`), `external_benchmark` shows how it was reached, and `movement_12m_bp` is the index item's 12-month change. "Source comparison" fills the "External benchmark" bar. A material not linked keeps the Material Master benchmark, as before. Table `market_rate_links` (`mkt_0002`, forced RLS per company). |
| MR-2 | The CEO sees Market Rates. | `market_rates.view` is a CEO default (access `acc_0022`). |

## Monthly download (24 Dec 2026) — built

The official file comes out once a month, around the 14th. `python -m app.cli
fetch-market-rates` (owner role, like `relay`) does what a Platform Administrator did by
hand:

1. reads the download page and finds the link to `wpi_monthly_index_yyyymm.xlsx` (`market_rates/fetch.py`, `find_file_url`);
2. downloads the file (https only, at most 10 MB, as an upload);
3. stops with `"status": "unchanged"` if exactly that file was loaded before (SHA-256);
4. otherwise checks it exactly as an upload is checked and loads it; every company reads it
   from then on.

A file that is not the official index is refused and nothing is loaded, so a changed web
page or a broken download never replaces the figures. The command prints one line of JSON
and exits 1 when it could not load. The audit log records the load with the address it came
from; the Platform Administrator's list of loaded files (`GET /platform/market-rates/imports`)
shows `loaded_by`: "monthly download" or "upload". Uploading by hand still works.

**How it runs (26 Dec 2026).** The suite's scheduler (`docs/implementation/scheduler.md`)
runs it every morning at 06:30 IST as the timed job `market_rates.wpi_download`. On most
days the file is the one already loaded, and the job records "unchanged". The release day
varies, so a daily check catches it the same morning. The command above still runs it by
hand. **The server must be allowed to reach
`eaindustry.nic.in`.**

**One server setting is needed (found 24 Dec 2026).** `eaindustry.nic.in` sends only its
own certificate, not the Let's Encrypt intermediate certificate (`YR1`) that links it to a
trusted root. Browsers fetch the missing piece themselves; Python does not, so the download
fails with "certificate verify failed". The fix on the server: save Let's Encrypt's public
`YR1` intermediate certificate (published on letsencrypt.org, "Chains of Trust") as a PEM
file and set `GOXL_WPI_EXTRA_CA_FILE` to its path. It is added to the normal trusted roots;
certificate checking is never switched off. If the site fixes its certificate, the setting
is simply not needed. Until it is set, the command fails with a message saying exactly this,
and nothing is loaded.

`mkt_0003`: `market_rate_imports.imported_by` may be empty when the download loaded a file,
`fetched_from` keeps the address, and one of the two is always there.

## Tables (`mkt_0001`, append-only, forced RLS: read by all, written by the platform)
`market_rate_imports` (source, file, sha256 unique per source, months covered, materials),
`market_rate_import_removals` (one per removed file, reason), `market_rate_points` (one row
per file, material and month).

## Not built / waiting
| Part | Why |
|---|---|
