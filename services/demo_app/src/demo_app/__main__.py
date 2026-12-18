"""Command line: `uv run python -m demo_app migrate | seed [--reset] | serve`."""

import argparse
from pathlib import Path

import uvicorn
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, create_engine

from demo_app.app import create_app
from demo_app.seed import SeedSizes, seed
from demo_app.settings import Settings


def migrate(url: URL) -> None:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    config.attributes["url"] = url
    command.upgrade(config, "head")


def main() -> None:
    parser = argparse.ArgumentParser(prog="demo_app")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="apply database migrations")
    seed_parser = commands.add_parser("seed", help="load deterministic seed data")
    seed_parser.add_argument("--reset", action="store_true", help="delete existing data first")
    commands.add_parser("serve", help="run the API")
    args = parser.parse_args()

    settings = Settings()
    if args.command == "migrate":
        migrate(settings.database_url())
    elif args.command == "seed":
        loaded = seed(create_engine(settings.database_url()), SeedSizes(), reset=args.reset)
        print("seeded" if loaded else "data already present; use --reset to reload")
    else:
        uvicorn.run(create_app(settings), host=settings.demo_api_host, port=settings.demo_api_port)


if __name__ == "__main__":
    main()
