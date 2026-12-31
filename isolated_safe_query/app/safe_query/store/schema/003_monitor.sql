-- Milestone 9: the Query Monitor and the Ops helper.
SET search_path = safe_query;

-- Which Safe Query worker runs a job, and when it last said it is alive, so a job
-- left behind by a restart is picked up (architecture section 28).
ALTER TABLE query_jobs ADD COLUMN worker       text;
ALTER TABLE query_jobs ADD COLUMN heartbeat_at timestamptz;
ALTER TABLE query_jobs ADD COLUMN why          text;     -- private values hidden; shown in the long-query mail
ALTER TABLE query_jobs ADD COLUMN request      jsonb;    -- a template request, to pick it up after a restart
ALTER TABLE query_jobs ADD COLUMN picked_up    integer NOT NULL DEFAULT 0;

-- The Ops helper's explanations of why a request failed, was stopped or was slow.
CREATE TABLE ops_explanations (
  explanation_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job_id         text NOT NULL,
  explanation    text NOT NULL,
  instructions   text,
  created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ops_explanations_job ON ops_explanations (job_id);
CREATE INDEX stop_events_job ON stop_events (job_id);

CREATE TRIGGER ops_explanations_append_only BEFORE UPDATE OR DELETE ON ops_explanations
  FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER ops_explanations_no_truncate BEFORE TRUNCATE ON ops_explanations
  FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();
GRANT SELECT, INSERT ON ops_explanations TO sq_app;

-- Milestone 10: the Explainer's plain-words details of one step, written once when someone opens it.
CREATE TABLE step_explanations (
  explanation_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  event_id       bigint NOT NULL,
  job_id         text NOT NULL,
  explanation    text NOT NULL,
  written_by     text NOT NULL,          -- "Explainer", or "fixed rule" when the AI model was not reachable
  instructions   text,
  created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX step_explanations_event ON step_explanations (event_id);
CREATE TRIGGER step_explanations_append_only BEFORE UPDATE OR DELETE ON step_explanations
  FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER step_explanations_no_truncate BEFORE TRUNCATE ON step_explanations
  FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();
GRANT SELECT, INSERT ON step_explanations TO sq_app;
