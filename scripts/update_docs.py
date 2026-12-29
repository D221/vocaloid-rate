import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
DOCS_DIR = PROJECT_ROOT / "docs"
OPENAPI_SPEC_PATH = DOCS_DIR / "static" / "openapi.json"

GENERATE_DB_DOCS_SCRIPT = SCRIPT_DIR / "generate_db_docs.py"
GENERATE_README_DOCS_SCRIPT = SCRIPT_DIR / "generate_readme_docs.py"


def generate_openapi():
    """Write the OpenAPI spec directly from the app without starting a server."""
    # Importing the app must not depend on local secrets or run startup work.
    os.environ.setdefault("SECRET_KEY", "docs-generation-temporary-secret-key")
    os.environ["RUN_MIGRATIONS_ON_STARTUP"] = "false"
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from app.main import app

    OPENAPI_SPEC_PATH.write_text(json.dumps(app.openapi(), indent=2), encoding="utf-8")
    print("OpenAPI spec saved successfully.")


def generate_api_docs():
    """Run Docusaurus API doc generation."""
    print(f"Running Docusaurus command in: {DOCS_DIR}")
    subprocess.run(
        ["npm", "run", "gen-api-docs"],
        cwd=DOCS_DIR,
        check=True,
        shell=sys.platform == "win32",
    )
    print("API docs generated successfully.")


def generate_db_docs():
    """Run the database schema documentation generation script."""
    print("Generating database schema documentation...")
    subprocess.run(
        [sys.executable, str(GENERATE_DB_DOCS_SCRIPT)],
        cwd=PROJECT_ROOT,
        check=True,
    )
    print("Database schema docs generated successfully.")


def generate_readme_docs():
    """Run the README documentation generation script."""
    print("Generating README documentation...")
    subprocess.run(
        [sys.executable, str(GENERATE_README_DOCS_SCRIPT)],
        cwd=PROJECT_ROOT,
        check=True,
    )
    print("README docs generated successfully.")


def main():
    (DOCS_DIR / "docs").mkdir(parents=True, exist_ok=True)
    generate_openapi()
    generate_api_docs()
    generate_db_docs()
    generate_readme_docs()


if __name__ == "__main__":
    main()
