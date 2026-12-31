-- Whether each part Safe Query needs is up, and every time that changed.
SET search_path = safe_query;

CREATE TABLE part_state (
  part        text PRIMARY KEY,
  up          boolean NOT NULL,
  detail      text NOT NULL DEFAULT '',   -- the error when down, with secrets hidden
  checked_at  timestamptz NOT NULL,
  since       timestamptz NOT NULL        -- when it last changed
);
CREATE TABLE part_changes (
  change_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  part       text NOT NULL,
  up         boolean NOT NULL,
  detail     text NOT NULL DEFAULT '',
  at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX part_changes_part ON part_changes (part, change_id);
GRANT SELECT, INSERT, UPDATE ON part_state TO sq_app;
GRANT SELECT, INSERT ON part_changes TO sq_app;
