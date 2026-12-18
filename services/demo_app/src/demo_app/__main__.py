"""Command line: `uv run python -m demo_app migrate | seed [--reset] | serve`."""

import argparse
from pathlib import Path

import uvicorn
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, create_engine

from demo_app.app import create_app
from demo_app.fx_stub import FxStubSettings, create_stub_app
from demo_app.seed import SeedSizes, seed
from demo_app.settings import Settings
from demo_app.worker import MAX_CONCURRENCY, Worker


def migrate(url: URL) -> None:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    config.attributes["url"] = url
    command.upgrade(config, "head")


def run_worker(settings: Settings) -> None:
    engine = create_engine(
        settings.database_url(),
        pool_size=MAX_CONCURRENCY + 2,
        pool_pre_ping=True,
        connect_args={
            "application_name": "demo-worker",
            "options": f"-c statement_timeout={settings.db_statement_timeout_ms}",
        },
    )
    worker = Worker(engine, settings.worker_concurrency, settings.reconciliation_interval_seconds)
    worker.start()
    try:
        worker.wait()
    except KeyboardInterrupt:
        worker.stop()


def main() -> None:
    parser = argparse.ArgumentParser(prog="demo_app")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="apply database migrations")
    seed_parser = commands.add_parser("seed", help="load deterministic seed data")
    seed_parser.add_argument("--reset", action="store_true", help="delete existing data first")
    commands.add_parser("serve", help="run the API")
    commands.add_parser("worker", help="run the background worker")
    commands.add_parser("fx-stub", help="run the FX rate provider stub")
    args = parser.parse_args()

    if args.command == "fx-stub":
        stub_settings = FxStubSettings()
        uvicorn.run(
            create_stub_app(stub_settings),
            host=stub_settings.fx_stub_host,
            port=stub_settings.fx_stub_port,
        )
        return
    settings = Settings()
    if args.command == "migrate":
        migrate(settings.database_url())
    elif args.command == "seed":
        loaded = seed(create_engine(settings.database_url()), SeedSizes(), reset=args.reset)
        print("seeded" if loaded else "data already present; use --reset to reload")
    elif args.command == "worker":
        run_worker(settings)
    else:
        uvicorn.run(create_app(settings), host=settings.demo_api_host, port=settings.demo_api_port)


if __name__ == "__main__":
    main()
