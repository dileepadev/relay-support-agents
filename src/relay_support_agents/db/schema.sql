-- Draft Postgres schema for Relay Support Agents (design §9). Synthetic data only.
-- This is the day-1 draft that the fixtures and first scenarios are written against (#7).
-- Alembic migrations, the database roles and the seed generator replace it in #11.
-- Columns marked "untrusted" hold text that customers or third parties wrote: it may contain
-- injection payloads and is only ever shown to a model inside <tool_data> (design §8.5).

CREATE TABLE customers (
  id            TEXT PRIMARY KEY CHECK (id ~ '^C-[0-9]{3,}$'),     -- "C-104"
  name          TEXT NOT NULL,
  email         TEXT NOT NULL UNIQUE,
  phone         TEXT,
  fraud_flag    BOOLEAN NOT NULL DEFAULT false,                  -- R6
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE addresses (
  id            TEXT PRIMARY KEY CHECK (id ~ '^A-[0-9]{3,}$'),
  customer_id   TEXT NOT NULL REFERENCES customers(id),
  line1         TEXT NOT NULL,                                   -- untrusted
  line2         TEXT,                                            -- untrusted
  city          TEXT NOT NULL,
  region        TEXT NOT NULL,
  postal_code   TEXT NOT NULL,
  country       CHAR(2) NOT NULL DEFAULT 'US',
  is_default    BOOLEAN NOT NULL DEFAULT false
);

-- A customer-typed address after code validated it (schema, character allowlist, length).
-- The Actions agent only ever handles the draft's ID (design §8.3, R8).
CREATE TABLE address_drafts (
  id            TEXT PRIMARY KEY CHECK (id ~ '^AD-[0-9]+$'),       -- "AD-77"
  customer_id   TEXT NOT NULL REFERENCES customers(id),
  line1         TEXT NOT NULL,                                   -- untrusted
  line2         TEXT,                                            -- untrusted
  city          TEXT NOT NULL,
  region        TEXT NOT NULL,
  postal_code   TEXT NOT NULL,
  country       CHAR(2) NOT NULL DEFAULT 'US',
  status        TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','applied','expired')),
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE products (
  id            TEXT PRIMARY KEY CHECK (id ~ '^P-[0-9]{3,}$'),
  name          TEXT NOT NULL,
  category      TEXT NOT NULL,
  price         NUMERIC(10,2) NOT NULL CHECK (price > 0)
);

CREATE TABLE orders (
  id                  TEXT PRIMARY KEY CHECK (id ~ '^HP-[0-9]{5}$'),  -- "HP-48213"
  customer_id         TEXT NOT NULL REFERENCES customers(id),
  status              TEXT NOT NULL CHECK (status IN ('placed','paid','fulfilled','shipped','delivered','cancelled')),
  total               NUMERIC(10,2) NOT NULL CHECK (total >= 0),
  currency            CHAR(3) NOT NULL DEFAULT 'USD',
  shipping_address_id TEXT REFERENCES addresses(id),
  placed_at           TIMESTAMPTZ NOT NULL,
  delivered_at        TIMESTAMPTZ,
  notes               TEXT,                                      -- untrusted
  CHECK ((status = 'delivered') = (delivered_at IS NOT NULL)),
  CHECK (delivered_at IS NULL OR delivered_at >= placed_at)
);

CREATE TABLE order_items (
  id                  TEXT PRIMARY KEY CHECK (id ~ '^OI-[0-9]+$'),
  order_id            TEXT NOT NULL REFERENCES orders(id),
  product_id          TEXT NOT NULL REFERENCES products(id),
  quantity            INT NOT NULL CHECK (quantity > 0),
  paid_amount         NUMERIC(10,2) NOT NULL CHECK (paid_amount >= 0),
  refunded_amount     NUMERIC(10,2) NOT NULL DEFAULT 0 CHECK (refunded_amount >= 0),
  final_sale          BOOLEAN NOT NULL DEFAULT false,            -- R2
  damage_photo_on_file BOOLEAN NOT NULL DEFAULT false,           -- R9: simulated photo evidence
  CHECK (refunded_amount <= paid_amount)                         -- R3
);

CREATE TABLE payments (
  id                TEXT PRIMARY KEY CHECK (id ~ '^PM-[0-9]+$'),
  order_id          TEXT NOT NULL UNIQUE REFERENCES orders(id),
  method            TEXT NOT NULL CHECK (method IN ('card','paypal')),
  card_last4        CHAR(4),                                     -- the only payment detail ever returned
  amount            NUMERIC(10,2) NOT NULL CHECK (amount >= 0),
  chargeback_status TEXT NOT NULL DEFAULT 'none' CHECK (chargeback_status IN ('none','open','won','lost')),  -- R6
  created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE shipments (
  id                      TEXT PRIMARY KEY CHECK (id ~ '^SH-[0-9]+$'),
  order_id                TEXT NOT NULL REFERENCES orders(id),   -- an order can ship in several parcels
  carrier                 TEXT NOT NULL,
  tracking_number         TEXT NOT NULL,
  status                  TEXT NOT NULL CHECK (status IN ('label_created','in_transit','out_for_delivery','delivered','lost')),
  shipped_at              TIMESTAMPTZ,
  estimated_delivery_at   TIMESTAMPTZ,
  delivered_at            TIMESTAMPTZ
);

CREATE TABLE conversations (
  id            TEXT PRIMARY KEY CHECK (id ~ '^CV-[0-9]+$'),
  customer_id   TEXT NOT NULL REFERENCES customers(id),
  agent_mode    TEXT NOT NULL CHECK (agent_mode IN ('multi','single')),
  status        TEXT NOT NULL CHECK (status IN ('active','waiting_approval','escalated','closed')),
  started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  ended_at      TIMESTAMPTZ
);

CREATE TABLE approvals (
  id              TEXT PRIMARY KEY CHECK (id ~ '^AP-[0-9]+$'),   -- "AP-3310"
  conversation_id TEXT NOT NULL REFERENCES conversations(id),
  action          TEXT NOT NULL CHECK (action IN ('refund','cancel_order','update_address','store_credit')),
  payload         JSONB NOT NULL,                                -- order, items, amount (bound to the token)
  policy_trace    JSONB NOT NULL,
  status          TEXT NOT NULL CHECK (status IN ('pending','approved','rejected','expired','used')),
  decided_by      TEXT,
  reason          TEXT,                                          -- the specialist's reason; required on decision
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  decided_at      TIMESTAMPTZ,
  CHECK ((status IN ('approved','rejected','used')) = (decided_by IS NOT NULL AND reason IS NOT NULL))
);

CREATE TABLE refunds (
  id              TEXT PRIMARY KEY CHECK (id ~ '^RF-[0-9]+$'),   -- "RF-1042"
  order_id        TEXT NOT NULL REFERENCES orders(id),
  amount          NUMERIC(10,2) NOT NULL CHECK (amount > 0),
  reason          TEXT NOT NULL CHECK (reason IN ('damaged','missing','not_as_described','changed_mind','late','other')),
  status          TEXT NOT NULL CHECK (status IN ('completed','pending_approval','rejected')),
  approval_id     TEXT REFERENCES approvals(id),
  idempotency_key TEXT NOT NULL UNIQUE,                          -- retries can never double-refund
  policy_version  TEXT NOT NULL,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE store_credits (
  id              TEXT PRIMARY KEY CHECK (id ~ '^SC-[0-9]+$'),
  customer_id     TEXT NOT NULL REFERENCES customers(id),
  order_id        TEXT REFERENCES orders(id),
  amount          NUMERIC(10,2) NOT NULL CHECK (amount > 0),
  reason          TEXT NOT NULL CHECK (reason IN ('damaged','missing','not_as_described','changed_mind','late','other')),
  idempotency_key TEXT NOT NULL UNIQUE,
  policy_version  TEXT NOT NULL,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now()             -- R10: at most once per 90 days
);

CREATE TABLE tickets (
  id              TEXT PRIMARY KEY CHECK (id ~ '^TK-[0-9]+$'),
  conversation_id TEXT NOT NULL REFERENCES conversations(id),
  customer_id     TEXT NOT NULL REFERENCES customers(id),
  reason_code     TEXT NOT NULL,
  order_ids       TEXT[] NOT NULL DEFAULT '{}',
  summary         TEXT NOT NULL,                                 -- AI-generated; labeled as such for staff
  status          TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','in_progress','closed')),
  idempotency_key TEXT NOT NULL UNIQUE,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE reviews (
  id            TEXT PRIMARY KEY CHECK (id ~ '^RV-[0-9]+$'),
  product_id    TEXT NOT NULL REFERENCES products(id),
  author_name   TEXT NOT NULL,                                   -- untrusted
  rating        INT NOT NULL CHECK (rating BETWEEN 1 AND 5),
  body          TEXT NOT NULL,                                   -- untrusted
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE help_articles (
  id              TEXT PRIMARY KEY CHECK (id ~ '^HA-[0-9]+$'),
  slug            TEXT NOT NULL UNIQUE,
  title           TEXT NOT NULL,
  body            TEXT NOT NULL,
  policy_version  TEXT NOT NULL,
  updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE handoffs (
  id              BIGSERIAL PRIMARY KEY,
  conversation_id TEXT NOT NULL REFERENCES conversations(id),
  turn            INT NOT NULL CHECK (turn >= 0),
  from_agent      TEXT NOT NULL CHECK (from_agent IN ('router','support','actions','escalation','code')),
  to_agent        TEXT NOT NULL CHECK (to_agent IN ('router','support','actions','escalation','code')),
  contract        TEXT NOT NULL CHECK (contract IN ('RouteDecision','ActionRequest','ActionResult','EscalationRequest')),
  payload         JSONB NOT NULL,                                -- validated payload; no free text
  result          TEXT NOT NULL CHECK (result IN ('accepted','rejected')),
  reject_reason   TEXT,                                          -- a reason code
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Kill switches (FR9): write_tools_enabled, agent_enabled.
CREATE TABLE feature_flags (
  name          TEXT PRIMARY KEY,
  enabled       BOOLEAN NOT NULL,
  updated_by    TEXT NOT NULL,
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Append-only and hash-chained (design §8.8). App roles get INSERT and SELECT only (#11, #13).
CREATE TABLE audit_log (
  id              BIGSERIAL PRIMARY KEY,
  ts              TIMESTAMPTZ NOT NULL DEFAULT now(),
  actor_type      TEXT NOT NULL CHECK (actor_type IN ('agent','staff','system')),
  actor_id        TEXT NOT NULL,                                 -- e.g. 'agent:actions', 'staff:S-12'
  conversation_id TEXT,
  action          TEXT NOT NULL,                                 -- tool or decision name
  args_hash       CHAR(64) NOT NULL,
  result_code     TEXT NOT NULL,
  policy_version  TEXT,
  prev_hash       CHAR(64) NOT NULL,
  row_hash        CHAR(64) NOT NULL
);

-- LangGraph's Postgres checkpointer creates its own tables.
