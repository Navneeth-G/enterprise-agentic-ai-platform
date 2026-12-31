-- Part 2 (milestones 11 to 14): changes, approvals and backups.
-- Like every record these can only be added to: a decision or a new state is a new row.
SET search_path = safe_query;

-- One change waiting for, or past, its approvals. Approvals belong to one exact query (query_hash).
CREATE TABLE change_requests (
  job_id           text NOT NULL,
  query_hash       text NOT NULL,
  agent            text NOT NULL,
  responsible      text,
  source           text NOT NULL,
  kind             text NOT NULL CHECK (kind IN ('insert', 'update', 'delete')),
  table_name       text NOT NULL,
  query_shown      text NOT NULL,          -- text values hidden unless they belong to a safe column
  why              text,
  preview_rows     integer NOT NULL,
  examples         jsonb,                  -- masked example rows, like any read
  description      text,                   -- the Explainer's plain words for the approvers
  approvals_needed integer NOT NULL,
  approvers_list   text NOT NULL,
  backup_on        boolean NOT NULL,
  size_limit_hit   boolean NOT NULL,
  expires_at       timestamptz NOT NULL,
  created_at       timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (job_id, query_hash)
);

CREATE TABLE change_events (
  event_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job_id     text NOT NULL,
  query_hash text,
  event      text NOT NULL CHECK (event IN ('requested', 'approvers mailed', 'approved', 'rejected', 'expired',
                                            'stopped', 'changed', 'mismatch', 'failed', 'backup failed',
                                            'undo requested', 'undone', 'undo failed')),
  by_whom    text,
  why        text,
  rows       integer,
  backup_id  text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX change_events_job ON change_events (job_id);

-- Safe Query's own backup space holds the copies (blob storage, never shown); these rows only say where.
CREATE SEQUENCE backup_numbers;
CREATE TABLE backups (
  backup_id   text PRIMARY KEY,           -- b-0001
  job_id      text NOT NULL,
  source      text NOT NULL,
  table_name  text NOT NULL,
  kind        text NOT NULL,
  key_columns text[] NOT NULL,
  columns     text[] NOT NULL,
  row_count   integer NOT NULL,
  blob_name   text NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  expires_at  timestamptz NOT NULL
);

CREATE TABLE backup_events (
  event_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  backup_id      text NOT NULL REFERENCES backups,
  event          text NOT NULL CHECK (event IN ('kept longer', 'reminded', 'deleted', 'used for undo')),
  by_whom        text NOT NULL,
  why            text,
  new_expires_at timestamptz,
  created_at     timestamptz NOT NULL DEFAULT now()
);

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['change_requests', 'change_events', 'backups', 'backup_events']
  LOOP
    EXECUTE format('CREATE TRIGGER %I_append_only BEFORE UPDATE OR DELETE ON %I
                    FOR EACH ROW EXECUTE FUNCTION forbid_change()', t, t);
    EXECUTE format('CREATE TRIGGER %I_no_truncate BEFORE TRUNCATE ON %I
                    FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t, t);
    EXECUTE format('GRANT SELECT, INSERT ON %I TO sq_app', t);
  END LOOP;
END $$;
GRANT USAGE ON SEQUENCE backup_numbers TO sq_app;
