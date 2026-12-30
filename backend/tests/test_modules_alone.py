"""Every module can be switched on by itself, and any module can be left out.

The app is started for real, in its own process (what a module registers with another lasts as
long as the process does), once with only one module and what it depends on, and once with
everything except one module and what depends on it. Its whole route table is built, so a
missing import in a wiring function cannot hide until a customer's first start.
"""

from __future__ import annotations

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.main import OPTIONAL_PACKAGES, build_registry

ROOT = Path(__file__).resolve().parents[1]
MODULES = build_registry().modules
OPTIONAL = {name for name, m in MODULES.items() if m.package in OPTIONAL_PACKAGES}

START = """
import sys
import app.main as main
wanted = set(sys.argv[1].split(","))
main.OPTIONAL_PACKAGES = tuple(p for p in main.OPTIONAL_PACKAGES if p in wanted)
main.create_app().openapi()
loaded = {n for n in sys.modules if n.startswith("app.modules.") and n.count(".") == 2}
print(",".join(sorted(loaded - wanted)))
"""


def _needs(name: str) -> set[str]:
    """The module and everything it depends on, near and far."""
    found, todo = set(), [name]
    while todo:
        one = todo.pop()
        if one not in found:
            found.add(one)
            todo.extend(MODULES[one].manifest.depends_on)
    return found


def _start(names: set[str]) -> str | None:
    """None when the app starts and loads no other module's code; else what went wrong."""
    packages = ",".join(sorted(MODULES[n].package for n in names))
    done = subprocess.run(  # noqa: S603 - our own interpreter and code
        [sys.executable, "-c", START, packages],
        cwd=ROOT,
        env=dict(os.environ),
        capture_output=True,
        text=True,
        timeout=120,
    )
    if done.returncode:
        return done.stderr.strip().splitlines()[-1]
    extra = done.stdout.strip().splitlines()[-1:] or [""]
    return f"also loaded {extra[0]}" if extra[0] else None


def _all(cases: dict[str, set[str]]) -> dict[str, str]:
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = dict(zip(cases, pool.map(_start, cases.values()), strict=True))
    return {name: problem for name, problem in results.items() if problem}


@pytest.mark.parametrize("how", ["alone", "left out"])
def test_the_app_starts_with_each_module(how: str) -> None:
    assert len(OPTIONAL) > 20
    if how == "alone":
        cases = {n: _needs(n) & OPTIONAL for n in OPTIONAL}
    else:
        cases = {n: {o for o in OPTIONAL if n not in _needs(o)} for n in OPTIONAL}
    assert _all(cases) == {}
