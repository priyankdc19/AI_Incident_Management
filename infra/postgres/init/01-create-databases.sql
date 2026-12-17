-- Runs once, on first start of an empty postgres_data volume.
-- The `incidentpilot` database is created by POSTGRES_DB in docker-compose.yml.
CREATE DATABASE demo_app;
