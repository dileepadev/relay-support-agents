-- Migration 0007: grants on the LangGraph checkpoint tables (#21). Never edit: add a migration.
--
-- The orchestrator runs in the API process, so only the API's role reads and writes
-- checkpoints. The MCP server never sees conversation state.

DO $$
DECLARE
  s TEXT := quote_ident(current_schema());
BEGIN
  EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %1$s.checkpoint_migrations, '
    '%1$s.checkpoints, %1$s.checkpoint_blobs, %1$s.checkpoint_writes TO relay_support_agents_api', s);
END
$$;
