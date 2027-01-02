"""The third kind of company on the sign-in page: a generic contractor with one fit-out project,
lean (no market rates, no negotiation). It is a company of its own, so nothing here changes a
figure of the larger one. Filled after it, and quoted to by the same vendors."""

from __future__ import annotations

import re
import uuid

from app.demo.people import CAMPUS, CAMPUS_COMPANY, CAMPUS_PEOPLE, GEN
from app.demo.seed import (
    GST,
    MARKS,
    UNIT,
    Filler,
    alter,
    approve,
    company,
    day,
    deliver,
    exact_budget,
    gstin,
    numbered,
    paise,
)

OFF = "market_rates.intelligence negotiation.core"
SELLERS = ("v002", "v003", "v004", "v005", "v008", "v017", "v020", "v021", "v083")


def fill(first: Filler) -> uuid.UUID:
    f = Filler(first.client)
    org = company(f, CAMPUS_COMPANY, CAMPUS_PEOPLE, "general_contractor", OFF)
    for s in SELLERS:
        f.who[s], f.ids[s] = first.who[s], first.ids[s]
        _known(f, s, [first.ids[f"{s} {kind}"] for kind in ("gst_certificate", "pan_card")])
    _masters(f)
    _project(f)
    for r in CAMPUS["reqs"]:
        _ask(f, r)
    deliver()
    return org


def _known(f: Filler, s: str, papers: list[str]) -> None:
    from app.demo.people import SELLERS as EVERY

    seller = next(x for x in EVERY if x.key == s)
    rel = f.post(
        "admin",
        "vendors/relationships",
        gstin=gstin(seller.company, seller.state)[0],
        categories=list(seller.categories),
    )["id"]
    f.post(s, f"vendors/me/relationships/{rel}/accept")
    for paper in papers:
        f.post("manager", f"vendors/relationships/{rel}/documents/{paper}/accept")
    f.post("manager", f"vendors/relationships/{rel}/check/mark_checked")
    f.post("admin", f"vendors/relationships/{rel}/approve")


def _masters(f: Filler) -> None:
    groups: dict[str, str] = {}
    for i in CAMPUS["items"]:
        where, name = ("services", "Site works") if i.get("svc") else ("materials", i["cat"])
        if name not in groups:
            short = "".join(w[0] for w in re.findall(r"\w+", name)) + str(len(groups) + 1)
            groups[name] = f.post("admin", f"{where}/categories", code=short.upper(), name=name)[
                "id"
            ]
        unit = UNIT.get(i["uom"], i["uom"])
        known = (
            {"service_code": i["code"], "title": i["desc"], "unit": unit, "sac_code": i["hsn"]}
            if i.get("svc")
            else {
                "item_code": i["code"],
                "description": i["desc"],
                "uom": unit,
                "hsn_code": i["hsn"],
            }
        )
        f.ids[i["code"]] = f.post("admin", f"{where}/items", category_id=groups[name], **known)[
            "id"
        ]


