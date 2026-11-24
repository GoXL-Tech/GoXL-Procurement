"""Manifest validation and dependency resolution (pure, no database)."""

from __future__ import annotations

import pytest

from app.core.modules import (
    DependencyError,
    LoadedModule,
    Manifest,
    ModuleRegistry,
    RegistryError,
)


def opt(
    mid: str,
    *,
    deps: tuple[str, ...] = (),
    caps: list[dict[str, object]] | None = None,
    tables: tuple[str, ...] = (),
) -> LoadedModule:
    caps = caps if caps is not None else [{"id": f"{mid}.base", "name": mid, "default": True}]
    m = Manifest.model_validate(
        {
            "id": mid,
            "name": mid,
            "version": "0.1.0",
            "kind": "optional",
            "depends_on": list(deps),
            "capabilities": caps,
            "owns_tables": list(tables),
        }
    )
    return LoadedModule(m, f"pkg.{mid}", None)


def plat(mid: str) -> LoadedModule:
    m = Manifest.model_validate({"id": mid, "name": mid, "version": "0.1.0", "kind": "platform"})
    return LoadedModule(m, f"pkg.{mid}", None)


def test_capability_must_be_prefixed() -> None:
    with pytest.raises(ValueError, match="prefixed"):
        opt("a", caps=[{"id": "b.x", "name": "x", "default": True}])


def test_optional_module_needs_default_capability() -> None:
    with pytest.raises(ValueError, match="default capability"):
        opt("a", caps=[{"id": "a.x", "name": "x"}])


def test_platform_module_declares_no_capabilities() -> None:
    with pytest.raises(ValueError, match="platform modules"):
        Manifest.model_validate(
            {
                "id": "p",
                "name": "p",
                "version": "0.1.0",
                "kind": "platform",
                "capabilities": [{"id": "p.x", "name": "x", "default": True}],
            }
        )


def test_unknown_dependency_rejected() -> None:
    with pytest.raises(RegistryError, match="unknown module"):
        ModuleRegistry([opt("a", deps=("missing",))])


def test_cycle_rejected() -> None:
    with pytest.raises(RegistryError, match="cycle"):
        ModuleRegistry([opt("a", deps=("b",)), opt("b", deps=("a",))])


def test_platform_cannot_depend_on_optional() -> None:
    m = Manifest.model_validate(
        {"id": "p", "name": "p", "version": "0.1.0", "kind": "platform", "depends_on": ["a"]}
    )
    with pytest.raises(RegistryError, match="platform module"):
        ModuleRegistry([LoadedModule(m, "pkg.p", None), opt("a")])


def test_table_claimed_twice_rejected() -> None:
    with pytest.raises(RegistryError, match="claimed"):
        ModuleRegistry([opt("a", tables=("t",)), opt("b", tables=("t",))])


def chain() -> ModuleRegistry:
    # c -> b -> a ; a.extra requires a.base ; platform p is ignored for closure
    return ModuleRegistry(
        [
            plat("p"),
            opt(
                "a",
                caps=[
                    {"id": "a.base", "name": "a", "default": True},
                    {"id": "a.extra", "name": "x", "requires": ["a.base"]},
                ],
            ),
            opt("b", deps=("a", "p")),
            opt("c", deps=("b",)),
        ]
    )


def test_closure_pulls_transitive_defaults() -> None:
    assert chain().closure({"c.base"}) == {"c.base", "b.base", "a.base"}


def test_closure_pulls_required_capability() -> None:
    assert chain().closure({"a.extra"}) == {"a.extra", "a.base"}


def test_closure_does_not_add_non_default_capabilities() -> None:
    assert "a.extra" not in chain().closure({"b.base"})


def test_closure_rejects_unknown_capability() -> None:
    with pytest.raises(RegistryError):
        chain().closure({"zzz.base"})


def test_removal_of_dependency_refused() -> None:
    reg = chain()
    current = reg.closure({"c.base"})
    with pytest.raises(DependencyError, match=r"b\.base"):
        reg.check_removal(current, {"a.base"})


def test_removal_of_leaf_allowed() -> None:
    reg = chain()
    current = reg.closure({"c.base"})
    assert reg.check_removal(current, {"c.base"}) == {"b.base", "a.base"}


def test_effective_drops_dependants_when_dependency_switched_off() -> None:
    reg = chain()
    entitled = reg.closure({"c.base", "a.extra"})
    assert reg.effective(entitled, {"a.base"}) == set()


def test_effective_drops_capability_with_unmet_requirement() -> None:
    reg = chain()
    assert reg.effective({"a.extra"}, set()) == set()


def test_effective_ignores_unknown_entitlements() -> None:
    reg = chain()
    assert reg.effective({"a.base", "gone.base"}, set()) == {"a.base"}
