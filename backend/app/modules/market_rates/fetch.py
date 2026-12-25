"""The monthly download of the official price index (Market Rate Intelligence).

The Office of the Economic Adviser publishes the Wholesale Price Index once a month, around
the 14th, as one file that repeats the whole history since April 2012 with the provisional
months revised. Until now a Platform Administrator downloaded it by hand and uploaded it
(`POST /platform/market-rates/wpi/import`). This does the same by itself:

1. read the download page and find the link to "Monthly Index Files - From APR-2012 Onwards";
2. download that file;
3. if this exact file was loaded before (same SHA-256), stop: nothing has changed;
4. otherwise check it exactly as an upload is checked (`service.parse_wpi`) and load it.

A file that does not parse is refused and nothing is loaded, so a changed web page or a
broken download never replaces the figures every company reads. The audit log records each
load as the monthly download, with the address it came from.

The suite has no scheduler yet, so this is an operational command the server runs once a
month (`app.cli`, owner role, like `relay`):

    python -m app.cli fetch-market-rates               # e.g. cron: 30 6 16 * *

It prints one line of JSON saying what it did, and exits 1 when it could not load a file.
"""

from __future__ import annotations

import hashlib
import os
import re
import ssl
import urllib.request
import uuid
from collections.abc import Callable
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin

from sqlalchemy.orm import Session

from app.modules.market_rates import service
from app.modules.market_rates.basket import SOURCES, WPI

PAGE_URL = SOURCES[WPI].url
MAX_BYTES = 10 * 1024 * 1024  # the same limit as an upload
TIMEOUT_SECONDS = 60
FILE_LINK = re.compile(r"\.(xls|xlsx|csv)(\?.*)?$", re.IGNORECASE)
# The link's own words, or the words just before it, name the 2011-12 series from April 2012.
SERIES = re.compile(r"apr\w*[\s\-\u2013]*2012|2012[\s\-\u2013]*onwards|from\s+apr", re.IGNORECASE)

Getter = Callable[[str], bytes]
# eaindustry.nic.in sends only its own certificate, not the Let's Encrypt intermediate
# ("YR1") that links it to a trusted root. Browsers fetch the missing piece themselves;
# Python does not. The server is given that public intermediate certificate in a PEM file
# named by this setting; it is *added* to the normal trusted roots, and verification is
# never switched off.
EXTRA_CA_SETTING = "GOXL_WPI_EXTRA_CA_FILE"


class FetchError(RuntimeError):
    """The page or the file could not be read, or the link was not found."""


class _Links(HTMLParser):
    """Every link on the page with its own text and the text just before it."""

    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []
        self._before: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href is not None:
            context = " ".join(self._before[-12:] + self._text)
            self.links.append((self._href.strip(), context))
            self._before.extend(self._text)
            self._href = None

    def handle_data(self, data: str) -> None:
        words = data.split()
        if self._href is not None:
            self._text.extend(words)
        else:
            self._before.extend(words)


def find_file_url(page: str, base: str = PAGE_URL) -> str:
    """The address of the monthly index file on the download page."""
    parser = _Links()
    parser.feed(page)
    files = [(href, ctx) for href, ctx in parser.links if FILE_LINK.search(href)]
    named = [href for href, ctx in files if SERIES.search(ctx) or SERIES.search(href)]
    if not named:
        raise FetchError("the download page has no link to the monthly index file")
    return urljoin(base, named[0])


def tls_context() -> ssl.SSLContext:
    """The normal trusted roots, plus the extra certificate file if the server has one."""
    context = ssl.create_default_context()
    extra = os.environ.get(EXTRA_CA_SETTING)
    if extra:
        try:
            context.load_verify_locations(cafile=extra)
        except (OSError, ssl.SSLError) as exc:
            raise FetchError(f"{EXTRA_CA_SETTING}={extra} could not be read: {exc}") from exc
    return context


def download(url: str) -> bytes:
    if not url.startswith("https://"):
        raise FetchError(f"only https addresses are downloaded, not {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "GoXL-Procurement/1.0"})  # noqa: S310 - https only, checked above
    try:
        with urllib.request.urlopen(  # noqa: S310 - https only, checked above
            request, timeout=TIMEOUT_SECONDS, context=tls_context()
        ) as reply:
            data: bytes = reply.read(MAX_BYTES + 1)
    except OSError as exc:
        hint = ""
        if "CERTIFICATE_VERIFY_FAILED" in str(exc) and not os.environ.get(EXTRA_CA_SETTING):
            hint = (
                f" (the site leaves out its intermediate certificate: set {EXTRA_CA_SETTING}"
                " to a PEM file with it, see market-rates.md)"
            )
        raise FetchError(f"could not download {url}: {exc}{hint}") from exc
    if len(data) > MAX_BYTES:
        raise FetchError(f"{url} is larger than 10 MB")
    return data


def fetch_and_load(db: Session, *, org_id: uuid.UUID, get: Getter = download) -> dict[str, Any]:
    """One monthly run, inside the platform organisation's context."""
    page = get(PAGE_URL).decode("utf-8", errors="replace")
    url = find_file_url(page)
    data = get(url)
    sha = hashlib.sha256(data).digest()
    out: dict[str, Any] = {"source": WPI, "file": url}
    if service.already_loaded(db, sha):
        return {**out, "status": "unchanged"}
    try:
        parsed = service.parse_wpi(data)
    except service.InvalidFile as exc:
        raise FetchError(f"{url} is not the official index file: {exc}") from exc
    import_id = service.save(
        db,
        parsed=parsed,
        sha=sha,
        filename=url.rsplit("/", 1)[-1] or "wpi.xls",
        org_id=org_id,
        imported_by=None,
        fetched_from=url,
    )
    return {
        **out,
        "status": "loaded",
        "import_id": str(import_id),
        "last_month": parsed["last_month"].isoformat(),
        "materials": len(parsed["points"]),
    }
