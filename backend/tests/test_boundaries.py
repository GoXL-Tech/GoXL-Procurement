"""Founder condition 6: strict module ownership and boundaries."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.main import build_registry
from tests.architecture import Source, check_core, check_module, module_sources
from tests.conftest import EXTRA

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = build_registry(EXTRA)


@pytest.mark.parametrize("module_id", sorted(REGISTRY.modules))
def test_module_respects_boundaries(module_id: str) -> None:
    pkg = REGISTRY.modules[module_id].package
    assert check_module(REGISTRY, module_id, module_sources(pkg, ROOT)) == []


def test_core_imports_no_module_code() -> None:
    assert check_core(ROOT) == []


# -- the checker itself must catch violations ------------------------------------------


def violations(module_id: str, code: str) -> list[str]:
    owned = REGISTRY.modules[module_id].manifest.owns_tables
    creates = "".join(f'"CREATE TABLE {t} (id int)"\n' for t in owned)
    return [v.message for v in check_module(REGISTRY, module_id, [Source("x.py", creates + code)])]


def test_detects_private_import() -> None:
    assert violations("refdep", "from tests.fixtures.refmod.api import router\n") == [
        "imports private tests.fixtures.refmod.api",
        "imports private tests.fixtures.refmod.api.router",
    ]


def test_detects_undeclared_dependency() -> None:
    msgs = violations("refmod", "from tests.fixtures.refdep.public import x\n")
    assert msgs == ["imports undeclared dependency refdep", "imports undeclared dependency refdep"]


def test_detects_platform_module_importing_undeclared_platform_module() -> None:
    msgs = violations("audit", "from app.platform.entitlements.public import requires\n")
    assert "imports undeclared dependency entitlements" in msgs


def test_detects_write_to_foreign_table() -> None:
    msgs = violations("refdep", 'q = "UPDATE ref_items SET name = 1"\n')
    assert msgs == ["accesses ref_items owned by refmod"]


def test_detects_read_of_platform_private_table() -> None:
    msgs = violations("refmod", 'q = "SELECT * FROM organisation_entitlements"\n')
    assert msgs == ["accesses organisation_entitlements owned by entitlements"]


def test_detects_undeclared_table_creation() -> None:
    msgs = violations("refmod", 'q = "CREATE TABLE sneaky (id int)"\n')
    assert msgs == ["creates table sneaky not in owns_tables"]


def test_allows_foreign_key_to_platform_table() -> None:
    code = 'q = "CREATE TABLE ref_items (o uuid REFERENCES organisations (id))"\n'
    assert violations("refmod", code) == []
