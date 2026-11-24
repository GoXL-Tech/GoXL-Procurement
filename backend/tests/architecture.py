"""Static architecture checks for module boundaries (ADR-0010, ADR-0013).

Rules
1. `app.core` and `app.integrations` import no module code.
2. Code in module X may import another module Y only through `Y.public`, and only if Y is
   a declared hard dependency of X, or Y is a platform module and X is optional
   (platform modules are always installed).
3. SQL in module X may read or write only tables X owns. Foreign keys (REFERENCES) may
   point only to tables of X's dependencies or of platform modules.
4. Every ORM `__tablename__` and every `CREATE TABLE` in X is declared in X's
   `owns_tables`; every declared table is created somewhere in X.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from app.core.modules import ModuleKind, ModuleRegistry

CORE_TABLES = {"outbox_events", "alembic_version"}
SQL_TABLE = re.compile(
    r"\b(?:FROM|JOIN|INTO|UPDATE|TABLE(?:\s+IF\s+(?:NOT\s+)?EXISTS)?|ON)\s+([a-z_][a-z0-9_]*)\b",
    re.IGNORECASE,
)
SQL_REFERENCES = re.compile(r"\bREFERENCES\s+([a-z_][a-z0-9_]*)", re.IGNORECASE)
SQL_CREATE = re.compile(
    r"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-z_][a-z0-9_]*)", re.IGNORECASE
)
SQL_HINT = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE|CREATE|ALTER|GRANT)\b")
NOT_TABLES = {
    "select",
    "set",
    "conflict",
    "sequence",
    "schema",
    "public",
    "each",
    "the",
    "statement",
    "row",
    "true",
    "false",
    "null",
    "new",
    "old",
}


@dataclass(frozen=True)
class Violation:
    module: str
    file: str
    message: str


@dataclass(frozen=True)
class Source:
    path: str
    text: str


def _imports(tree: ast.AST) -> Iterable[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node.module
            for alias in node.names:
                yield f"{node.module}.{alias.name}"


def _strings(tree: ast.AST) -> Iterable[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value
        elif isinstance(node, ast.JoinedStr):
            yield "".join(
                v.value
                for v in node.values
                if isinstance(v, ast.Constant) and isinstance(v.value, str)
            )


def _tablenames(tree: ast.AST) -> Iterable[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if (
                    isinstance(t, ast.Name)
                    and t.id == "__tablename__"
                    and isinstance(node.value, ast.Constant)
                ):
                    yield str(node.value.value)
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "__tablename__"
            and isinstance(node.value, ast.Constant)
        ):
            yield str(node.value.value)


def _owner_of_import(target: str, packages: dict[str, str]) -> tuple[str, str] | None:
    for pkg, mid in packages.items():
        if target == pkg or target.startswith(pkg + "."):
            return mid, target[len(pkg) :].lstrip(".")
    return None


def check_module(
    registry: ModuleRegistry, module_id: str, sources: Iterable[Source]
) -> list[Violation]:
    mod = registry.modules[module_id]
    packages = {m.package: mid for mid, m in registry.modules.items()}
    owned = set(mod.manifest.owns_tables)
    deps = set(mod.manifest.depends_on)
    platform = {mid for mid in registry.modules if registry.is_platform(mid)}
    may_import = deps | (platform if mod.manifest.kind is ModuleKind.OPTIONAL else set())
    may_reference = (
        owned
        | CORE_TABLES
        | {t for t, owner in registry.table_owner.items() if owner in deps | platform}
    )
    out: list[Violation] = []
    created: set[str] = set()
    for src in sources:
        tree = ast.parse(src.text)
        for target in _imports(tree):
            hit = _owner_of_import(target, packages)
            if hit is None or hit[0] == module_id:
                continue
            other, rest = hit
            if rest.split(".")[0] not in ("public", ""):
                out.append(Violation(module_id, src.path, f"imports private {target}"))
            elif rest and other not in may_import:
                out.append(Violation(module_id, src.path, f"imports undeclared dependency {other}"))
        for name in _tablenames(tree):
            if name not in owned:
                out.append(Violation(module_id, src.path, f"ORM table {name} not in owns_tables"))
        for s in _strings(tree):
            if not SQL_HINT.search(s):
                continue
            created.update(t.lower() for t in SQL_CREATE.findall(s))
            refs = {t.lower() for t in SQL_REFERENCES.findall(s)}
            for t in refs - may_reference:
                if t in registry.table_owner:
                    out.append(
                        Violation(module_id, src.path, f"foreign key to non-dependency table {t}")
                    )
            stripped = SQL_REFERENCES.sub("", s)
            for t in {t.lower() for t in SQL_TABLE.findall(stripped)} - NOT_TABLES:
                owner = registry.table_owner.get(t)
                if owner is not None and owner != module_id:
                    out.append(Violation(module_id, src.path, f"accesses {t} owned by {owner}"))
    for t in created - owned:
        out.append(Violation(module_id, "<sql>", f"creates table {t} not in owns_tables"))
    for t in owned - created:
        out.append(Violation(module_id, "<manifest>", f"declares table {t} but never creates it"))
    return out


def module_sources(package: str, root: Path) -> list[Source]:
    path = root.joinpath(*package.split("."))
    return [
        Source(str(p.relative_to(root)), p.read_text("utf-8")) for p in sorted(path.rglob("*.py"))
    ]


def check_core(root: Path) -> list[Violation]:
    """app.core and app.integrations are shared infrastructure: no module imports."""
    out = []
    paths = [*(root / "app" / "core").rglob("*.py"), *(root / "app" / "integrations").rglob("*.py")]
    for p in sorted(paths):
        tree = ast.parse(p.read_text("utf-8"))
        for target in _imports(tree):
            if target.startswith(("app.platform", "app.modules", "tests")):
                out.append(Violation("core", str(p.relative_to(root)), f"imports {target}"))
    return out