def _project(f: Filler) -> None:
    p = CAMPUS["project"]
    draft = f.post(
        "admin",
        "capex/drafts",
        code=GEN,
        name=p["name"],
        business_model="other",
        client=p["client"],
        contract_value_paise=paise(p["value"]),
        duration_months=p["months"],
        start_date=day(p["start"]),
        state=p["state"],
        location=p["location"],
        target_saving_bp=round((1 - p["capex"] / p["tender"]) * 10_000),
    )["id"]
    goods = [i for i in CAMPUS["items"] if not i.get("svc")]
    for i in goods:
        f.post(
            "admin",
            f"capex/drafts/{draft}/lines",
            description=i["desc"],
            uom=i["uom"],
            tender_rate_paise=paise(i["tender"]),
            quantity=str(i["approved"]),
            line_type="material",
            item_code=i["code"],
        )
    head = {x.name: f.ids[x.key] for x in CAMPUS_PEOPLE}
    f.put(
        "admin",
        f"capex/drafts/{draft}/departments",
        departments=[
            {
                "name": d["name"],
                "capex_share_bp": d["share"] * 100,
                "head_user_id": head[d["head"]],
            }
            for d in CAMPUS["departments"]
        ],
    )
    made = f.ids[GEN] = f.post("admin", f"capex/drafts/{draft}/create")["project_id"]
    deliver()
    exact_budget(made, paise(p["capex"]))
    for c in p["conditions"]:
        f.post(
            "admin",
            f"capex/projects/{made}/tender/conditions",
            kind=re.sub("[^a-z]+", "_", c["clause"].lower()).strip("_"),
            quoted_text=c["term"],
            risk=c["risk"].lower(),
        )
    for person in CAMPUS_PEOPLE:
        if person.role not in ("super_admin", "ceo"):
            f.post(
                "admin",
                f"projects/{made}/team",
                user_id=f.ids[person.key],
                project_role=person.role,
            )
    for d in f.call("admin", "GET", f"projects/{made}/departments"):
        f.ids[d["name"]] = d["id"]
    for i in goods:
        f.put(
            "admin",
            f"materials/projects/{made}/items/{f.ids[i['code']]}",
            tender_rate_paise=paise(i["tender"]),
            capex_rate_paise=paise(i["capex"]),
            approved_qty=str(i["approved"]),
        )
    for s in CAMPUS["stores"]:
        f.post(
            "admin",
            "inventory/stores",
            project_id=made,
            name=s["name"],
            kind=s["kind"],
            manager_user_id=f.ids[s["manager"]],
            in_charge_user_id=f.ids.get(s["in_charge"] or ""),
        )
    f.put(
        "admin",
        "approvals/rules/requisition",
        bands=[{"up_to_paise": None, "steps": ["project_manager"]}],
    )


def _ask(f: Filler, r: dict[str, object]) -> None:
    """One request of the Civil head; the older two are out with vendors already."""
    item = next(i for i in CAMPUS["items"] if i["code"] == r["item"])
    need = int(str(r["requiredBy"]))
    with numbered("requisitions_next_number", str(r["no"])):
        made = f.post(
            "karan",
            "requisitions",
            project_id=f.ids[GEN],
            kind="material",
            item_id=f.ids[item["code"]],
            quantity=str(r["qty"]),
            required_by=day(max(need, 1)),
            priority=str(r["priority"]).lower(),
            estimated_rate_paise=paise(item["capex"]),
            location="Campus Tower A",
            remarks=r["remarks"],
            department_id=f.ids[str(r["dept"])],
        )["id"]
    f.post("karan", f"requisitions/{made}/submit")
    alter("requisitions", made, created_at=-5.0, required_by=need)
    if not r["rfq"]:
        return
    asked = f.call("admin", "GET", f"requisitions/{made}")["approval_request_id"]
    approve(f, asked, GEN, done=-4)
    alter("requisitions", made, decided_at=-4.0)
    plan = CAMPUS["rfqs"][r["rfq"]]
    with numbered("rfq_next_number", str(r["rfq"])):
        rfq = f.post(
            "officer",
            "rfq",
            requisition_id=made,
            quotation_deadline=day(4),
            vendor_org_ids=[f.ids[v] for v in plan["invited"]],
        )["id"]
    f.post("officer", f"rfq/{rfq}/release")
    alter("rfqs", rfq, created_at=-3.5, released_at=-3.0, required_by=need)
    for n, (v, q) in enumerate(plan["quotes"].items()):
        quote = f.post(
            v,
            f"quotations/rfqs/{rfq}/quote",
            basic_rate_paise=paise(q["rate"]),
            gst_bp=GST.get(item["cat"], 1800),
            delivery_days=q["days"],
            validity_days=q["validity"],
            credit_days=q["credit"],
            advance_bp=q["advance"] * 100,
            technical_compliance=MARKS[q["compliance"]],
            freight_paise=paise(q["freight"]),
            remarks=q["techNote"],
        )
        alter("quotations", quote["id"], submitted_at=-1.0 + 0.1 * n)
