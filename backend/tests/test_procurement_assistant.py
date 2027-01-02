"""AI Procurement Assistant: what it answers, and above all what it must not.

The records are real ones - a requisition, an RFQ, quotes and an order raised the only way
they can be - because the promise under test is about other modules' data: the assistant
must never show a person what those modules' own screens would not.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

import pytest
from sqlalchemy import text

from app.core.db import owner_engine
from app.core.principal import OrgKind
from app.core.registry_state import get_registry
from app.modules.procurement_assistant.public import SOURCES, doors, wired
from app.modules.procurement_assistant.questions import ABSENT, INSTRUCTION, QUESTIONS
from tests.access_harness import Acx, put
from tests.conftest import Org, World
from tests.test_bulk_orders import Desk
from tests.test_invoices import Billing
from tests.test_market_rates import load, wpi_csv
from tests.test_planner import Planning
from tests.test_purchase_orders import Ordered
from tests.test_quotations import Quoting
from tests.test_receiving_part2 import Works
from tests.test_rfq import Ready

A = "/api/v1/assistant"
CAP = "procurement_assistant.chat"
USE = "procurement_assistant.use"
EVERY_VIEW = (
    "requisitions.view",
    "rfq.view",
    "quotations.view",
    "purchase_orders.view",
    "projects.view",
    "vendors.view",
)


def licensed(acx: Acx, org_id: uuid.UUID, *more: str) -> None:
    acx.world.entitle(Org(org_id, OrgKind.BUYER), CAP, *more)


def ask(acx: Acx, h: dict[str, str], question: str | None = None, **body: Any) -> dict[str, Any]:
    r = acx.client.post(f"{A}/ask", json={"text": question, **body}, headers=h)
    assert r.status_code == 200, r.text
    return dict(r.json())


def person(acx: Acx, ready: Ready, *perms: str) -> tuple[uuid.UUID, dict[str, str]]:
    uid, h = acx.member(ready.buyer)
    assert put(acx, ready.h, f"users/{uid}/overrides", {"grant": [USE, *perms]}) == 204
    return uid, h


def on_the_project(acx: Acx, ready: Ready, uid: uuid.UUID) -> None:
    r = acx.client.post(
        f"/api/v1/projects/{ready.project_id}/team",
        json={"user_id": str(uid), "project_role": "engineer_in_charge"},
        headers=ready.h,
    )
    assert r.status_code == 204, r.text


def make_late(po_id: str, days: int = 5) -> None:
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE purchase_orders SET issued_at = now() - interval '60 days',"
                " delivery_due = current_date - :d WHERE id = :p"
            ),
            {"d": days, "p": po_id},
        )


@pytest.fixture
def ready(acx: Acx) -> Ready:
    made = Ready(acx)
    licensed(acx, made.buyer.org_id)
    return made


@pytest.fixture
def quoting(acx: Acx) -> Quoting:
    made = Quoting(acx)
    licensed(acx, made.ready.buyer.org_id)
    return made


@pytest.fixture
def ordered(acx: Acx) -> Ordered:
    made = Ordered(acx)
    licensed(acx, made.ready.buyer.org_id)
    return made


def test_a_named_vendor_is_known_even_with_nothing_bought_then() -> None:
    from app.modules.procurement_assistant.questions import Ask, _vendors_named

    def asked(words: str) -> set[str]:
        ask_ = Ask(None, words, None, dt.date(2027, 1, 2))  # type: ignore[arg-type]
        return _vendors_named(ask_, {"Narmada Ispat Ltd", "Shree Steel", "Shree Drives"})

    assert asked("What did we buy in 2025 from Narmada?") == {"Narmada Ispat Ltd"}
    assert asked("bought from shree") == {"Shree Steel", "Shree Drives"}
    assert asked("What did we buy last year?") == set()


# -- understanding the question ---------------------------------------------------------------


@pytest.mark.parametrize("question", QUESTIONS, ids=lambda q: q.id)
def test_every_suggested_question_means_exactly_itself(question: Any) -> None:
    """A suggestion typed instead of tapped must reach the same answer."""
    assert [q.id for q in QUESTIONS if q.pattern.search(question.text)] == [question.id]
    assert not [k for k, (p, _) in ABSENT.items() if p and p.search(question.text)]
    assert not INSTRUCTION.search(question.text)


def test_the_gate_on_each_source_is_the_owning_modules_own(acx: Acx) -> None:
    """A permission misspelt here would close a source for ever; one of another module's
    would open it to the wrong people."""
    registry = get_registry()
    known = registry.permissions()
    assert set(wired()) == set(SOURCES)
    for name, source in wired().items():
        if source.capability is None:
            continue
        module = registry.module_of(source.capability)
        prefix = source.capability.split(".")[0]
        assert source.permissions, name
        for permission in source.permissions:
            assert permission in known, (name, permission)
            assert permission.startswith(f"{prefix}."), (name, permission, module)


@pytest.mark.parametrize(
    "words",
    [
        "Send a reminder to every vendor with a delayed delivery",
        "please approve the pending approvals",
        "Can you cancel the late orders",
    ],
)
def test_an_instruction_is_refused_not_answered(acx: Acx, ready: Ready, words: str) -> None:
    reply = ask(acx, ready.h, words)["reply"]
    assert (reply["outcome"], reply["answer"]) == ("refused", None)


@pytest.mark.parametrize("words", ["order status", "Release date of the RFQ?"])
def test_a_question_that_starts_like_an_instruction_is_not_one(words: str) -> None:
    assert not INSTRUCTION.search(words)


def test_words_it_does_not_know_are_not_guessed_at(acx: Acx, ready: Ready) -> None:
    reply = ask(acx, ready.h, "Write me a poem about cement")["reply"]
    assert (reply["outcome"], reply["answer"]) == ("needs_ai", None)
    assert reply["label"] == "deterministic"


def test_words_that_fit_two_questions_ask_which(acx: Acx, ready: Ready) -> None:
    reply = ask(acx, ready.h, "urgent approvals")["reply"]
    assert (reply["outcome"], reply["answer"]) == ("unclear", None)
    assert {c["id"] for c in reply["candidates"]} == {"urgent", "approvals"}


@pytest.mark.parametrize(
    ("words", "question", "summary"),
    [
        ("What is the depreciation on our assets?", "assets", "0 assets"),
        ("What did we buy in 2025?", "past_purchases", "0 purchases in 2025."),
        ("what was bought in Q2 2025", "past_purchases", "0 purchases in quarter 2 of 2025."),
        ("What must we pay this week?", "due_this_week", "0 bills to pay"),
        ("tax by HSN 7214", "hsn_codes", "0 HSN / SAC codes"),
        ("project summary", "project_summary", "1 project;"),
    ],
)
def test_questions_about_the_past_assets_dues_and_projects(
    acx: Acx, ready: Ready, words: str, question: str, summary: str
) -> None:
    licensed(
        acx,
        ready.buyer.org_id,
        "payables.ledger",
        "inventory.core",
        "capex.setup",
        "materials.catalogue",
        "quotations.core",
        "purchase_orders.core",
        "reporting.insights",
    )
    opens = ("payables.view", "payables.gst.view", "inventory.view", "capex.view")
    _, h = person(acx, ready, *opens, "reporting.view", "projects.view_all")
    reply = ask(acx, h, words)["reply"]
    assert reply["outcome"] == "answered", reply
    assert reply["answer"]["question"]["id"] == question
    assert reply["message"].startswith(summary), reply["message"]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"text": "x", "question_id": "urgent"},
        {"question_id": "made_up"},
        {"text": "   "},
        {"text": "x" * 1001},
        {"text": "a\u0000b"},
    ],
)
def test_a_malformed_request_is_refused(acx: Acx, ready: Ready, body: dict[str, Any]) -> None:
    assert acx.client.post(f"{A}/ask", json=body, headers=ready.h).status_code == 422


# -- the answers ------------------------------------------------------------------------------


def test_a_requisition_is_pending_until_it_is_ordered(acx: Acx) -> None:
    q = Quoting(acx)
    licensed(acx, q.ready.buyer.org_id)
    answer = ask(acx, q.h, "Which materials are pending procurement?")["reply"]["answer"]
    assert answer["total_rows"] == 1
    row = answer["rows"][0]
    assert (row["requisition_status"], row["rfq_status"]) == ("approved", "open")
    assert row["project"].startswith("EPC-")

    q.order_rule()
    q.quote(q.vendor_a, basic_rate_paise=40_000)
    q.quote(q.vendor_b, basic_rate_paise=50_000)
    award = q.award(q.rank(1)).json()
    acx.world.entitle(Org(q.ready.buyer.org_id, OrgKind.BUYER), "purchase_orders.core")
    assert ask(acx, q.h, question_id="pending_procurement")["reply"]["answer"]["total_rows"] == 1
    q.decide(award["approval_id"])
    assert ask(acx, q.h, question_id="pending_procurement")["reply"]["answer"]["total_rows"] == 0


def test_quotes_over_the_capex_rate_and_the_lowest_one(acx: Acx, quoting: Quoting) -> None:
    quoting.quote(quoting.vendor_a, basic_rate_paise=40_000, freight_paise=0)
    quoting.quote(quoting.vendor_b, basic_rate_paise=50_000, freight_paise=0)
    statement = {q["rank"]: q for q in quoting.comparison().json()["quotes"]}

    over = ask(acx, quoting.h, question_id="over_capex")["reply"]["answer"]
    capex = quoting.comparison().json()["references"]["capex_rate_paise"]
    expected = [q for q in statement.values() if q["landed_rate_paise"] > capex]
    assert expected and len(expected) < 2, "the fixture must have one on each side"
    assert [r["landed_rate_paise"] for r in over["rows"]] == [expected[0]["landed_rate_paise"]]
    assert over["rows"][0]["over_by_paise"] == expected[0]["landed_rate_paise"] - capex

    low = ask(acx, quoting.h, "who is cheapest?")["reply"]["answer"]
    assert low["question"]["id"] == "lowest_landed"
    assert low["rows"][0]["landed_rate_paise"] == statement[1]["landed_rate_paise"]
    assert low["rows"][0]["vendor"]
    assert "recommendation" in {n["id"] for n in low["not_available"]}


def test_an_rfq_waits_until_every_invited_vendor_has_quoted(acx: Acx, quoting: Quoting) -> None:
    def waiting() -> dict[str, Any]:
        return dict(ask(acx, quoting.h, question_id="no_quotations")["reply"]["answer"])

    assert waiting()["figures"] == {"rfqs": 1, "with_no_quotation": 1}
    quoting.quote(quoting.vendor_a)
    assert waiting()["figures"] == {"rfqs": 1, "with_no_quotation": 0}
    quoting.quote(quoting.vendor_b)
    assert waiting()["figures"] == {"rfqs": 0, "with_no_quotation": 0}


def test_the_order_questions(acx: Acx, ordered: Ordered) -> None:
    po = ordered.only()
    h = ordered.h
    unack = ask(acx, h, "Which POs are pending acknowledgement?")["reply"]["answer"]
    assert [r["order"] for r in unack["rows"]] == [po["number"]]
    assert unack["figures"]["value_paise"] == po["total_paise"]

    assert ask(acx, h, question_id="late_deliveries")["reply"]["answer"]["total_rows"] == 0
    make_late(po["id"])
    late = ask(acx, h, "Which vendors have delayed deliveries?")["reply"]["answer"]
    assert (late["rows"][0]["days_late"], bool(late["rows"][0]["vendor"])) == (5, True)

    money = ask(acx, h, question_id="committed")["reply"]["answer"]
    assert money["figures"]["committed_paise"] == 160_000_000, "before GST"


def test_the_saving_is_the_planned_one_and_only_on_their_projects(acx: Acx, ready: Ready) -> None:
    licensed(acx, ready.buyer.org_id, "capex.setup")
    with owner_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO capex_plans (id, org_id, project_id, tender_value_paise,"
                " target_saving_bp, capex_budget_paise, planned_saving_paise)"
                " VALUES (:i, :o, :p, 1000000, 1000, 900000, 100000)"
            ),
            {"i": uuid.uuid4(), "o": ready.buyer.org_id, "p": ready.project_id},
        )
    reply = ask(acx, ready.h, "What is our total procurement savings?")["reply"]
    assert reply["answer"]["figures"] == {
        "planned_saving_paise": 100000,
        "achieved_saving_paise": None,
    }
    # Reporting is not bought here: what was achieved is absent, never a zero.
    assert "savings_achieved" in {n["id"] for n in reply["answer"]["not_available"]}

    # `capex.plans` returns the whole company's, so the scope has to be applied here.
    uid, h = person(acx, ready, "capex.view")
    assert ask(acx, h, question_id="savings")["reply"]["answer"]["rows"] == []
    on_the_project(acx, ready, uid)
    assert len(ask(acx, h, question_id="savings")["reply"]["answer"]["rows"]) == 1


def test_market_question_answers_for_the_material_named(acx: Acx, ready: Ready) -> None:
    licensed(acx, ready.buyer.org_id, "market_rates.intelligence")
    assert load(acx, wpi_csv()).status_code == 200

    def names(words: str) -> list[str]:
        return [r["name"] for r in ask(acx, ready.h, words)["reply"]["answer"]["rows"]]

    assert names("current market benchmark for cement?") == ["Ordinary Portland cement (OPC)"]
    assert names("market price of diesel") == ["High-speed diesel (HSD)"]
    everything = ask(acx, ready.h, "what does the market look like")["reply"]
    assert everything["answer"]["total_rows"] == 2
    assert "No followed material was named" in everything["message"]


def test_bulk_orders_show_a_site_team_its_own_sites(acx: Acx) -> None:
    desk = Desk(acx)
    licensed(acx, desk.b.org_id)
    order = desk.place()
    assert desk.call_off(order, desk.p1).status_code == 201

    every = ask(acx, desk.manager, "How much of each bulk order has been called off?")
    assert {r["project_id"] for r in every["reply"]["answer"]["rows"]} >= {desk.p1, desk.p2}
    # An engineer-in-charge holds both permissions by default: no override needed here.
    mine = ask(acx, desk.engineer, question_id="bulk_orders")["reply"]["answer"]
    assert [(r["project_id"], r["called_off"]) for r in mine["rows"]] == [(desk.p1, "500.000")]
    assert "projects" not in {n["id"] for n in mine["not_available"]}
    # Without the right to open projects the figures stay and the missing name is explained.
    me = acx.client.get("/api/v1/me/access", headers=desk.engineer).json()["user_id"]
    assert put(acx, desk.b.admin, f"users/{me}/overrides", {"deny": ["projects.view"]}) == 204
    bare = ask(acx, desk.engineer, question_id="bulk_orders")["reply"]["answer"]
    assert "projects" in {n["id"] for n in bare["not_available"]}, "a missing name is explained"


def test_service_orders_and_what_was_billed(acx: Acx) -> None:
    works = Works(acx)
    licensed(acx, works.b.org_id)
    answer = ask(acx, works.b.admin, "How are the work orders doing?")["reply"]["answer"]
    [row] = answer["rows"]
    assert (row["order_no"], row["billed_paise"]) == (works.order["order_no"], 0)
    assert row["vendor"], "the contractor is named"
    assert answer["figures"]["value_paise"] == works.order["value_paise"]


def test_an_invoice_that_fails_the_match_says_why(acx: Acx) -> None:
    bill = Billing(acx)
    licensed(acx, bill.b.org_id)
    made = bill.record(qty="1200", rate=42_000).json()
    assert bill.act(made["id"], "verify").json()["status"] == "mismatch"
    answer = ask(acx, bill.b.admin, "Which invoices fail the 3-way match?")["reply"]["answer"]
    assert answer["figures"]["failed_match"] == 1
    assert "exceeds GRN-accepted qty 1000" in answer["rows"][0]["problems"]
    assert ask(acx, bill.b.admin, question_id="actual_spend")["reply"]["answer"]["rows"] == []


def test_stock_names_the_material_asked_about(acx: Acx) -> None:
    bill = Billing(acx)
    licensed(acx, bill.b.org_id)
    cement = ask(acx, bill.b.admin, "how much cement is in stock?")["reply"]["answer"]
    assert [r["qty"] for r in cement["rows"]] == ["1000.000"]
    # A store in-charge is shown their own store and nobody else's.
    uid, h = acx.member(bill.b, "store_in_charge")
    assert put(acx, bill.b.admin, f"users/{uid}/overrides", {"grant": [USE]}) == 204
    assert ask(acx, h, question_id="stock")["reply"]["answer"]["rows"] == []


def test_planned_material_that_is_late_to_procure(acx: Acx, ready: Ready) -> None:
    licensed(acx, ready.buyer.org_id, "planner.schedule")
    item = acx.client.post(
        "/api/v1/materials/items",
        json={"item_code": "STL-1", "description": "TMT bar 12 mm", "uom": "t"},
        headers=ready.h,
    ).json()
    line = acx.client.put(
        f"/api/v1/materials/projects/{ready.project_id}/items/{item['id']}",
        json={"approved_qty": "50"},
        headers=ready.h,
    ).json()
    made = acx.client.post(
        f"/api/v1/planner/projects/{ready.project_id}/items",
        json={
            "project_line_id": line["id"],
            "quantity": "50",
            "needed_on_site": (dt.date.today() + dt.timedelta(days=10)).isoformat(),
            "lead_time_days": 30,
        },
        headers=ready.h,
    )
    assert made.status_code == 201, made.text
    answer = ask(acx, ready.h, "What does the procurement plan say?")["reply"]["answer"]
    assert [(r["item_code"], r["delay_days"]) for r in answer["rows"]] == [("STL-1", 20)]


def test_each_part_opens_with_its_own_right(acx: Acx) -> None:
    """Bills, tax, invoices, stock and reports are separate rights: one never opens another."""
    bill = Billing(acx)
    caps = ("reporting.insights", "negotiation.core", "services.catalogue", "service_orders.orders")
    licensed(acx, bill.b.org_id, *caps)
    uid, h = acx.member(bill.b, "ceo")
    rights = {
        "payables.view": {"bills", "due_this_week"},
        "payables.gst.view": {"gst", "hsn_codes"},
        "invoices.view": {"invoices", "actual_spend"},
        "inventory.view": {"stock", "assets"},
        "receiving.view": {"expected_deliveries"},
        "service_orders.view": {"service_orders"},
        "negotiation.view": {"negotiations"},
        "reporting.view": {"forecast", "past_purchases"},
        "reporting.reports.view": {"vendor_performance"},
    }
    for right, opened in rights.items():
        deny = [r for r in rights if r != right]
        path = f"users/{uid}/overrides"
        assert put(acx, bill.b.admin, path, {"grant": [USE, right], "deny": deny}) == 204
        offered = acx.client.get(f"{A}/questions", headers=h).json()["questions"]
        mine = {q["id"] for q in offered} & set().union(*rights.values())
        assert mine == opened, right


# -- never what they may not see --------------------------------------------------------------


def test_opening_the_assistant_opens_nothing_else(acx: Acx, ordered: Ordered) -> None:
    """The person is on the project and may use the assistant. They may not open Purchase
    Orders, so the assistant must not tell them about one."""
    uid, h = person(acx, ordered.ready)
    on_the_project(acx, ordered.ready, uid)
    offered = acx.client.get(f"{A}/questions", headers=h).json()["questions"]
    assert [q["id"] for q in offered] == ["approvals"]
    for q in QUESTIONS:
        if q.id != "approvals":
            reply = ask(acx, h, q.text)["reply"]
            assert (reply["outcome"], reply["answer"]) == ("not_open", None), q.id


def test_a_project_they_are_not_on_is_not_there(acx: Acx, ordered: Ordered) -> None:
    uid, h = person(acx, ordered.ready, *EVERY_VIEW)
    number = ordered.only()["number"]
    code = acx.client.get("/api/v1/projects", headers=ordered.h).json()[0]["code"]
    for words in ("Which POs are pending acknowledgement?", f"unacknowledged orders on {code}"):
        out = ask(acx, h, words)
        assert out["reply"]["answer"]["rows"] == []
        # Naming a project they cannot see is not confirmed either.
        assert out["reply"]["answer"]["projects"] is None
        assert "every project you may see" in out["reply"]["answer"]["notes"][0]
        assert number not in str(out)
    r = acx.client.post(
        f"{A}/ask",
        json={"question_id": "committed", "project_id": ordered.ready.project_id},
        headers=h,
    )
    assert r.status_code == 404

    on_the_project(acx, ordered.ready, uid)
    seen = ask(acx, h, f"unacknowledged orders on {code}")["reply"]["answer"]
    assert [r["order"] for r in seen["rows"]] == [number]
    assert seen["projects"] == [code]


def test_a_closed_part_of_an_answer_is_named_not_filled_in(acx: Acx, ordered: Ordered) -> None:
    uid, h = person(acx, ordered.ready, "purchase_orders.view", "projects.view")
    on_the_project(acx, ordered.ready, uid)
    answer = ask(acx, h, question_id="unacknowledged_orders")["reply"]["answer"]
    assert answer["rows"][0]["vendor"] is None
    assert "vendor_names" in {n["id"] for n in answer["not_available"]}


def test_a_module_the_company_has_not_bought_is_not_disclosed(acx: Acx, ordered: Ordered) -> None:
    org = Org(ordered.ready.buyer.org_id, OrgKind.BUYER)
    acx.world.switch_off(org, "purchase_orders.core")
    offered = acx.client.get(f"{A}/questions", headers=ordered.h).json()["questions"]
    assert "unacknowledged_orders" not in {q["id"] for q in offered}
    unlicensed = ask(acx, ordered.h, question_id="unacknowledged_orders")["reply"]

    acx.world.entitle(org, "purchase_orders.core")
    _, h = person(acx, ordered.ready)
    not_permitted = ask(acx, h, question_id="unacknowledged_orders")["reply"]
    assert unlicensed == not_permitted


def test_who_may_open_the_assistant(acx: Acx) -> None:
    b = acx.buyer()
    assert acx.client.get(f"{A}/questions", headers=b.admin).status_code == 404
    licensed(acx, b.org_id)
    assert acx.client.get(f"{A}/questions", headers=b.admin).status_code == 200
    for role, expected in (("project_manager", 200), ("ceo", 403), ("department_head", 403)):
        _, h = acx.member(b, role)
        assert acx.client.get(f"{A}/questions", headers=h).status_code == expected, role


def test_the_super_admin_decides_what_it_can_do_for_each_person(acx: Acx, ordered: Ordered) -> None:
    """Founder, 29 Dec 2026: the assistant can do what its owner's role and
    responsibilities allow, and the Super Admin sets those. A change counts at once, for
    everybody in the role, and an exception for one person beats the role."""
    ready = ordered.ready
    people = [acx.member(ready.buyer, "store_in_charge") for _ in range(2)]
    for uid, _ in people:
        on_the_project(acx, ready, uid)

    def outcomes() -> list[str]:
        return [
            ask(acx, h, question_id="unacknowledged_orders")["reply"]["outcome"] for _, h in people
        ]

    role = "roles/store_in_charge/permissions"
    assert outcomes() == ["answered", "answered"]  # seeing orders comes with the role
    assert put(acx, ready.h, role, {"revoke": ["purchase_orders.view"]}) == 204
    assert outcomes() == ["not_open", "not_open"]
    assert put(acx, ready.h, role, {"grant": ["purchase_orders.view"]}) == 204
    assert outcomes() == ["answered", "answered"]
    exception = f"users/{people[0][0]}/overrides"
    assert put(acx, ready.h, exception, {"deny": ["purchase_orders.view"]}) == 204
    assert outcomes() == ["not_open", "answered"]
    assert put(acx, ready.h, role, {"revoke": ["purchase_orders.view"]}) == 204
    assert outcomes() == ["not_open", "not_open"]
    # And nobody but the Super Admin moves it.
    assert put(acx, people[0][1], role, {"grant": ["purchase_orders.view"]}) == 403


# -- the history ------------------------------------------------------------------------------


def test_the_history_keeps_the_question_and_answers_it_afresh(acx: Acx, ordered: Ordered) -> None:
    uid, h = person(acx, ordered.ready, *EVERY_VIEW)
    on_the_project(acx, ordered.ready, uid)
    first = ask(acx, h, "Which POs are pending acknowledgement?")
    conversation = first["message"]["conversation_id"]
    ask(acx, h, question_id="late_deliveries", conversation_id=conversation)

    listed = acx.client.get(f"{A}/conversations", headers=h).json()
    assert [c["id"] for c in listed] == [conversation]
    opened = acx.client.get(f"{A}/conversations/{conversation}", headers=h).json()
    assert [m["outcome"] for m in opened["messages"]] == ["answered", "answered"]
    assert ordered.only()["number"] not in str(opened), "an answer is never kept"

    url = f"{A}/messages/{first['message']['id']}/answer"
    assert acx.client.get(url, headers=h).json()["reply"]["answer"]["total_rows"] == 1
    ordered.acknowledge(ordered.only()["id"])
    assert acx.client.get(url, headers=h).json()["reply"]["answer"]["total_rows"] == 0


def test_losing_the_permission_closes_the_old_answer_too(acx: Acx, ordered: Ordered) -> None:
    uid, h = person(acx, ordered.ready, *EVERY_VIEW)
    on_the_project(acx, ordered.ready, uid)
    asked = ask(acx, h, question_id="committed", project_id=ordered.ready.project_id)
    assert asked["reply"]["answer"]["total_rows"] == 1
    url = f"{A}/messages/{asked['message']['id']}/answer"
    put(acx, ordered.h, f"users/{uid}/overrides", {"grant": [USE, "projects.view"]})
    reply = acx.client.get(url, headers=h).json()["reply"]
    assert (reply["outcome"], reply["answer"]) == ("not_open", None)


def test_a_conversation_belongs_to_one_person(acx: Acx, ready: Ready) -> None:
    """Not to their Super Admin, not to a colleague, and not to another company."""
    _, h = person(acx, ready)
    made = ask(acx, h, question_id="approvals")["message"]
    conversation = f"{A}/conversations/{made['conversation_id']}"
    _, colleague = person(acx, ready)
    other = acx.buyer()
    licensed(acx, other.org_id)
    for stranger in (ready.h, colleague, other.admin):
        assert acx.client.get(f"{A}/conversations", headers=stranger).json() == []
        assert acx.client.get(conversation, headers=stranger).status_code == 404
        assert acx.client.delete(conversation, headers=stranger).status_code == 404
        answer = acx.client.get(f"{A}/messages/{made['id']}/answer", headers=stranger)
        assert answer.status_code == 404
        joined = acx.client.post(
            f"{A}/ask",
            json={"question_id": "approvals", "conversation_id": made["conversation_id"]},
            headers=stranger,
        )
        assert joined.status_code == 404

    assert acx.client.delete(conversation, headers=h).status_code == 204
    assert acx.client.get(conversation, headers=h).status_code == 404
    with owner_engine().connect() as conn:
        left = conn.execute(
            text("SELECT count(*) FROM assistant_messages WHERE id = :m"), {"m": made["id"]}
        ).scalar_one()
    assert left == 0


# -- small tasks: only after a yes ------------------------------------------------------------


def draft(ready: Ready, **over: Any) -> dict[str, Any]:
    needed = (dt.date.today() + dt.timedelta(days=30)).isoformat()
    return {
        "project_id": ready.project_id,
        "item_id": ready.item_id,
        "quantity": "5",
        "required_by": needed,
        **over,
    }


def act(acx: Acx, h: dict[str, str], path: str, body: Any = None) -> Any:
    return acx.client.post(f"{A}/actions/{path}", json=body or {}, headers=h)


def rows(table: str, org_id: uuid.UUID) -> int:
    with owner_engine().connect() as conn:
        return int(
            conn.execute(
                text(f"SELECT count(*) FROM {table} WHERE org_id = :o"),  # noqa: S608
                {"o": org_id},
            ).scalar_one()
        )


def test_no_task_approves_awards_orders_or_pays(acx: Acx) -> None:
    """SEC-AI01. Widening this list is a founder's decision, so it is written out."""
    assert {name: set(d.permissions) for name, d in doors().items()} == {
        "draft_requisition": {"requisitions.raise"},
        "remind_vendors": {"rfq.create", "rfq.release"},
        "tell_engineering": {"planner.notify"},
    }


