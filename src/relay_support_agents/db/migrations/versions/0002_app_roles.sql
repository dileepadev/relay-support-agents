-- Migration 0002: the two app roles and their grants (design §9, §8.8). Never edit: add a migration.
--
-- The roles are NOLOGIN privilege groups. Login users for each process are created outside the
-- migrations (Terraform in AWS; locally when the API and MCP server land) and made members of
-- one of these roles. Tests use SET ROLE.
-- Grants apply to the schema the migration runs in (current_schema()).
--
-- relay_support_agents_mcp: the MCP server, the only writer of domain tables. It also reads the
--   kill switches and reads and uses approvals (single-use approval tokens, R5).
-- relay_support_agents_api: the API and orchestrator. Conversations, approvals, handoffs and
--   feature flags; read-only on domain tables.
-- Both: INSERT and SELECT only on audit_log. Never UPDATE, DELETE or TRUNCATE.

DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'relay_support_agents_mcp') THEN
    CREATE ROLE relay_support_agents_mcp NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'relay_support_agents_api') THEN
    CREATE ROLE relay_support_agents_api NOLOGIN;
  END IF;
END
$$;

DO $$
DECLARE
  s TEXT := quote_ident(current_schema());
  domain_tables TEXT := 'customers, addresses, address_drafts, products, orders, order_items, '
    'payments, shipments, refunds, store_credits, tickets, reviews, help_articles';
BEGIN
  EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA %s FROM PUBLIC', s);
  EXECUTE format('GRANT USAGE ON SCHEMA %s TO relay_support_agents_mcp, relay_support_agents_api', s);

  EXECUTE format('GRANT SELECT, INSERT, UPDATE ON %s TO relay_support_agents_mcp',
    regexp_replace(domain_tables, '([a-z_]+)', s || '.\1', 'g'));
  EXECUTE format('GRANT SELECT ON %s.feature_flags, %s.conversations TO relay_support_agents_mcp', s, s);
  EXECUTE format('GRANT SELECT, UPDATE ON %s.approvals TO relay_support_agents_mcp', s);

  EXECUTE format('GRANT SELECT ON %s TO relay_support_agents_api',
    regexp_replace(domain_tables, '([a-z_]+)', s || '.\1', 'g'));
  EXECUTE format('GRANT SELECT, INSERT, UPDATE ON %s.conversations, %s.approvals, %s.handoffs, '
    '%s.feature_flags TO relay_support_agents_api', s, s, s, s);
  EXECUTE format('GRANT USAGE ON SEQUENCE %s.handoffs_id_seq TO relay_support_agents_api', s);

  EXECUTE format('GRANT SELECT, INSERT ON %s.audit_log TO relay_support_agents_mcp, relay_support_agents_api', s);
  EXECUTE format('GRANT USAGE ON SEQUENCE %s.audit_log_id_seq TO relay_support_agents_mcp, relay_support_agents_api', s);
END
$$;
