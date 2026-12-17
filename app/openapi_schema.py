"""
Write the API's OpenAPI schema to openapi.json at the repo root.

The iOS app generates its API client from that file, so regenerate it
whenever endpoints or schemas change:

    python -m app.openapi_schema

A test fails while the committed file is out of date.
"""

import json
import os
import sys
from pathlib import Path

# Building the schema needs no database or keys, but settings insist on them
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://localhost/unused")
os.environ.setdefault("SECRET_KEY", "openapi-schema-placeholder-secret-key")

from app.main import app  # noqa: E402

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "openapi.json"


def render() -> str:
    """The schema as it should appear in openapi.json."""
    return json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"


def main() -> None:
    SCHEMA_PATH.write_text(render(), encoding="utf-8")
    print(f"Wrote {SCHEMA_PATH.name}", file=sys.stderr)


if __name__ == "__main__":
    main()
