-- Migration 0009: privacy (#46, design §15). Never edit: add a migration.
--
-- Deleting a customer anonymizes their personal fields through one function,
-- privacy_anonymize_customer. It is SECURITY DEFINER, and the API role may only EXECUTE it: the
-- API still can't UPDATE customers or addresses itself, so it can't, say, point a shipping
-- address somewhere else. Business records (orders, payments, refunds, credits, tickets) stay,
-- without their personal fields. The audit log isn't touched, so its hash chain still verifies.
--
-- Retention (db/retention.py, run as the owner role): transcripts, which live in the LangGraph
-- checkpoints, go after 30 days, and the conversation records when. Audit rows go after a year;
-- audit_anchor keeps the hash of the last pruned row, where verification then starts.

ALTER TABLE customers ADD COLUMN deleted_at TIMESTAMPTZ;
ALTER TABLE conversations ADD COLUMN transcript_deleted_at TIMESTAMPTZ;

CREATE TABLE audit_anchor (
  id          SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),  -- one row at most
  row_id      BIGINT NOT NULL,                                -- the last pruned audit row
  row_hash    CHAR(64) NOT NULL,                              -- its row_hash: the next row's prev_hash
  pruned_at   TIMESTAMPTZ NOT NULL
);

DO $do$
DECLARE
  s TEXT := quote_ident(current_schema());
BEGIN
  -- search_path is pinned to this schema, so a caller can't swap in tables of their own.
  EXECUTE format($fmt$
    CREATE FUNCTION %1$s.privacy_anonymize_customer(target TEXT, deleted TIMESTAMPTZ)
    RETURNS BOOLEAN
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = %1$s, pg_temp
    AS $fn$
    BEGIN
      UPDATE customers
        SET name = 'Deleted customer', email = 'deleted-' || id || '@deleted.invalid',
            phone = NULL, deleted_at = coalesce(deleted_at, deleted)
        WHERE id = target;
      IF NOT FOUND THEN
        RETURN false;
      END IF;
      UPDATE addresses
        SET line1 = '[deleted]', line2 = NULL, city = '[deleted]', region = '[deleted]',
            postal_code = '[deleted]'
        WHERE customer_id = target;
      UPDATE address_drafts
        SET line1 = '[deleted]', line2 = NULL, city = '[deleted]', region = '[deleted]',
            postal_code = '[deleted]',
            status = CASE WHEN status = 'pending' THEN 'expired' ELSE status END
        WHERE customer_id = target;
      UPDATE orders SET notes = NULL WHERE customer_id = target;
      UPDATE tickets SET summary = '[deleted]' WHERE customer_id = target;
      UPDATE tool_results SET result = '{}' WHERE customer_id = target;
      DELETE FROM secure_input_requests WHERE customer_id = target;
      UPDATE approvals SET status = 'expired'
        WHERE status = 'pending'
          AND conversation_id IN (SELECT id FROM conversations WHERE customer_id = target);
      UPDATE conversations
        SET status = 'closed', ended_at = coalesce(ended_at, deleted)
        WHERE customer_id = target;
      RETURN true;
    END
    $fn$
  $fmt$, s);
  EXECUTE format('REVOKE ALL ON FUNCTION %s.privacy_anonymize_customer(TEXT, TIMESTAMPTZ) '
    'FROM PUBLIC', s);
  EXECUTE format('GRANT EXECUTE ON FUNCTION %s.privacy_anonymize_customer(TEXT, TIMESTAMPTZ) '
    'TO relay_support_agents_api', s);
  EXECUTE format('GRANT SELECT ON %s.audit_anchor TO relay_support_agents_api', s);
END
$do$;
