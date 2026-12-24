"""Short-term memory: LangGraph checkpoints in Postgres, so a run resumes after a restart."""

from collections.abc import Iterator
from contextlib import contextmanager

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg import Connection
from psycopg.rows import dict_row

from incidentpilot.workflow.settings import WorkflowSettings
from incidentpilot.workflow.state import STATE_TYPES

# Only our own state classes are rebuilt from a checkpoint; anything else is refused, so a row
# written to the checkpoint tables by someone else cannot make the workflow run arbitrary code.
SERIALIZER = JsonPlusSerializer(allowed_msgpack_modules=STATE_TYPES)


@contextmanager
def postgres_checkpointer(settings: WorkflowSettings) -> Iterator[PostgresSaver]:
    """A checkpointer on IncidentPilot's `workflow` schema; creates its tables if needed."""
    with Connection.connect(
        settings.conninfo(), autocommit=True, prepare_threshold=0, row_factory=dict_row
    ) as conn:
        saver = PostgresSaver(conn, serde=SERIALIZER)
        saver.setup()
        yield saver
