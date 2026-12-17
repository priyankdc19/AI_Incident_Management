"""Verify that the local PostgreSQL and Qdrant containers respond."""

import json
import os
import sys
import urllib.error
import urllib.request

import psycopg

TIMEOUT_SECONDS = 5
POSTGRES_DATABASES = ("demo_app", "incidentpilot")


def check_postgres() -> list[str]:
    """Run SELECT 1 against each expected database; return error messages."""
    errors: list[str] = []
    for database in POSTGRES_DATABASES:
        try:
            with psycopg.connect(
                host=os.environ.get("POSTGRES_HOST", "localhost"),
                port=int(os.environ.get("POSTGRES_PORT", "5432")),
                user=os.environ["POSTGRES_USER"],
                password=os.environ["POSTGRES_PASSWORD"],
                dbname=database,
                connect_timeout=TIMEOUT_SECONDS,
            ) as conn:
                conn.execute("SELECT 1")
            print(f"OK   postgres/{database}")
        except (psycopg.Error, KeyError) as exc:
            errors.append(f"postgres/{database}: {type(exc).__name__}: {exc}")
    return errors


def check_qdrant() -> list[str]:
    """Call Qdrant's collections endpoint; return error messages."""
    url = os.environ.get("QDRANT_URL", "http://localhost:6333").rstrip("/") + "/collections"
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
            status = json.load(response).get("status")
        if status != "ok":
            return [f"qdrant: unexpected status {status!r}"]
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return [f"qdrant: {type(exc).__name__}: {exc}"]
    print("OK   qdrant")
    return []


def main() -> int:
    errors = check_postgres() + check_qdrant()
    for error in errors:
        print(f"FAIL {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
