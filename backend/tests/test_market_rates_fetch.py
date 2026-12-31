"""Market Rate Intelligence: the monthly download finds the official file on the download
page, loads it once, skips it when nothing changed, and never loads a file that is not the
official index (no network: the page and the file are handed in)."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.modules.market_rates.fetch import (
    EXTRA_CA_SETTING,
    HISTORY_PAGE_URL,
    OLD_MONTHLY_WPI,
    PAGE_URL,
    FetchError,
    fetch_and_load,
    find_file_url,
    tls_context,
)
from tests.access_harness import Acx
from tests.test_market_forecast import old_csv
from tests.test_market_rates import API, PLATFORM, company, wpi_csv

FILE = "https://eaindustry.nic.in/indx_download_2223/wpi_monthly_index_202612.xlsx"
PAGE = """<html><body><a href="download_data_1112.asp">Download Data (2011-12 Series)</a>
<table><tr><th>WPI</th><th>OPPI</th></tr><tr><td>Monthly Index</td>
<td><a href="indx_download_2223/oppi_monthly_index_202612.xlsx">APR-2023 Onwards</a></td>
<td><a href="indx_download_2223/wpi_monthly_index_202612.xlsx">APR-2023 Onwards</a></td></tr>
<tr><td><a href="indx_download_2223/wpi_yearly_index_202606.xlsx">Yearly</a></td></tr>
</table></body></html>"""


OLD_FILE = "https://eaindustry.nic.in/indx_download_1112/monthly_index_202606.xls"
OLD_PAGE = """<a href="indx_download_7071/index_7071.xls">1970-71</a>
<a href="indx_download_1112/monthly_index_202606.xls">Monthly</a>
<a href="indx_download_1112/fin_year_index.xls">Yearly</a>"""


def _get(files: dict[str, bytes], url: str) -> bytes:
    if url not in files:
        raise FetchError(f"could not download {url}")
    return files[url]


def _run(acx: Acx, files: dict[str, bytes]) -> dict:
    org = acx.world.org(OrgKind.PLATFORM)
    with tenant_session(org_id=org.id, org_kind=OrgKind.PLATFORM) as db:
        return fetch_and_load(db, org_id=org.id, get=lambda url: _get(files, url))


def test_the_link_to_the_monthly_index_file_is_found_on_the_page() -> None:
    assert find_file_url(PAGE) == FILE
    with pytest.raises(FetchError):
        find_file_url("<a href='indx_download_2223/wpi_yearly_index_202606.xlsx'>Yearly</a>")


def test_the_monthly_download_loads_a_new_file_once(acx: Acx) -> None:
    b = company(acx)
    data = wpi_csv(last=date(2026, 11, 1))
    files = {PAGE_URL: PAGE.encode(), FILE: data}

    done = _run(acx, files)
    assert (done["status"], done["last_month"], done["file"]) == ("loaded", "2026-11-01", FILE)
    assert _run(acx, files)["status"] == "unchanged"  # the same file next month: nothing

    # what every company now reads, and the list says it was the download, not a person
    view = acx.client.get(API, headers=b.admin)
    assert view.status_code == 200, view.text
    assert view.json()["source"]["latest_month"] == "2026-11-01"
    platform = acx.platform_admin()
    [row] = [
        i
        for i in acx.client.get(f"{PLATFORM}/imports", headers=platform).json()
        if i["id"] == done["import_id"]
    ]
    assert (row["loaded_by"], row["in_use"]) == ("monthly download", True)


def test_a_file_that_is_not_the_official_index_is_never_loaded(acx: Acx) -> None:
    files = {PAGE_URL: PAGE.encode(), FILE: b"<html>Service unavailable</html>"}
    with pytest.raises(FetchError):
        _run(acx, files)


def test_the_extra_certificate_file_is_added_never_a_way_round_the_check(
    monkeypatch: pytest.MonkeyPatch, tmp_path: object
) -> None:
    import ssl

    assert tls_context().verify_mode == ssl.CERT_REQUIRED
    monkeypatch.setenv(EXTRA_CA_SETTING, "/no/such/file.pem")
    with pytest.raises(FetchError):
        tls_context()


def test_the_old_series_is_downloaded_once_and_never_stops_the_monthly_figures(acx: Acx) -> None:
    assert find_file_url(OLD_PAGE, HISTORY_PAGE_URL, named_like=OLD_MONTHLY_WPI) == OLD_FILE
    with owner_engine().begin() as conn:  # as on a new server
        conn.execute(text("TRUNCATE market_rate_imports CASCADE"))
    files = {PAGE_URL: PAGE.encode(), FILE: wpi_csv(last=date(2026, 11, 1))}
    first = _run(acx, files)
    assert (first["status"], first["history"]["status"]) == ("loaded", "failed")

    files |= {HISTORY_PAGE_URL: OLD_PAGE.encode(), OLD_FILE: old_csv()}
    second = _run(acx, files)
    assert (second["status"], second["history"]["status"]) == ("unchanged", "loaded")
    assert "history" not in _run(acx, files)  # the series has ended: not looked for again
    listed = acx.client.get(f"{PLATFORM}/imports", headers=acx.platform_admin()).json()
    assert {i["used_for"] for i in listed if i["in_use"]} == {"latest", "history"}
