-- Migration 0004: what the write tools need (#16). Never edit: add a migration.
--
-- * ID sequences for the rows the MCP server creates, starting well above the seed's IDs.
-- * approvals.token_hash: SHA-256 of the single-use approval token. The token itself is never
--   stored (ADR 005).
-- * tool_results: the final result of each write call, keyed by its idempotency key, so a retry
--   returns the original result instead of acting twice.
-- * secure_input_requests: one-time-code checks for address changes (R8). The API creates and
--   verifies them; the MCP server only reads and consumes a verified one, so the code never
--   reaches the MCP server, the model, the logs or traces.
-- * Grants: the MCP server may now create approvals (NEEDS_APPROVAL).

CREATE SEQUENCE refund_ids START 100000;
CREATE SEQUENCE approval_ids START 100000;
CREATE SEQUENCE store_credit_ids START 100000;
CREATE SEQUENCE ticket_ids START 100000;
CREATE SEQUENCE address_ids START 100000;
CREATE SEQUENCE secure_input_ids START 100000;

ALTER TABLE approvals ADD COLUMN token_hash CHAR(64) UNIQUE;
ALTER TABLE approvals ADD CONSTRAINT approvals_token_only_when_approved
  CHECK (token_hash IS NULL OR status IN ('approved', 'used'));

CREATE TABLE tool_results (
  idempotency_key TEXT PRIMARY KEY CHECK (length(idempotency_key) BETWEEN 16 AND 128),
  customer_id     TEXT NOT NULL REFERENCES customers(id),
  tool            TEXT NOT NULL,
  args_hash       CHAR(64) NOT NULL,                             -- the call's arguments, hashed
  code            TEXT NOT NULL,
  result          JSONB NOT NULL,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE secure_input_requests (
  id               TEXT PRIMARY KEY CHECK (id ~ '^SI-[0-9]+$'),
  customer_id      TEXT NOT NULL REFERENCES customers(id),
  order_id         TEXT NOT NULL REFERENCES orders(id),
  address_draft_id TEXT NOT NULL REFERENCES address_drafts(id),
  code_hash        CHAR(64) NOT NULL,                            -- never the code itself
  status           TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','verified','used','expired')),
  attempts         INT NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at       TIMESTAMPTZ NOT NULL,
  verified_at      TIMESTAMPTZ,
  CHECK ((status IN ('verified','used')) = (verified_at IS NOT NULL))
);

DO $$
DECLARE
  s TEXT := quote_ident(current_schema());
BEGIN
  EXECUTE format('REVOKE ALL ON %s.tool_results, %s.secure_input_requests FROM PUBLIC', s, s);
  EXECUTE format('GRANT INSERT ON %s.approvals TO relay_support_agents_mcp', s);
  EXECUTE format('GRANT USAGE ON SEQUENCE %s.refund_ids, %s.approval_ids, %s.store_credit_ids, '
    '%s.ticket_ids, %s.address_ids TO relay_support_agents_mcp', s, s, s, s, s);
  EXECUTE format('GRANT SELECT, INSERT ON %s.tool_results TO relay_support_agents_mcp', s);
  EXECUTE format('GRANT SELECT ON %s.tool_results TO relay_support_agents_api', s);
  EXECUTE format('GRANT SELECT, UPDATE ON %s.secure_input_requests TO relay_support_agents_mcp', s);
  EXECUTE format('GRANT SELECT, INSERT, UPDATE ON %s.secure_input_requests TO relay_support_agents_api', s);
  EXECUTE format('GRANT USAGE ON SEQUENCE %s.secure_input_ids TO relay_support_agents_api', s);
END
$$;
