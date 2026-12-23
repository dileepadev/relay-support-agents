-- Migration 0005: address drafts created by the API (#26). Never edit: add a migration.
--
-- The API validates a customer-typed address in code (agents never see it) and stores it as a
-- draft; only the draft ID crosses the handoff to the Actions agent (design §8.3, R8). The
-- MCP server keeps applying drafts as before.

CREATE SEQUENCE address_draft_ids START 100000;

DO $$
DECLARE
  s TEXT := quote_ident(current_schema());
BEGIN
  EXECUTE format('GRANT INSERT ON %s.address_drafts TO relay_support_agents_api', s);
  EXECUTE format('GRANT USAGE ON SEQUENCE %s.address_draft_ids TO relay_support_agents_api', s);
END
$$;