def test_preparing_does_nothing_and_a_yes_does_it_once(acx: Acx, ready: Ready) -> None:
    org = ready.buyer.org_id
    before = {t: rows(t, org) for t in ("requisitions", "audit_events", "outbox_events")}
    shown = act(acx, ready.h, "draft_requisition/prepare", draft(ready))
    assert shown.status_code == 201, shown.text
    lines = {line["label"]: line["value"] for line in shown.json()["preview"]}
    assert (lines["Quantity"], lines["Material"]) == ("5.000", "OPC 53 cement")
    assert before == {t: rows(t, org) for t in before}, "a preview leaves nothing behind"

    done = act(acx, ready.h, f"{shown.json()['id']}/confirm")
    assert done.status_code == 200, done.text
    assert done.json()["result"] == shown.json()["preview"], "what was shown is what was done"
    made = acx.client.get(
        f"/api/v1/requisitions/{done.json()['subject_id']}", headers=ready.h
    ).json()
    assert made["status"] == "draft", "it is never submitted for approval"
    assert made["raised_by"] == str(ready.buyer.admin_id)

    assert act(acx, ready.h, f"{shown.json()['id']}/confirm").status_code == 409
    assert act(acx, ready.h, f"{shown.json()['id']}/decline").status_code == 409
    assert rows("requisitions", org) == before["requisitions"] + 1
    names = [action for action, _ in acx.audit(org)]
    assert names.count("procurement_assistant.action_confirmed") == 1
    assert "requisitions.created" in names


