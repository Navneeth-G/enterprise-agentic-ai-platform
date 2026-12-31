-- One record for each call to an agent, for the developer view. No result rows and no private values.
-- Unlike the audit log, these records may be removed: they are kept for 90 days.
SET search_path = safe_query;

CREATE TABLE agent_calls (
  call_id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job_id                text NOT NULL,
  agent                 text NOT NULL,         -- context_finder, query_writer, ...
  instructions_version  text,
  model                 text NOT NULL,
  started_at            timestamptz NOT NULL,
  duration_ms           integer NOT NULL,
  input_tokens          integer,
  output_tokens         integer,
  outcome               text NOT NULL CHECK (outcome IN ('ok', 'unusable', 'unavailable')),
  given                 jsonb NOT NULL,
  answered              jsonb,
  lookups               jsonb NOT NULL DEFAULT '[]',
  created_at            timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX agent_calls_job ON agent_calls (job_id, call_id);
CREATE INDEX agent_calls_agent ON agent_calls (agent, created_at);
GRANT SELECT, INSERT, DELETE ON agent_calls TO sq_app;
