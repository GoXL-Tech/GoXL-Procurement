"""Brand & Theme: a company's own name, colours, typeface and logo.

The Super Admin sets it, everybody in the company sees it, and nobody outside does.
"""

from __future__ import annotations

import base64
import struct
import zlib
from typing import Any

import pytest

from app.core.principal import OrgKind
from app.platform.branding.service import MAX_LOGO_BYTES, TYPEFACES
from tests.access_harness import Acx
from tests.conftest import World

URL = "/api/v1/branding"


def png(width: int = 2, height: int = 2, extra: int = 0) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = struct.pack(">I", zlib.crc32(kind + data))
        return struct.pack(">I", len(data)) + kind + data + crc

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + (chunk(b"tEXt", b"x" * extra) if extra else b"")
        + chunk(b"IDAT", zlib.compress((b"\0" + b"\x10\x20\x80" * width) * height))
        + chunk(b"IEND", b"")
    )


def data_url(data: bytes, kind: str = "image/png") -> str:
    return f"data:{kind};base64,{base64.b64encode(data).decode()}"


BRAND: dict[str, Any] = {
    "display_name": "Example Builders",
    "primary_colour": "#7A1F3D",
    "accent_colour": "#C8641B",
    "typeface": "Poppins",
    "logo": data_url(png()),
}


def brand_of(acx: Acx, h: dict[str, str]) -> Any:
    r = acx.client.get(URL, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["brand"]


def test_a_company_without_a_brand_uses_the_original_look(acx: Acx) -> None:
    assert brand_of(acx, acx.buyer().admin) is None


def test_the_super_admin_saves_and_everybody_in_the_company_sees_it(acx: Acx) -> None:
    b = acx.buyer()
    r = acx.client.put(URL, json=BRAND, headers=b.admin)
    assert r.status_code == 200, r.text
    _, store = acx.member(b, "store_manager")
    seen = brand_of(acx, store)
    assert {k: seen[k] for k in BRAND} == BRAND


def test_another_company_and_the_platform_see_nothing_of_it(acx: Acx) -> None:
    b, other = acx.buyer(), acx.buyer()
    acx.client.put(URL, json=BRAND, headers=b.admin)
    assert brand_of(acx, other.admin) is None
    acx.client.put(URL, json={**BRAND, "display_name": "Other"}, headers=other.admin)
    acx.client.delete(URL, headers=other.admin)
    assert brand_of(acx, b.admin)["display_name"] == "Example Builders"
    platform = acx.platform_admin()
    assert acx.client.get(URL, headers=platform).status_code == 404
    assert acx.client.put(URL, json=BRAND, headers=platform).status_code == 404
    acx.client.cookies.clear()
    assert acx.client.get(URL).status_code == 401


def test_a_vendor_has_no_brand_screen(world: World) -> None:
    vendor = world.user(world.org(OrgKind.VENDOR), "organisations.configure")
    assert world.client.get(URL, headers=vendor).status_code == 404
    assert world.client.put(URL, json=BRAND, headers=vendor).status_code == 404


@pytest.mark.parametrize("role", ["ceo", "department_head", "procurement_manager", "store_manager"])
def test_only_the_super_admin_changes_it(acx: Acx, role: str) -> None:
    b = acx.buyer()
    _, h = acx.member(b, role)
    assert acx.client.put(URL, json=BRAND, headers=h).status_code == 403
    assert acx.client.delete(URL, headers=h).status_code == 403
    assert brand_of(acx, b.admin) is None


def test_saving_again_replaces_it_and_the_logo_can_be_taken_away(acx: Acx) -> None:
    b = acx.buyer()
    acx.client.put(URL, json=BRAND, headers=b.admin)
    acx.client.put(
        URL,
        json={"primary_colour": "#0b2a4a", "accent_colour": "#0E9F6E", "typeface": "Inter"},
        headers=b.admin,
    )
    seen = brand_of(acx, b.admin)
    assert (seen["display_name"], seen["logo"]) == (None, None)
    assert seen["primary_colour"] == "#0B2A4A"  # kept in one form


def test_restoring_brings_the_original_back_and_both_are_in_the_activity_log(acx: Acx) -> None:
    b = acx.buyer()
    acx.client.put(URL, json=BRAND, headers=b.admin)
    for _ in range(2):  # the second one has nothing to do
        assert acx.client.delete(URL, headers=b.admin).json() == {"brand": None}
    assert brand_of(acx, b.admin) is None
    log = [(a, d) for a, d in acx.audit(b.org_id) if a.startswith("branding.")]
    assert sorted(a for a, _ in log) == ["branding.applied", "branding.restored"]
    applied = dict(log)["branding.applied"]
    assert applied["primary_colour"] == "#7A1F3D"
    assert applied["logo"] is True  # that there is one, never the picture itself


@pytest.mark.parametrize(
    "wrong",
    [
        {"primary_colour": "red"},
        {"primary_colour": "#12345"},
        {"accent_colour": "#0E9F6E;} body{display:none"},
        {"accent_colour": "#0E9F6E\n"},
        {"typeface": "Comic Sans MS"},
        {"display_name": "x" * 41},
        {"display_name": "Exa\u202emple"},
        {"something_else": 1},
        {"logo": "https://example.test/logo.png"},
        {"logo": data_url(b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml")},
        {"logo": data_url(b"<script>alert(1)</script>")},
        {"logo": data_url(png() + b"<script>alert(1)</script>")},
        {"logo": "data:image/png;base64,not-base-64!"},
        {"logo": data_url(png(width=5000))},
        {"logo": data_url(png(extra=MAX_LOGO_BYTES))},
    ],
)
def test_what_cannot_be_used_is_refused_and_changes_nothing(
    acx: Acx, wrong: dict[str, Any]
) -> None:
    b = acx.buyer()
    assert acx.client.put(URL, json={**BRAND, **wrong}, headers=b.admin).status_code == 422
    assert brand_of(acx, b.admin) is None


def test_every_typeface_in_the_list_can_be_saved(acx: Acx) -> None:
    b = acx.buyer()
    for name in TYPEFACES:
        r = acx.client.put(URL, json={**BRAND, "typeface": name}, headers=b.admin)
        assert r.json()["brand"]["typeface"] == name
