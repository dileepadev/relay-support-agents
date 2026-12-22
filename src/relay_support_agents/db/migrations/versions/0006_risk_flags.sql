-- Migration 0006: conversation risk flags (#24). Never edit: add a migration.
--
-- The input guard sets a flag on the conversation when it suspects prompt injection. The MCP
-- server reads it when it decides money movement: a flagged conversation never auto-approves
-- a refund or grants credit without a human (design §8.5). The API already has UPDATE on
-- conversations and the MCP server SELECT.

ALTER TABLE conversations
  ADD COLUMN risk_flags TEXT[] NOT NULL DEFAULT '{}'
  CHECK (risk_flags <@ ARRAY['injection_suspected', 'fraud_flag', 'chargeback_open', 'abusive']);
