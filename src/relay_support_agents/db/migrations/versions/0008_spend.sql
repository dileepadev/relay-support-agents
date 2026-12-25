-- Migration 0008: what the models cost (#45). Never edit: add a migration.
--
-- The agent API adds each turn's cost to its conversation and to the day's total. The ops view
-- reads cost per conversation; the daily budget cap (DAILY_BUDGET_USD) stops the agents once
-- the day's total reaches it. Days are UTC dates.

ALTER TABLE conversations
  ADD COLUMN cost_usd NUMERIC(12, 6) NOT NULL DEFAULT 0 CHECK (cost_usd >= 0);

CREATE TABLE daily_spend (
  day         DATE PRIMARY KEY,
  cost_usd    NUMERIC(12, 6) NOT NULL DEFAULT 0 CHECK (cost_usd >= 0),
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

DO $$
DECLARE
  s TEXT := quote_ident(current_schema());
BEGIN
  EXECUTE format('GRANT SELECT, INSERT, UPDATE ON %s.daily_spend TO relay_support_agents_api', s);
END
$$;
