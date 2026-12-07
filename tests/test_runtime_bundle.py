"""Keep build-only tools out of the Vercel function bundle.

Babel is only needed to compile the gettext catalogues (``pybabel compile``),
so the app reads them with the standard library ``gettext`` module instead.
Shipping Babel instead costs ~31 MB of locale data in every cold start, and
Vercel installs the runtime dependencies on each cold start while the
function bundle is over its size budget. These tests fail if Babel (or another
build-only dependency) creeps back into the runtime path.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

try:
    import tomllib  # ty: ignore[import-not-found]  # guarded for Python 3.10
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    tomllib = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"


def test_app_imports_with_babel_blocked() -> None:
    """A cold start must not need Babel at all."""
    script = (
        "import sys\n"
        "sys.modules['babel'] = None\n"
        "import app.main\n"
        "assert app.main.app is not None\n"
    )
    env = {
        **os.environ,
        "SECRET_KEY": "test-secret-key-for-import-check",
        "DATABASE_URL": "",
        "RUN_MIGRATIONS_ON_STARTUP": "0",
    }
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_cold_start_imports_skip_network_and_crypto_libraries() -> None:
    """Importing the app must not pull in crawler/auth-only dependencies.

    A crawler that hits an anonymous page costs one cold start; importing
    ``requests`` (plus ``charset_normalizer``), ``bs4``, ``python-jose`` and
    ``bcrypt`` there is ~0.4 s of CPU that route never uses. They are imported
    inside the scraper/VocaDB/auth functions that need them instead.
    """
    heavy = ["requests", "bs4", "jose", "bcrypt", "charset_normalizer"]
    script = (
        "import sys\n"
        "import app.main\n"
        f"loaded = [name for name in {heavy!r} if name in sys.modules]\n"
        "assert not loaded, loaded\n"
    )
    env = {
        **os.environ,
        "SECRET_KEY": "test-secret-key-for-import-check",
        "DATABASE_URL": "",
        "RUN_MIGRATIONS_ON_STARTUP": "0",
    }
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_runtime_source_does_not_import_babel() -> None:
    offenders = [
        str(path.relative_to(ROOT))
        for path in APP.rglob("*.py")
        if re.search(
            r"^\s*(?:from|import)\s+babel\b",
            path.read_text(encoding="utf-8"),
            re.MULTILINE,
        )
    ]
    assert offenders == []


def test_babel_is_only_in_the_i18n_dependency_group() -> None:
    if tomllib is None:  # pragma: no cover - Python 3.10
        pytest.skip("pyproject parsing needs Python 3.11+")

    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    def package_names(requirements: list[str]) -> set[str]:
        return {
            re.split(r"[<>=!~\[ ]", requirement.strip(), maxsplit=1)[0].lower()
            for requirement in requirements
        }

    assert "babel" not in package_names(data["project"]["dependencies"])
    assert "babel" in package_names(data["dependency-groups"]["i18n"])


def test_vercel_function_bundle_excludes_non_runtime_directories() -> None:
    config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
    excluded = config["functions"]["api/index.py"]["excludeFiles"]
    for directory in ("docs/", "tests/", "assets/"):
        assert f"{directory}**" in excluded
