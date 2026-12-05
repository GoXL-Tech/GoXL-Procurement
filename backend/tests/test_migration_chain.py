"""Every module's migrations form one straight chain, with no repeated revision id.

Two people working in parallel each add a migration to the same module, both numbered
after the same parent. Nothing complains locally: a developer's database already holds
the older tables, so Alembic has nothing to do and the clash never shows. A fresh
database - CI, or the first real deployment - picks one of the two and silently skips
the other, and the missing table only surfaces as a failure far away from its cause.

This is the cheap check that catches it at the pull request instead: ids must be unique,
every parent must exist, and each module must end in exactly one head.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

MIGRATIONS = sorted(Path("app").glob("*/*/migrations/*.py")) + sorted(
    Path("app/core/migrations").glob("*.py")
)
REVISION = re.compile(r'^revision = "([^"]+)"', re.M)
DOWN = re.compile(r"^down_revision = (?:\"([^\"]+)\"|None)", re.M)


def chains() -> dict[str, list[tuple[str, str | None, Path]]]:
    """Every migration, grouped by the module that owns it."""
    found: dict[str, list[tuple[str, str | None, Path]]] = defaultdict(list)
    for path in MIGRATIONS:
        if path.name.startswith("__"):
            continue
        text = path.read_text()
        rev = REVISION.search(text)
        if rev is None:
            continue
        down = DOWN.search(text)
        found[path.parent.parent.name].append((rev.group(1), down.group(1) if down else None, path))
    return found


def test_a_revision_id_is_never_used_twice() -> None:
    seen: dict[str, Path] = {}
    clashes: list[str] = []
    for rows in chains().values():
        for rev, _, path in rows:
            if rev in seen:
                clashes.append(f"{rev}: {seen[rev]} and {path}")
            seen[rev] = path
    assert clashes == []


def test_every_parent_exists() -> None:
    known = {rev for rows in chains().values() for rev, _, _ in rows}
    missing = [
        f"{path} points at {down}"
        for rows in chains().values()
        for _, down, path in rows
        if down is not None and down not in known
    ]
    assert missing == []


def test_each_module_ends_in_one_head() -> None:
    """A module whose chain forks has two heads, and only one of them runs."""
    forks: list[str] = []
    for module, rows in chains().items():
        parents = [down for _, down, _ in rows if down is not None]
        heads = [rev for rev, _, _ in rows if rev not in parents]
        if len(heads) > 1:
            forks.append(f"{module}: {sorted(heads)}")
    assert forks == []


def test_every_migration_directory_is_registered() -> None:
    """A module whose migrations directory is missing from `alembic.ini` never runs at all.

    The chain stays perfectly straight and every check above passes; the tables simply are
    not there on a fresh database. Alembic only looks where it is told.
    """
    listed = {
        line.strip().replace("%(here)s/", "")
        for line in Path("alembic.ini").read_text().splitlines()
        if line.startswith("    %(here)s/")
    }
    unregistered = sorted(str(path.parent) for path in MIGRATIONS if str(path.parent) not in listed)
    assert unregistered == []
