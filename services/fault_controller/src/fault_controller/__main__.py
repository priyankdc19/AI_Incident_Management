"""Command line: `uv run python -m fault_controller setup|serve`."""

import argparse

import uvicorn

from demo_app.logging_setup import configure_logging
from fault_controller.app import create_app
from fault_controller.ground_truth import setup_database
from fault_controller.settings import Settings


def main() -> None:
    parser = argparse.ArgumentParser(prog="fault_controller")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup", help="create database roles, the ground_truth schema and grants")
    commands.add_parser("serve", help="run the controller API")
    args = parser.parse_args()

    # stdout only: the controller's logs name faults, so they are never shipped where agents read.
    configure_logging("fault-controller")
    settings = Settings()
    if args.command == "setup":
        setup_database(settings)
    else:
        uvicorn.run(
            create_app(settings),
            host=settings.fault_controller_host,
            port=settings.fault_controller_port,
            log_config=None,
        )


if __name__ == "__main__":
    main()
