"""requirements.txt must be the frozen runtime closure of uv.lock.

Vercel installs from requirements.txt while CI installs from uv.lock. When the
two drift, a pin can satisfy one graph and violate another package's cap (a
Dependabot bump once set httpx==0.29.0 while atproto requires httpx<0.29.0),
and only the deploy fails. Regenerate with `bun run deps:export`; this test
keeps the generated file honest.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

try:
    import tomllib  # ty: ignore[import-not-found]  # guarded for Python 3.10
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    pytest.skip("uv.lock parsing needs Python 3.11+", allow_module_level=True)

ROOT = Path(__file__).resolve().parents[1]
PIN = re.compile(r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<version>[^;\s]+)")
DEV_TOOLS = {"pytest", "pytest-cov", "ruff", "ty"}


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _requirements_pins() -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        match = PIN.match(line.strip())
        if match:
            pins[_normalize(match["name"])] = match["version"]
    return pins


def _lock_packages() -> dict[str, dict]:
    data = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    return {_normalize(package["name"]): package for package in data["package"]}


def _runtime_closure(packages: dict[str, dict]) -> set[str]:
    project = packages[_normalize("vocaloid-rate")]
    pending = [_normalize(dependency["name"]) for dependency in project["dependencies"]]
    closure: set[str] = set()
    while pending:
        name = pending.pop()
        if name in closure:
            continue
        closure.add(name)
        pending.extend(
            _normalize(dependency["name"])
            for dependency in packages[name].get("dependencies", [])
        )
    return closure


def test_requirements_match_lock_runtime_closure() -> None:
    packages = _lock_packages()
    pins = _requirements_pins()
    closure = _runtime_closure(packages)

    assert set(pins) == closure, {
        "missing from requirements.txt": sorted(closure - set(pins)),
        "not a runtime dependency": sorted(set(pins) - closure),
    }

    drifted = {
        name: {"requirements.txt": pins[name], "uv.lock": packages[name]["version"]}
        for name in closure
        if pins[name] != packages[name]["version"]
    }
    assert not drifted, f"requirements.txt drifted from uv.lock: {drifted}"


def test_requirements_exclude_dev_tools() -> None:
    assert not DEV_TOOLS & set(_requirements_pins())
