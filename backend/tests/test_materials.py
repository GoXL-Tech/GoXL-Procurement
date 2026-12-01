"""Material Master, Phase 1: the catalogue tables and their safety rules.

This phase has no endpoints, so the tests work on the tables the way a service will:
inside one company's transaction, as the application role, under row-level security.

What is checked: a company sees only its own materials; a row can never point at another
company's row; one item code per company; the rules the specification settles (status
values, line source, benchmark source, blank text, HSN digits, no negative rates or
quantities); and that nothing can be deleted.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from app.core.db import owner_engine, tenant_session
from app.core.principal import OrgKind
from app.main import build_registry
from tests.conftest import EXTRA, World

# The three tables this file is about. Phase 3 adds three more, tested separately.
TABLES = ("material_categories", "material_items", "material_project_lines")


class Company:
    """One buyer company, with helpers that write as the application role."""

    def __init__(self, org_id: uuid.UUID) -> None:
        self.org_id = org_id

    def session(self) -> Any:
        return tenant_session(org_id=self.org_id, org_kind=OrgKind.BUYER, user_id=uuid.uuid4())

    def category(self, db: Session, code: str = "STL", **extra: Any) -> uuid.UUID:
        new_id = uuid.uuid4()
        params: dict[str, Any] = {
            "id": new_id,
            "o": self.org_id,
            "code": code,
            "name": extra.get("name", "Steel"),
            "source": extra.get("source", "organisation"),
        }
        db.execute(
            text(
                "INSERT INTO material_categories (id, org_id, code, name, source)"
                " VALUES (:id, :o, :code, :name, :source)"
            ),
            params,
        )
        return new_id

    def item(self, db: Session, code: str = "STL-001", **extra: Any) -> uuid.UUID:
        new_id = uuid.uuid4()
        db.execute(
            text(
                "INSERT INTO material_items (id, org_id, item_code, description, uom,"
                " category_id, hsn_code, approved_brands, status)"
                " VALUES (:id, :o, :code, :desc, :uom, :cat, :hsn,"
                " CAST(:brands AS text[]), :status)"
            ),
            {
                "id": new_id,
                "o": extra.get("org_id", self.org_id),
                "code": code,
                "desc": extra.get("description", "TMT bar 12 mm"),
                "uom": extra.get("uom", "MT"),
                "cat": extra.get("category_id"),
                "hsn": extra.get("hsn_code", "7308"),
                "brands": extra.get("approved_brands", ["Tata", "JSW"]),
                "status": extra.get("status", "active"),
            },
        )
        return new_id

    def line(
        self, db: Session, item_id: uuid.UUID, project_id: uuid.UUID | None = None, **extra: Any
    ) -> uuid.UUID:
        new_id = uuid.uuid4()
        db.execute(
            text(
                "INSERT INTO material_project_lines (id, org_id, project_id, item_id,"
                " tender_rate_paise, capex_rate_paise, benchmark_rate_paise, approved_qty,"
                " source, benchmark_source)"
                " VALUES (:id, :o, :p, :i, :tender, :capex, :bench, :qty, :src, :bsrc)"
            ),
            {
                "id": new_id,
                "o": self.org_id,
                "p": project_id or uuid.uuid4(),
                "i": item_id,
                "tender": extra.get("tender_rate_paise", 6_500_000),
                "capex": extra.get("capex_rate_paise", 6_200_000),
                "bench": extra.get("benchmark_rate_paise", 6_400_000),
                "qty": extra.get("approved_qty", "120.5000"),
                "src": extra.get("source", "manual"),
                "bsrc": extra.get("benchmark_source", "manual"),
            },
        )
        return new_id


@pytest.fixture
def company(world: World) -> Iterator[Company]:
    yield Company(world.org(OrgKind.BUYER).id)


@pytest.fixture
def other(world: World) -> Iterator[Company]:
    yield Company(world.org(OrgKind.BUYER).id)


# -- the module is installed properly ----------------------------------------------------


def test_the_module_is_registered_as_a_licensable_module() -> None:
    registry = build_registry(EXTRA)
    assert "materials" in registry.modules
    manifest = registry.modules["materials"].manifest
    assert manifest.kind.value == "optional"
    assert [c.id for c in manifest.capabilities] == [
        "materials.catalogue",
        "materials.price_history",
    ]
    assert manifest.capabilities[0].default is True
    # The price history is a licence of its own and is off unless a company buys it.
    assert manifest.capabilities[1].default is False
    assert set(TABLES) <= set(manifest.owns_tables)
    # Phase 2 declares both permissions. A Super Admin holds every company-level
    # permission of an installed module by default (ADR-0016, rule 5).
    assert [p.id for p in manifest.permissions] == ["materials.view", "materials.manage"]
    assert not any(p.platform_only or p.vendor_only for p in manifest.permissions)


def test_the_three_tables_have_forced_row_level_security(world: World) -> None:
    with owner_engine().connect() as conn:
        rows = conn.execute(
            text(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class"
                " WHERE relname = ANY(:t)"
            ),
            {"t": list(TABLES)},
        ).all()
    assert len(rows) == 3
    assert all(r.relrowsecurity and r.relforcerowsecurity for r in rows)


def test_nothing_can_be_deleted_by_the_application(company: Company) -> None:
    """An item in use is switched off, not removed."""
    with company.session() as db:
        item_id = company.item(db)
    for table in TABLES:
        with pytest.raises(ProgrammingError, match="permission denied"):
            with company.session() as db:
                db.execute(text(f"DELETE FROM {table}"))  # noqa: S608 - fixed table list
    with company.session() as db:
        still_there = db.execute(
            text("SELECT count(*) FROM material_items WHERE id = :i"), {"i": item_id}
        ).scalar_one()
    assert still_there == 1


# -- a company sees only its own materials ----------------------------------------------


def test_one_company_cannot_see_another_companys_catalogue(
    company: Company, other: Company
) -> None:
    with company.session() as db:
        category_id = company.category(db)
        item_id = company.item(db, category_id=category_id)
        company.line(db, item_id)

    with other.session() as db:
        for table in TABLES:
            visible = db.execute(
                text(f"SELECT count(*) FROM {table}")  # noqa: S608 - fixed table list
            ).scalar_one()
            assert visible == 0


def test_a_company_cannot_write_a_row_for_another_company(company: Company, other: Company) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        with company.session() as db:
            db.execute(
                text(
                    "INSERT INTO material_items (id, org_id, item_code, description, uom)"
                    " VALUES (:i, :o, 'PLANTED', 'Planted item', 'Nos')"
                ),
                {"i": uuid.uuid4(), "o": other.org_id},
            )


def test_an_item_cannot_use_another_companys_category(company: Company, other: Company) -> None:
    with other.session() as db:
        foreign_category = other.category(db, code="THEIRS")
    with pytest.raises(IntegrityError, match="fk_material_items_category"):
        with company.session() as db:
            company.item(db, category_id=foreign_category)


def test_a_project_line_cannot_use_another_companys_item(company: Company, other: Company) -> None:
    with other.session() as db:
        foreign_item = other.item(db, code="THEIRS-1")
    with pytest.raises(IntegrityError, match="fk_material_project_lines_item"):
        with company.session() as db:
            company.line(db, foreign_item)


# -- categories --------------------------------------------------------------------------


def test_a_category_code_is_used_once_per_company(company: Company, other: Company) -> None:
    with company.session() as db:
        company.category(db, code="CEM")
    with pytest.raises(IntegrityError, match="uq_material_categories_code"):
        with company.session() as db:
            company.category(db, code="CEM")
    # The same code in another company is fine: each company keeps its own list.
    with other.session() as db:
        other.category(db, code="CEM")


def test_a_category_says_where_it_came_from(company: Company) -> None:
    with company.session() as db:
        company.category(db, code="REF-1", source="reference")
        company.category(db, code="OWN-1", source="organisation")
        sources = sorted(
            db.execute(text("SELECT source FROM material_categories ORDER BY code")).scalars()
        )
    assert sources == ["organisation", "reference"]


def test_an_unknown_category_source_is_refused(company: Company) -> None:
    with pytest.raises(IntegrityError, match="ck_material_categories_source"):
        with company.session() as db:
            company.category(db, code="BAD", source="imported")


def test_no_reference_categories_are_seeded(company: Company) -> None:
    """Who owns the shared taxonomy is still open (BRG-O2), so nothing is seeded."""
    with company.session() as db:
        count = db.execute(text("SELECT count(*) FROM material_categories")).scalar_one()
    assert count == 0


# -- items -------------------------------------------------------------------------------


def test_an_item_keeps_everything_the_screen_shows(company: Company) -> None:
    with company.session() as db:
        category_id = company.category(db)
        item_id = company.item(db, category_id=category_id)
        row = db.execute(
            text(
                "SELECT item_code, description, uom, hsn_code, approved_brands, status,"
                " category_id FROM material_items WHERE id = :i"
            ),
            {"i": item_id},
        ).one()
    assert row.item_code == "STL-001"
    assert row.description == "TMT bar 12 mm"
    assert row.uom == "MT"
    assert row.hsn_code == "7308"
    assert list(row.approved_brands) == ["Tata", "JSW"]  # BRG-M5: a free list of names
    assert row.status == "active"
    assert row.category_id == category_id


def test_an_item_code_is_used_once_per_company(company: Company, other: Company) -> None:
    with company.session() as db:
        company.item(db, code="CEM-001")
    with pytest.raises(IntegrityError, match="uq_material_items_item_code"):
        with company.session() as db:
            company.item(db, code="CEM-001")
    with other.session() as db:
        other.item(db, code="CEM-001")  # the same code elsewhere is a different company


def test_an_item_may_have_no_category_yet(company: Company) -> None:
    with company.session() as db:
        item_id = company.item(db, category_id=None)
        category = db.execute(
            text("SELECT category_id FROM material_items WHERE id = :i"), {"i": item_id}
        ).scalar_one()
    assert category is None


def test_an_item_can_be_switched_off_instead_of_removed(company: Company) -> None:
    with company.session() as db:
        item_id = company.item(db)
        db.execute(
            text("UPDATE material_items SET status = 'inactive' WHERE id = :i"), {"i": item_id}
        )
        status = db.execute(
            text("SELECT status FROM material_items WHERE id = :i"), {"i": item_id}
        ).scalar_one()
    assert status == "inactive"


@pytest.mark.parametrize(
    ("field", "value", "constraint"),
    [
        ("code", "   ", "ck_material_items_item_code"),
        ("description", "  ", "ck_material_items_description"),
        ("uom", " ", "ck_material_items_uom"),
        ("status", "retired", "ck_material_items_status"),
        ("hsn_code", "73O8", "ck_material_items_hsn"),
        ("hsn_code", "7308A", "ck_material_items_hsn"),
    ],
)
def test_bad_item_values_are_refused(
    company: Company, field: str, value: str, constraint: str
) -> None:
    with pytest.raises(IntegrityError, match=constraint):
        with company.session() as db:
            company.item(db, **{field: value})


def test_an_hsn_code_of_digits_is_accepted_and_may_be_left_out(company: Company) -> None:
    """BRG-M4: digits only is agreed; the exact length is still to be confirmed."""
    with company.session() as db:
        company.item(db, code="A-1", hsn_code="7308")
        company.item(db, code="A-2", hsn_code="73081000")
        company.item(db, code="A-3", hsn_code=None)
        codes = sorted(db.execute(text("SELECT item_code FROM material_items")).scalars())
    assert codes == ["A-1", "A-2", "A-3"]


# -- project lines -----------------------------------------------------------------------


def test_rates_and_quantity_are_kept_per_project(company: Company) -> None:
    """The same material can have different rates on two projects."""
    with company.session() as db:
        item_id = company.item(db)
        first, second = uuid.uuid4(), uuid.uuid4()
        company.line(db, item_id, first, tender_rate_paise=6_500_000)
        company.line(db, item_id, second, tender_rate_paise=7_100_000)
        rates = dict(
            db.execute(
                text(
                    "SELECT project_id, tender_rate_paise FROM material_project_lines"
                    " WHERE item_id = :i"
                ),
                {"i": item_id},
            ).all()
        )
    assert rates == {first: 6_500_000, second: 7_100_000}


def test_one_line_per_material_per_project(company: Company) -> None:
    with company.session() as db:
        item_id = company.item(db)
        project_id = uuid.uuid4()
        company.line(db, item_id, project_id)
    with pytest.raises(IntegrityError, match="uq_material_project_lines_item"):
        with company.session() as db:
            company.line(db, item_id, project_id)


def test_the_approved_quantity_keeps_its_decimals(company: Company) -> None:
    with company.session() as db:
        item_id = company.item(db)
        company.line(db, item_id, approved_qty="120.2500")
        qty = db.execute(text("SELECT approved_qty FROM material_project_lines")).scalar_one()
    assert str(qty) == "120.2500"


def test_a_line_may_say_where_it_came_from(company: Company) -> None:
    with company.session() as db:
        item_id = company.item(db)
        for source in ("manual", "boq", "import"):
            company.line(db, item_id, uuid.uuid4(), source=source)
        sources = sorted(db.execute(text("SELECT source FROM material_project_lines")).scalars())
    assert sources == ["boq", "import", "manual"]


@pytest.mark.parametrize(
    ("field", "value", "constraint"),
    [
        ("source", "magic", "ck_material_project_lines_source"),
        ("benchmark_source", "market", "ck_material_project_lines_benchmark_source"),
        ("tender_rate_paise", -1, "ck_material_project_lines_rates"),
        ("capex_rate_paise", -1, "ck_material_project_lines_rates"),
        ("benchmark_rate_paise", -1, "ck_material_project_lines_rates"),
        ("approved_qty", "-0.0001", "ck_material_project_lines_qty"),
    ],
)
def test_bad_line_values_are_refused(
    company: Company, field: str, value: Any, constraint: str
) -> None:
    with company.session() as db:
        item_id = company.item(db)
    with pytest.raises(IntegrityError, match=constraint):
        with company.session() as db:
            company.line(db, item_id, **{field: value})


def test_a_benchmark_rate_is_typed_in_by_a_person(company: Company) -> None:
    """BRG-M8: only a manual benchmark rate exists until another source is agreed."""
    with company.session() as db:
        item_id = company.item(db)
        company.line(db, item_id)
        source = db.execute(
            text("SELECT benchmark_source FROM material_project_lines")
        ).scalar_one()
    assert source == "manual"


def test_rates_and_quantity_may_be_left_empty(company: Company) -> None:
    """A material can be in the catalogue before anybody has agreed its rates."""
    with company.session() as db:
        item_id = company.item(db)
        db.execute(
            text(
                "INSERT INTO material_project_lines (id, org_id, project_id, item_id)"
                " VALUES (:i, :o, :p, :item)"
            ),
            {"i": uuid.uuid4(), "o": company.org_id, "p": uuid.uuid4(), "item": item_id},
        )
        row = db.execute(
            text(
                "SELECT tender_rate_paise, capex_rate_paise, benchmark_rate_paise,"
                " approved_qty, source FROM material_project_lines"
            )
        ).one()
    assert row.tender_rate_paise is None and row.capex_rate_paise is None
    assert row.benchmark_rate_paise is None and row.approved_qty is None
    assert row.source == "manual"
