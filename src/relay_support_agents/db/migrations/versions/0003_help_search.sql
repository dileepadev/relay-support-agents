-- Migration 0003: full-text search over the help center (#15). Never edit: add a migration.
-- A stored tsvector of each article (title weighted above body) and a GIN index for
-- `search_help_center`. The app roles already have SELECT on help_articles (0002).

ALTER TABLE help_articles
  ADD COLUMN search tsvector GENERATED ALWAYS AS (
    setweight(to_tsvector('english', title), 'A') || setweight(to_tsvector('english', body), 'B')
  ) STORED;

CREATE INDEX help_articles_search_idx ON help_articles USING GIN (search);