def test_a_no_is_final(acx: Acx, ready: Ready) -> None:
    shown = act(acx, ready.h, "draft_requisition/prepare", draft(ready)).json()
    assert act(acx, ready.h, f"{shown['id']}/decline").json()["status"] == "declined"
    assert act(acx, ready.h, f"{shown['id']}/confirm").status_code == 409


def test_the_owning_modules_refusal_comes_before_the_question(acx: Acx, ready: Ready) -> None:
    too_much = act(acx, ready.h, "draft_requisition/prepare", draft(ready, quantity="999999"))
    assert too_much.status_code == 409
    assert "left on this project" in too_much.json()["detail"]
    for wrong in ({"quantity": "0"}, {"quantity": "x"}, {"status": "approved"}):
        r = act(acx, ready.h, "draft_requisition/prepare", draft(ready, **wrong))
        assert r.status_code == 422, wrong
    assert act(acx, ready.h, "approve_payment/prepare").status_code == 404


def test_a_task_needs_the_persons_own_right_at_both_moments(acx: Acx, ready: Ready) -> None:
    uid, h = person(acx, ready, "requisitions.view")
    on_the_project(acx, ready, uid)
    assert act(acx, h, "draft_requisition/prepare", draft(ready)).status_code == 404
    assert acx.client.get(f"{A}/questions", headers=h).json()["actions"] == []

    def rights(*perms: str) -> None:
        put(acx, ready.h, f"users/{uid}/overrides", {"grant": [USE, *perms]})

    rights("requisitions.raise")
    shown = act(acx, h, "draft_requisition/prepare", draft(ready))
    assert shown.status_code == 201, shown.text
    # Taken away between the question and the yes.
    rights()
    assert act(acx, h, f"{shown.json()['id']}/confirm").status_code == 404


