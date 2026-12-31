-- Every full run of the test questions and how each question went, so quality can be seen over time.
SET search_path = safe_query;

CREATE TABLE test_runs (
  run_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  started_at    timestamptz NOT NULL,
  finished_at   timestamptz NOT NULL DEFAULT now(),
  model         text NOT NULL,
  instructions  jsonb NOT NULL DEFAULT '{}',
  right_count   integer NOT NULL,
  total         integer NOT NULL,
  per_agent     jsonb NOT NULL DEFAULT '{}',
  asked_by      text NOT NULL
);
CREATE TABLE test_run_cases (
  run_id       bigint NOT NULL REFERENCES test_runs,
  case_id      text NOT NULL,
  question     text NOT NULL,
  kind         text NOT NULL,
  is_right     boolean NOT NULL,
  status       text NOT NULL,
  reason_code  text,
  query        text,
  job_id       text,
  seconds      real
);
CREATE INDEX test_run_cases_run ON test_run_cases (run_id);
GRANT SELECT, INSERT ON test_runs, test_run_cases TO sq_app;
