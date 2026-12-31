-- Milestone 7: the Label helper's suggestions, the feedback loop's results.
-- Like every record, these can only be added to; a decision is a new row.
SET search_path = safe_query;

CREATE TABLE label_suggestions (
  suggestion_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source          text NOT NULL,
  schema_name     text NOT NULL,
  table_name      text NOT NULL,
  column_name     text NOT NULL,
  suggested_label text NOT NULL CHECK (suggested_label IN ('private', 'safe', 'not_sure')),
  why             text NOT NULL,
  profile         jsonb NOT NULL,         -- the column's summary the Label helper saw: never values
  instructions    text,
  created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE label_decisions (
  decision_id   bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  suggestion_id bigint NOT NULL REFERENCES label_suggestions,
  decision      text NOT NULL CHECK (decision IN ('confirmed', 'turned_down')),
  label         text CHECK (label IN ('private', 'safe', 'not_sure')),
  by_whom       text NOT NULL,
  why           text,
  created_at    timestamptz NOT NULL DEFAULT now()
);

-- A confirmed mistake joins the test list, checked after every change, forever.
CREATE TABLE test_questions (
  question_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source          text NOT NULL,
  agent           text NOT NULL,
  question        text NOT NULL,
  reference_query text NOT NULL,
  feedback_id     bigint REFERENCES feedback,
  added_by        text NOT NULL,
  created_at      timestamptz NOT NULL DEFAULT now()
);

-- Meanings fixed by people. They win over the catalog file until the knowledge base has them.
CREATE TABLE catalog_fixes (
  fix_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source      text NOT NULL,
  table_name  text NOT NULL,              -- SCHEMA.TABLE
  column_name text NOT NULL,
  meaning     text NOT NULL,
  feedback_id bigint REFERENCES feedback,
  by_whom     text NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now()
);

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['label_suggestions', 'label_decisions', 'test_questions', 'catalog_fixes']
  LOOP
    EXECUTE format('CREATE TRIGGER %I_append_only BEFORE UPDATE OR DELETE ON %I
                    FOR EACH ROW EXECUTE FUNCTION forbid_change()', t, t);
    EXECUTE format('CREATE TRIGGER %I_no_truncate BEFORE TRUNCATE ON %I
                    FOR EACH STATEMENT EXECUTE FUNCTION forbid_change()', t, t);
    EXECUTE format('GRANT SELECT, INSERT ON %I TO sq_app', t);
  END LOOP;
END $$;
