"""The audit log table, shared by the database setup step (which creates it, owned by the admin
role) and IncidentPilot (which may only add and read rows). Names are unqualified: the caller
runs this with the audit schema first on its search path.

The trigger makes the log append-only for every role, the admin included; IncidentPilot's role is
also given no UPDATE, DELETE or TRUNCATE privilege, and does not own the table or its schema.
"""

from typing import LiteralString

AUDIT_DDL: LiteralString = """
CREATE TABLE IF NOT EXISTS events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at timestamptz NOT NULL DEFAULT now(),
    incident_id text,
    source text NOT NULL,
    actor text NOT NULL,
    action text NOT NULL,
    tool text,
    args jsonb NOT NULL DEFAULT '{}',
    outcome text NOT NULL,
    attempts integer NOT NULL DEFAULT 0,
    result jsonb NOT NULL DEFAULT '{}'
);
-- instruction-like text found in the result (decision 35); added after the first release
ALTER TABLE events ADD COLUMN IF NOT EXISTS flags text[] NOT NULL DEFAULT '{}';
CREATE INDEX IF NOT EXISTS events_incident ON events (incident_id, id);
CREATE OR REPLACE FUNCTION refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'the audit log is append-only';
END
$$;
CREATE OR REPLACE TRIGGER events_append_only
    BEFORE UPDATE OR DELETE ON events FOR EACH ROW EXECUTE FUNCTION refuse_change();
CREATE OR REPLACE TRIGGER events_no_truncate
    BEFORE TRUNCATE ON events FOR EACH STATEMENT EXECUTE FUNCTION refuse_change();
"""
