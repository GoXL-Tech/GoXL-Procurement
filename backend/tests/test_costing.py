"""Cost & Margin Control: from a BOQ file to a project, its limits, rules and revisions.

One small BOQ is used throughout, so that the figures can be followed by hand.
"""

from __future__ import annotations

import io
import uuid
import zipfile
from decimal import Decimal
from typing import Any
from xml.sax.saxutils import escape

import pytest

from app.core.principal import OrgKind
from app.core.sheets import read_workbook
from app.modules.costing import engine, reader, rules
from app.platform.relay.public import drain
from tests.access_harness import Acx, Buyer
from tests.conftest import Org

API = "/api/v1/costing"
HEAD = ["Item", "Description", "Unit", "Qty", "Rate", "Amount"]
ROWS = [
    ["Civil Works BOQ"],
    [],
    HEAD,
    ["A", "CONCRETE WORK"],
    ["1", "Providing and laying RCC M25 grade concrete in footings", "Cum", 100, 8000, 800000],
    ["2", "Providing and fixing TMT reinforcement Fe500D", "MT", 10, 90000, 900000],
    ["3", "Earth work excavation in ordinary soil", "Cum", 500, 300, 150000],
]


def xlsx(sheets: dict[str, list[list[Any]]]) -> bytes:
    """A small workbook, blank rows left out of the file as Excel does."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        names = "".join(
            f'<sheet name="{escape(n)}" sheetId="{i}" r:id="rId{i}"/>'
            for i, n in enumerate(sheets, 1)
        )
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{main}" xmlns:r="{rel}"><sheets>{names}</sheets></workbook>',
        )
        links = "".join(
            f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml"/>'
            for i in range(1, len(sheets) + 1)
        )
        z.writestr("xl/_rels/workbook.xml.rels", f"<Relationships>{links}</Relationships>")
        for i, rows in enumerate(sheets.values(), 1):
            body = ""
            for r, row in enumerate(rows, 1):
                cells = "".join(
                    f'<c r="{chr(65 + c)}{r}"><v>{v}</v></c>'
                    if isinstance(v, int | float)
                    else f'<c r="{chr(65 + c)}{r}" t="inlineStr"><is><t>{escape(v)}</t></is></c>'
                    for c, v in enumerate(row)
                )
                body += f'<row r="{r}">{cells}</row>' if cells else ""
            z.writestr(
                f"xl/worksheets/sheet{i}.xml",
                f'<worksheet xmlns="{main}"><sheetData>{body}</sheetData></worksheet>',
            )
    return out.getvalue()


@pytest.fixture
def buyer(acx: Acx) -> Buyer:
    b = acx.buyer()
    acx.world.entitle(
        Org(b.org_id, OrgKind.BUYER),
        "costing.control",
        "costing.rules",
        "costing.revisions",
        "capex.setup",
        "materials.catalogue",
        "services.catalogue",
    )
    return b


class Site:
    def __init__(self, acx: Acx, b: Buyer) -> None:
        self.acx, self.b = acx, b
        self.code = f"P{uuid.uuid4().hex[:6].upper()}"
        self.project = ""

    def call(self, method: str, path: str, want: int = 200, as_: Any = None, **kw: Any) -> Any:
        r = self.acx.client.request(
            method,
            path if path.startswith("/api") else API + path,
            headers=as_ or self.b.admin,
            **kw,
        )
        assert r.status_code == want, r.text
        return r.json() if r.content else None

    def role(self, role: str) -> dict[str, str]:
        user, email = self.acx.user(self.b.org_id)
        self.acx.grant_role(self.b.org_id, user, role)
        return self.acx.login(email)

    def upload(self, rows: list[list[Any]]) -> Any:
        return self.call(
            "POST", "/drafts", 201, files={"file": ("Site BOQ.xlsx", xlsx({"C": rows}))}
        )

    def create(self, draft: dict[str, Any]) -> Any:
        made = self.call(
            "POST",
            f"/drafts/{draft['id']}/project",
            201,
            json={
                "code": self.code,
                "name": "Shed",
                "business_model": "epc",
                "duration_months": 6,
                "start_date": "2027-01-04",
            },
        )
        self.project = made["project_id"]
        drain()
        return made

    def costs(self) -> Any:
        return self.call("GET", f"/projects/{self.project}")

    def masters(self) -> list[dict[str, Any]]:
        q = {"project_id": self.project}
        for m in ("materials", "services"):
            self.call("POST", f"/api/v1/{m}/boq-proposals/accept-all", params=q)
        return self.lines()

    def lines(self) -> list[dict[str, Any]]:
        return [
            x
            for m in ("materials", "services")
            for x in self.call("GET", f"/api/v1/{m}/projects/{self.project}/items")
        ]


@pytest.fixture
def site(acx: Acx, buyer: Buyer) -> Site:
    return Site(acx, buyer)


def test_every_sheet_is_read_and_rows_keep_their_numbers() -> None:
    book = read_workbook(xlsx({"One": ROWS, "Two & more": [["x"]]}))
    assert [name for name, _ in book] == ["One", "Two & more"]
    assert book[0][1][1] == []
    found = reader.read_sheets(book)
    assert [(x["code"], x["unit"], x["quantity"], x["row"]) for x in found["lines"]] == [
        ("1", "cum", Decimal(100), 5),
        ("2", "MT", Decimal(10), 6),
        ("3", "cum", Decimal(500), 7),
    ]


def test_plaster_on_a_brick_wall_is_plaster() -> None:
    wall = reader.estimate("Brick wall, 115 mm thick, with plaster", "sqm")
    plaster = reader.estimate("12 mm cement plaster on brick work", "sqm")
    assert plaster == reader.estimate("Ceiling plaster", "sqm") != wall


def test_boq_to_project_to_masters(site: Site) -> None:
    draft = site.upload(ROWS)
    assert draft["totals"]["value_paise"] == 18_50_000_00
    site.create(draft)
    costs = site.costs()
    # A limit never lets the project earn less than its margin.
    spend = sum(i["limit_value_paise"] for i in costs["items"])
    assert 0 < spend <= 18_50_000_00 / (1.05 * 1.08 * 1.15) + 10_000_00
    plan = site.call("GET", f"/api/v1/capex/projects/{site.project}/plan")
    assert plan["tender_value_paise"] == spend
    kept = site.masters()
    assert {x["item_code"] if "item_code" in x else x["service_code"] for x in kept} == {
        i["code"] for i in costs["items"]
    }


def test_own_cost_moves_the_limit_and_the_master_follows(site: Site) -> None:
    site.create(site.upload(ROWS))
    site.masters()
    before = {x["id"]: x["capex_rate_paise"] for x in site.lines()}
    line = next(x for x in site.costs()["lines"] if x["code"] == "2")
    site.call(
        "PATCH",
        f"/projects/{site.project}/lines/{line['id']}",
        json={"margin_percent": "40"},
    )
    drain()
    after = {x["id"]: x["capex_rate_paise"] for x in site.lines()}
    assert before.keys() == after.keys()
    assert any(after[k] < before[k] for k in before)


def test_a_revision_waits_for_somebody_else(site: Site) -> None:
    site.create(site.upload(ROWS))
    revised = [*ROWS[:4], [*ROWS[4][:3], 150, 8000, 1200000], *ROWS[5:6]]
    engineer = site.role("project_manager")
    sent = site.call(
        "POST",
        f"/projects/{site.project}/revisions",
        201,
        files={"file": ("rev1.xlsx", xlsx({"C": revised}))},
    )
    assert sorted(c["kind"] for c in sent["changes"]) == ["changed", "removed"]
    assert sent["impact_paise"] == 4_00_000_00 - 1_50_000_00
    assert site.costs()["totals"]["value_paise"] == 18_50_000_00
    site.call(
        "POST", f"/revisions/{sent['id']}/decision", 404, as_=engineer, json={"approve": True}
    )
    site.call("POST", f"/revisions/{sent['id']}/decision", json={"approve": True})
    assert site.costs()["totals"]["value_paise"] == 21_00_000_00


def test_an_agreed_rule_changes_the_cost_and_a_proposed_one_does_not(site: Site) -> None:
    site.create(site.upload(ROWS))
    before = site.costs()["totals"]["cost_paise"]
    store = site.role("store_manager")
    rule = site.call("POST", "/rules/read", json={"text": "Add 5% wastage on concrete"})
    assert rule == {"kind": "waste", "amount": "5", "words": "concrete"}
    made = site.call("POST", "/rules", 201, as_=store, json=rule)
    assert made["status"] == "proposed"
    assert site.costs()["totals"]["cost_paise"] == before
    site.call("POST", "/rules", 403, as_=store, json={**rule, "agree": True})
    site.call("POST", f"/rules/{made['id']}/decision", json={"status": "agreed"})
    assert site.costs()["totals"]["cost_paise"] > before


@pytest.mark.parametrize(
    ("said", "want"),
    [
        (
            "For every 1 cum of concrete add 0.5 kg of admixture at 60",
            {"kind": "use", "unit": "cum", "words": "concrete", "amount": "0.5",
             "item_unit": "kg", "item": "admixture", "rate_paise": 6000},
        ),
        (
            "Do not buy cement above Rs 380 per bag",
            {"kind": "price", "words": "cement", "rate_paise": 38000, "unit": "Bag"},
        ),
        ("Buy TMT steel only from Tata", {"kind": "vendor", "words": "TMT steel", "vendor": "Tata"}),  # noqa: E501
        ("Check the test certificate", {"kind": "note", "note": "Check the test certificate",
                                        "words": ""}),
    ],
)  # fmt: skip
def test_plain_sentences(said: str, want: dict[str, Any]) -> None:
    got = rules.read_sentence(said)
    assert {k: str(v) for k, v in got.items()} == {k: str(v) for k, v in want.items()}


def test_costs_are_open_only_to_their_roles(site: Site) -> None:
    site.create(site.upload(ROWS))
    site.call("GET", f"/projects/{site.project}", 403, as_=site.role("procurement_officer"))
    site.call("GET", "/drafts", 403, as_=site.role("procurement_manager"))
    assert site.call("GET", f"/projects/{site.project}", as_=site.role("procurement_manager"))
    other = Site(site.acx, site.acx.buyer())
    site.acx.world.entitle(Org(other.b.org_id, OrgKind.BUYER), "costing.control")
    other.call("GET", f"/projects/{site.project}", 404)


def test_engine_rounds_to_whole_paise() -> None:
    line = {**reader.read_text_lines(["1 Brick work in cement mortar 1:6 10 cum 5500"])["lines"][0],
            "id": str(uuid.uuid4())}  # fmt: skip
    got = engine.to_buy([line], {"overhead_percent": "5", "establishment_percent": "8",
                                 "margin_percent": "15"}, [])  # fmt: skip
    assert all(isinstance(i["limit_rate_paise"], int) for i in got)
