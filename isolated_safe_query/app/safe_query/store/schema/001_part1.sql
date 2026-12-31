-- Safe Query's own database, part 1 (architecture section 27).
-- Owned by sq_owner. Safe Query runs as sq_app, which may add to the records but
-- never change or delete them (section 24). No table holds a password or secret.

CREATE SCHEMA IF NOT EXISTS safe_query AUTHORIZATION sq_owner;
SET search_path = safe_query;

-- A fixed rule that refuses any change to a record. The second lock, after the grants.
CREATE OR REPLACE FUNCTION forbid_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'records in % can only be added to, never changed or deleted', TG_TABLE_NAME
    USING ERRCODE = 'insufficient_privilege';
END $$;

-- ---------------------------------------------------------------- records (append only)
CREATE TABLE audit_log (
  audit_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job_id         text NOT NULL,
  event          text NOT NULL,            -- received, finished
  agent          text,
  responsible    text,
  request        text,                      -- private values hidden
  why            text,
  source         text,
  template       text,
  query          text,                      -- text values hidden
  tables_used    text[],
  status         text,
  reason_code    text,
  checks         jsonb,
  result_summary text,                      -- e.g. "5 rows, 2 columns, client_name masked"; never rows
  rows_returned  integer,
  masked_columns text[],
  duration_ms    integer,
  created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_log_job ON audit_log (job_id);

CREATE TABLE step_events (
  event_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job_id      text NOT NULL,
  step        integer NOT NULL,
  step_name   text NOT NULL,
  actor       text NOT NULL,               -- "fixed rule" or the agent's name
  try_number  integer NOT NULL DEFAULT 1,
  started_at  timestamptz NOT NULL,
  ended_at    timestamptz,
  decision    text,
  reason      text,
  detail      jsonb,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX step_events_job ON step_events (job_id);

CREATE TABLE stop_events (
  event_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  scope      text NOT NULL CHECK (scope IN ('request', 'everything')),
  job_id     text,
  action     text NOT NULL CHECK (action IN ('stop', 'resume', 'continue')),
  who        text NOT NULL,
  why        text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE feedback (
  feedback_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job_id      text NOT NULL,
  reporter    text NOT NULL,
  why         text NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);
-- Status changes of a report are new rows, so nothing is ever changed.
CREATE TABLE feedback_events (
  event_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  feedback_id bigint NOT NULL REFERENCES feedback,
  status      text NOT NULL CHECK (status IN ('open', 'confirmed', 'turned_down')),
  by_whom     text NOT NULL,
  right_query text,
  reason      text,
  created_at  timestamptz NOT NULL DEFAULT now()
);

-- The manager's switches and limits. Every change is a new row with who, when and why;
-- the current value is the newest row.
CREATE TABLE settings (
  setting_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  agent      text NOT NULL,                -- '*' means every agent
  source     text NOT NULL,                -- '*' means every source
  switch     text NOT NULL,
  value      text NOT NULL,
  changed_by text NOT NULL,
  why        text NOT NULL,
  changed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX settings_lookup ON settings (agent, source, switch, setting_id DESC);

CREATE TABLE column_label_history (
  event_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source       text NOT NULL,
  schema_name  text NOT NULL,
  table_name   text NOT NULL,
  column_name  text NOT NULL,
  label        text NOT NULL,
  how_known    text NOT NULL,
  suggested_by text,
  confirmed_by text,
  created_at   timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- current state
CREATE TABLE column_labels (
  source       text NOT NULL,
  schema_name  text NOT NULL,
  table_name   text NOT NULL,
  column_name  text NOT NULL,
  label        text NOT NULL CHECK (label IN ('private', 'safe', 'not_sure')),
  how_known    text NOT NULL,              -- name, values, catalog, label helper, person
  suggested_by text,
  confirmed_by text,
  updated_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (source, schema_name, table_name, column_name)
);

-- The copy that can't be changed (section 24): which audit records are in blob storage.
CREATE TABLE audit_copies (
  audit_id   bigint PRIMARY KEY REFERENCES audit_log,
  blob_name  text NOT NULL,
  copied_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE access_rights (
  agent       text PRIMARY KEY,
  team        text NOT NULL,
  responsible text NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE access_tables (
  agent      text NOT NULL REFERENCES access_rights,
  source     text NOT NULL,
  table_name text NOT NULL,                -- SCHEMA.TABLE
  PRIMARY KEY (agent, source, table_name)
);

CREATE TABLE query_jobs (
  job_id            text PRIMARY KEY,
  agent             text NOT NULL,
  source            text,
  status            text NOT NULL,
  database_query_id text,
  query             text,                  -- text values hidden
  started_at        timestamptz NOT NULL DEFAULT now(),
  last_checked_at   timestamptz,
  mailed_to         text,
  mailed_at         timestamptz,
  continued_by      text,
  stopped_by        text,
  stop_reason       text,
  masked_result     jsonb,                 -- the governed result, masked; kept 24 hours
  result_expires_at timestamptz,
  updated_at        timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE verified_examples (
  example_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source      text NOT NULL,
  question    text NOT NULL,
  query       text NOT NULL,
  origin      text NOT NULL CHECK (origin IN ('approved', 'corrected mistake')),
  approved_by text NOT NULL,
  feedback_id bigint REFERENCES feedback,
  created_at  timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- the two locks
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['audit_log', 'step_events', 'stop_events', 'feedback', 'feedback_events',
                           'settings', 'column_label_history', 'audit_copies']
  LOOP
    EXECUTE format('CREATE TRIGGER %I_append_only BEFORE UPDATE OR DELETE ON %I
                    FOR EACH ROW EXECUTE FUNCTION forbid_change()', t, t);
    EXECUTE format('CREATE TRIGGER %I_no_truncate BEFORE TRUNCATE ON %I
                    FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t, t);
    EXECUTE format('GRANT SELECT, INSERT ON %I TO sq_app', t);
  END LOOP;
END $$;

GRANT USAGE ON SCHEMA safe_query TO sq_app;
GRANT SELECT, INSERT, UPDATE ON column_labels, query_jobs TO sq_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON access_rights, access_tables TO sq_app;
GRANT SELECT, INSERT ON verified_examples TO sq_app;
GRANT DELETE ON query_jobs TO sq_app;   -- housekeeping: masked results expire after 24 hours
