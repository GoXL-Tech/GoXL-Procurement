"""Several items bought together: one form, one approval worth all of it, one quote form for
each vendor, and an order for every item from whoever was chosen for it."""

from __future__ import annotations

import uuid
from typing import Any

from app.core.sheets import read_workbook
from app.modules.quotations.service import _shared
from app.platform.relay.public import drain
from tests.access_harness import Acx
from tests.test_purchase_links import Bought
from tests.test_quotations import DEADLINE
from tests.test_rfq import SOON


class Together(Bought):
    """A form for cement, sand and steel, and the two vendors of the earlier purchase."""

    def __init__(self, acx: Acx) -> None:
        super().__init__(acx)
        self.a, self.b = self.q.vendor_a, self.q.vendor_b
        self.items = {"cement": self.r.item_id}
        for name, rate in (("sand", 160_000), ("steel", 6_000_000)):
            code = f"{name[:3].upper()}-{uuid.uuid4().hex[:5]}"
            made = self.call(
                "POST",
                "materials/items",
                json={"item_code": code, "description": name, "uom": "MT"},
                ok=201,
            )
            self.items[name] = made["id"]
            r = self.call(
                "PUT",
                f"materials/projects/{self.r.project_id}/items/{made['id']}",
                json={"capex_rate_paise": rate, "approved_qty": "1000"},
            )
            assert r.status_code in (200, 201), r.text

    def form(self, **quantities: str) -> Any:
        lines = [
            {"kind": "material", "item_id": self.items[name], "quantity": qty}
            for name, qty in quantities.items()
        ]
        body = {"project_id": self.r.project_id, "required_by": SOON, "lines": lines}
        return self.call("POST", "requisitions/package", self.r.raiser, json=body)

    def approved(self, **quantities: str) -> list[dict[str, Any]]:
        made = self.form(**quantities)
        assert made.status_code == 201, made.text
        rows: list[dict[str, Any]] = made.json()
        self.call("POST", f"requisitions/{rows[1]['id']}/submit", self.r.raiser, ok=200)
        view = self.call("GET", f"requisitions/{rows[2]['id']}", ok=200)
        self.q.decide(view["approval"]["id"])
        return rows

    def sent(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        made: list[dict[str, Any]] = self.call(
            "POST",
            "rfq/package",
            json={
                "requisition_ids": [r["id"] for r in rows],
                "vendor_org_ids": [str(self.a.org_id), str(self.b.org_id)],
                "quotation_deadline": DEADLINE,
            },
            ok=201,
        )
        self.call("POST", f"rfq/{made[1]['id']}/release", json={}, ok=200)
        drain()
        return made

    def quote(self, vendor: Any, rates: dict[str, int], **over: Any) -> Any:
        lines = [
            {"rfq_id": rfq, "basic_rate_paise": rate, "gst_bp": 1800} for rfq, rate in rates.items()
        ]
        terms = {
            "delivery_days": 10,
            "validity_days": 30,
            "technical_compliance": "compliant",
            "credit_days": 30,
        }
        return self.call(
            "POST", "quotations/package/quote", vendor.h, json={"lines": lines, **terms, **over}
        )


def test_a_form_of_several_items_is_approved_as_one(acx: Acx) -> None:
    t = Together(acx)
    twice = t.call(
        "POST",
        "requisitions/package",
        t.r.raiser,
        json={
            "project_id": t.r.project_id,
            "required_by": SOON,
            "lines": [{"kind": "material", "item_id": t.items["sand"], "quantity": "1"}] * 2,
        },
    )
    assert twice.status_code == 409 and "twice" in twice.text
    before = len(t.call("GET", "requisitions", ok=200))
    over = t.form(sand="5", steel="1001")
    assert over.status_code == 409 and "item 2" in over.text
    assert len(t.call("GET", "requisitions", ok=200)) == before  # nothing was written

    rows = t.approved(cement="100", sand="50", steel="10")
    seen = [t.call("GET", f"requisitions/{r['id']}", ok=200) for r in rows]
    assert {s["status"] for s in seen} == {"approved"}
    assert len({s["approval"]["id"] for s in seen}) == 1
    worth = 100 * 41_050 + 50 * 160_000 + 10 * 6_000_000
    assert seen[0]["approval"]["amount_paise"] == worth
    assert [p["number"] for p in seen[1]["package"]] == [r["number"] for r in rows]


def test_items_bought_together_become_an_order_each(acx: Acx) -> None:
    t = Together(acx)
    cement, sand, steel = (r["id"] for r in t.sent(t.approved(cement="100", sand="50", steel="10")))
    invited = [n for n in t.titles(t.a.h) if n.startswith("New RFQ")]
    assert len(invited) == 2  # the earlier purchase, and one message for these three

    freight = 1_000_001
    a = t.quote(t.a, {cement: 40_000, sand: 150_000, steel: 5_900_000}, freight_paise=freight)
    assert a.status_code == 201, a.text
    landed = sum(q["landed_value_paise"] - q["basic_value_paise"] for q in a.json())
    assert landed == freight
    b = t.quote(t.b, {sand: 120_000, steel: 5_950_000})  # no cement
    assert b.status_code == 201, b.text

    found = t.call("GET", f"quotations/rfqs/{sand}/package", ok=200)
    assert [v["items"] for v in found["vendors"]] == [3, 2]
    lowest = {
        i["rfq"]["id"]: next(q for q in i["quotes"] if q["rank"] == 1) for i in found["items"]
    }
    assert lowest[sand]["vendor_org_id"] == str(t.b.org_id)
    assert found["lowest_value_paise"] == sum(q["landed_value_paise"] for q in lowest.values())

    picks = {rfq: q["id"] for rfq, q in lowest.items()}
    short = t.call("POST", "quotations/package/award", json={"picks": picks})
    assert short.status_code == 409 and "justification" in short.text  # one quote for cement
    awards = t.call(
        "POST",
        "quotations/package/award",
        json={"picks": picks, "below_min_quotes_reason": "only one makes it"},
        ok=201,
    )
    request = {w["approval_request_id"] for w in awards}
    assert len(request) == 1 and len({w["approval_id"] for w in awards}) == 3
    approval = t.call("GET", f"approvals/{next(iter(request))}", ok=200)
    assert approval["amount_paise"] == found["lowest_value_paise"]

    t.q.decide(next(iter(request)))
    drain()
    orders = {o["rfq_id"]: o for o in t.o.orders().json() if o["rfq_id"] in picks}
    assert {r: o["vendor_org_id"] for r, o in orders.items()} == {
        r: q["vendor_org_id"] for r, q in lowest.items()
    }

    # One order cancelled: only its own award goes, and that item can be awarded again.
    assert t.o.cancel(orders[sand]["id"], reason="late").status_code == 200
    after = {
        r: t.call("GET", f"quotations/rfqs/{r}/award", ok=200)["status"]
        for r in (cement, sand, steel)
    }
    assert after == {cement: "approved", sand: "withdrawn", steel: "approved"}


def test_an_amount_is_shared_by_value_and_adds_up() -> None:
    from decimal import Decimal

    for total in (0, 1, 100, 1_000_001):
        parts = _shared(total, [Decimal(1), Decimal(1), Decimal(1), Decimal(7)])
        assert sum(parts) == total and min(parts) >= 0
    assert _shared(10, [Decimal(0), Decimal(0)]) == [5, 5]


# -- what the screens around a purchase ask for -----------------------------------------------


def test_a_requisition_shows_how_far_it_has_come(acx: Acx) -> None:
    b = Bought(acx)
    mine = b.call("GET", "requisitions", b.r.raiser, ok=200)
    assert mine[0]["stage"]["what"] == "order" and mine[0]["stage"]["status"] == "issued"
    steps = b.call("GET", f"requisitions/{mine[0]['id']}", b.r.raiser, ok=200)["steps"]
    assert [(s["what"], s["status"]) for s in steps] == [
        ("rfq", "open"),
        ("award", "approved"),
        ("order", "issued"),
    ]
    assert not any("paise" in key for s in steps for key in s)


def test_requisitions_are_found_and_the_urgent_come_first(acx: Acx) -> None:
    t = Together(acx)
    body = {"project_id": t.r.project_id, "required_by": SOON, "kind": "small_store"}
    for name, priority in (("Gloves 50% cotton", "critical"), ("Tape", "normal")):
        line = {"description": name, "uom": "nos", "quantity": "5", "priority": priority}
        line["estimated_rate_paise"] = 1000  # type: ignore[assignment]
        t.call("POST", "requisitions", t.r.raiser, json={**body, **line}, ok=201)
    found = t.call("GET", "requisitions", params={"search": "50%"}, ok=200)
    assert [r["description"] for r in found] == ["Gloves 50% cotton"]
    assert t.call("GET", "requisitions", params={"search": "5_%"}, ok=200) == []
    first = t.call("GET", "requisitions", params={"urgent_first": True}, ok=200)[0]
    assert first["priority"] == "critical"
    small = t.call("GET", "requisitions/small-items", ok=200)
    assert [s["description"] for s in small] == ["Gloves 50% cotton", "Tape"]

    path = f"requisitions/before-asking?project_id={t.r.project_id}&item_id={t.r.item_id}"
    told = t.call("GET", path, t.r.raiser, ok=200)
    assert float(told["left"]) == 6000 and float(told["on_hand"]) == 0


def test_a_vendor_is_asked_about_its_quote_and_answers_once(acx: Acx) -> None:
    t = Together(acx)
    _, sand, steel = (r["id"] for r in t.sent(t.approved(cement="100", sand="50", steel="10")))
    listed = {r["id"]: r for r in t.call("GET", "rfq", ok=200)}
    assert (listed[sand]["vendors_asked"], listed[sand]["vendors_quoted"]) == (2, 0)
    quoted = t.quote(t.a, {sand: 150_000, steel: 5_900_000}).json()[0]["id"]
    seen = t.call("GET", f"rfq/{sand}", ok=200)["vendors"]
    assert {v["vendor_org_id"]: v["quoted"] for v in seen} == {
        str(t.a.org_id): True,
        str(t.b.org_id): False,
    }

    path = f"quotations/rfqs/{sand}/questions"
    asked = t.call("POST", path, json={"quotation_id": quoted, "question": "Is it washed?"}, ok=201)
    drain()
    assert any("asks about your quotation" in x for x in t.titles(t.a.h))
    assert t.call("GET", "quotations/questions/mine", t.b.h, ok=200) == []
    answer = f"quotations/questions/{asked['id']}/answer"
    assert t.call("POST", answer, t.b.h, json={"answer": "No"}).status_code == 404
    t.call("POST", answer, t.a.h, json={"answer": "Yes, twice"}, ok=200)
    assert t.call("POST", answer, t.a.h, json={"answer": "No"}).status_code == 409
    drain()
    statement = t.call("GET", f"quotations/rfqs/{sand}/comparison", ok=200)
    assert [q["answer"] for q in statement["questions"]] == ["Yes, twice"]
    assert any("answered your question" in x for x in t.titles())

    # Only who has not quoted is reminded.
    t.call("POST", f"rfq/{sand}/remind", ok=200)
    drain()
    waiting = "is waiting for your quotation"
    assert any(waiting in x for x in t.titles(t.b.h))
    assert not any(waiting in x for x in t.titles(t.a.h))

    sheet = t.call("GET", f"quotations/rfqs/{sand}/comparison.xlsx")
    sheets = dict(read_workbook(sheet.content))
    assert sheets["All items"][0][4] and len(sheets) == 4
