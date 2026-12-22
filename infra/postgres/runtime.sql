-- Run as the migration owner in a dedicated database and schema.
-- The operator provisions aetheris_app separately, with no DDL or owner privileges.
GRANT USAGE ON SCHEMA public TO aetheris_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON investigation_contexts, workspace_items, app_evaluations TO aetheris_app;
GRANT SELECT, INSERT, DELETE ON app_reports TO aetheris_app;
GRANT SELECT ON alembic_version TO aetheris_app;
GRANT SELECT, INSERT ON ingested_events, run_results, policy_versions,
    decisions, audit_events, canary_windows TO aetheris_app;
GRANT SELECT, INSERT, UPDATE (sealed, digest) ON runs TO aetheris_app;
GRANT SELECT, INSERT, UPDATE ON request_quotas TO aetheris_app;
GRANT USAGE ON SEQUENCE policy_versions_id_seq TO aetheris_app;
