"""Short-term memory: LangGraph checkpoints in Postgres, so a run resumes after a restart."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool

from incidentpilot.workflow.settings import WorkflowSettings
from incidentpilot.workflow.state import STATE_TYPES

# Only our own state classes are rebuilt from a checkpoint; anything else is refused, so a row
# written to the checkpoint tables by someone else cannot make the workflow run arbitrary code.
SERIALIZER = JsonPlusSerializer(allowed_msgpack_modules=STATE_TYPES)


CONNECTION_KWARGS: dict[str, Any] = {
    "autocommit": True,
    "prepare_threshold": 0,
    "row_factory": dict_row,
}


def pool(settings: WorkflowSettings, size: int = 4) -> ConnectionPool[Connection[DictRow]]:
    """A connection pool on IncidentPilot's schema, shared by the checkpointer and the API."""
    return ConnectionPool(
        settings.conninfo(),
        connection_class=Connection[DictRow],
        min_size=1,
        max_size=size,
        kwargs=CONNECTION_KWARGS,
        open=True,
    )


def saver(connections: ConnectionPool[Connection[DictRow]]) -> PostgresSaver:
    checkpointer = PostgresSaver(connections, serde=SERIALIZER)
    checkpointer.setup()
    return checkpointer


def postgres_connection(settings: WorkflowSettings) -> Connection[Any]:
    return Connection.connect(settings.conninfo(), **CONNECTION_KWARGS)


@contextmanager
def postgres_checkpointer(settings: WorkflowSettings) -> Iterator[PostgresSaver]:
    """A checkpointer on IncidentPilot's `workflow` schema; creates its tables if needed."""
    with postgres_connection(settings) as conn:
        saver = PostgresSaver(conn, serde=SERIALIZER)
        saver.setup()
        yield saver