def test_only_the_person_asked_can_say_yes(acx: Acx, ready: Ready) -> None:
    uid, h = person(acx, ready, "requisitions.raise")
    on_the_project(acx, ready, uid)
    shown = act(acx, h, "draft_requisition/prepare", draft(ready)).json()
    other = acx.buyer()
    licensed(acx, other.org_id)
    for stranger in (ready.h, other.admin):
        assert act(acx, stranger, f"{shown['id']}/confirm").status_code == 404
        assert act(acx, stranger, f"{shown['id']}/decline").status_code == 404
        assert acx.client.get(f"{A}/actions", headers=stranger).json() == []
    # And not for a project the person is not on.
    _, outsider = person(acx, ready, "requisitions.raise")
    assert act(acx, outsider, "draft_requisition/prepare", draft(ready)).status_code == 404


def test_an_old_or_overtaken_preview_is_not_acted_on(acx: Acx, ready: Ready) -> None:
    def prepared() -> str:
        return str(act(acx, ready.h, "draft_requisition/prepare", draft(ready)).json()["id"])

    def change(sql: str, value: str) -> None:
        with owner_engine().begin() as conn:
            assert conn.execute(text(sql), {"v": value}).rowcount == 1

    old = prepared()
    change("UPDATE assistant_actions SET valid_until = now() - interval '1 s' WHERE id = :v", old)
    late = act(acx, ready.h, f"{old}/confirm")
    assert (late.status_code, "too long ago" in late.json()["detail"]) == (409, True)

    overtaken = prepared()
    count = rows("requisitions", ready.buyer.org_id)
    change("UPDATE material_items SET description = 'PPC cement' WHERE id = :v", ready.item_id)
    changed = act(acx, ready.h, f"{overtaken}/confirm")
    assert (changed.status_code, "changed" in changed.json()["detail"]) == (409, True)
    assert rows("requisitions", ready.buyer.org_id) == count


