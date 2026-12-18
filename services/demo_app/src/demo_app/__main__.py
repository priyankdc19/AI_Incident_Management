"""Command line: `uv run python -m demo_app <command>`; run with --help for the list."""

import argparse
from pathlib import Path

import uvicorn
from alembic import command
from alembic.config import Config
from prometheus_client import start_http_server
from sqlalchemy import URL, create_engine

from demo_app.app import create_app
from demo_app.fx_stub import FxStubSettings, create_stub_app
from demo_app.logging_setup import configure_logging
from demo_app.metrics import WORKER_REGISTRY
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
    start_http_server(
        settings.worker_metrics_port, addr=settings.worker_metrics_host, registry=WORKER_REGISTRY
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
    commands.add_parser("setup", help="migrate, then seed if the database is empty")
    commands.add_parser("serve", help="run the API")
    commands.add_parser("worker", help="run the background worker")
    commands.add_parser("fx-stub", help="run the FX rate provider stub")
    args = parser.parse_args()

    if args.command == "fx-stub":
        # The stub plays an external provider: its logs stay on stdout and are not collected.
        configure_logging("fx-stub")
        stub_settings = FxStubSettings()
        uvicorn.run(
            create_stub_app(stub_settings),
            host=stub_settings.fx_stub_host,
            port=stub_settings.fx_stub_port,
            log_config=None,
            access_log=False,
        )
        return
    settings = Settings()
    # Only the long-running services write log files; Alloy ships those to Loki.
    services = {"serve": "demo-api", "worker": "demo-worker"}
    if args.command in services:
        configure_logging(services[args.command], settings.log_dir)
    else:
        configure_logging("demo-setup")
    if args.command == "migrate":
        migrate(settings.database_url())
    elif args.command == "setup":
        migrate(settings.database_url())
        seed(create_engine(settings.database_url()), SeedSizes())
    elif args.command == "seed":
        loaded = seed(create_engine(settings.database_url()), SeedSizes(), reset=args.reset)
        print("seeded" if loaded else "data already present; use --reset to reload")
    elif args.command == "worker":
        run_worker(settings)
    else:
        uvicorn.run(
            create_app(settings),
            host=settings.demo_api_host,
            port=settings.demo_api_port,
            log_config=None,
            access_log=False,
        )


if __name__ == "__main__":
    main()
