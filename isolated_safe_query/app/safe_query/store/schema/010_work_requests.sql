-- Long jobs started from a screen. The front door service picks them up; the dashboard only asks.
SET search_path = safe_query;

CREATE TABLE work_requests (
  request_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind         text NOT NULL CHECK (kind IN ('ask_again', 'test_run', 'improve')),
  job_id       text,                          -- ask_again: the new request's job number
  detail       jsonb NOT NULL DEFAULT '{}',
  asked_by     text NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  started_at   timestamptz,
  finished_at  timestamptz,
  error        text
);
-- the same work is queued once: a button pressed twice adds nothing
CREATE UNIQUE INDEX work_requests_waiting ON work_requests (kind, detail) WHERE finished_at IS NULL;
GRANT SELECT, INSERT, UPDATE ON work_requests TO sq_app;