def test_reminding_the_vendors_on_a_named_rfq(acx: Acx, quoting: Quoting) -> None:
    rfq = f"/api/v1/rfq/{quoting.rfq_id}"
    number = acx.client.get(rfq, headers=quoting.h).json()["number"]
    reply = ask(acx, quoting.h, f"Remind the vendors on RFQ {number}")["reply"]
    assert reply["outcome"] == "action"
    (task,) = reply["actions"]
    assert (task["id"], task["filled"]) == ("remind_vendors", {"rfq_id": quoting.rfq_id})

    def reminded() -> list[bool]:
        vendors = acx.client.get(rfq, headers=quoting.h).json()["vendors"]
        return [v["reminded_at"] is not None for v in vendors]

    shown = act(acx, quoting.h, "remind_vendors/prepare", task["filled"]).json()
    assert reminded() == [False, False], "asking for it does not do it"
    assert act(acx, quoting.h, f"{shown['id']}/confirm").status_code == 200
    assert reminded() == [True, True]


def test_telling_engineering(world: World) -> None:
    planning = Planning(world)
    world.entitle(planning.org, CAP)
    item = planning.add().json()["id"]
    h = planning.planner
    token = h["Authorization"].removeprefix("Bearer ")
    who = world.auth.tokens[token]
    world.auth.tokens[token] = type(who)(
        who.user_id, who.org_id, who.org_kind, who.permissions | {USE}
    )
    post = world.client.post
    shown = post(f"{A}/actions/tell_engineering/prepare", json={"plan_item_id": item}, headers=h)
    assert shown.status_code == 201, shown.text
    assert rows("notifications", planning.org.id) == 0
    assert post(f"{A}/actions/{shown.json()['id']}/confirm", headers=h).status_code == 200
    assert rows("notifications", planning.org.id) == 1
