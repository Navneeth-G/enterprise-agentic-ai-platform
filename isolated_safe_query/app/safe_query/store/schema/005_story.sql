-- The Explainer's short story of one whole request, written once each time the request moves on.
SET search_path = safe_query;

CREATE TABLE story_explanations (
  story_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  job_id         text NOT NULL,
  last_event_id  bigint NOT NULL,        -- the last step this story covers
  explanation    text NOT NULL,
  written_by     text NOT NULL,          -- "Explainer", or "fixed rule" when the AI model was not reachable
  instructions   text,
  created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX story_explanations_job ON story_explanations (job_id, last_event_id);
CREATE TRIGGER story_explanations_append_only BEFORE UPDATE OR DELETE ON story_explanations
  FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER story_explanations_no_truncate BEFORE TRUNCATE ON story_explanations
  FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();
GRANT SELECT, INSERT ON story_explanations TO sq_app;
