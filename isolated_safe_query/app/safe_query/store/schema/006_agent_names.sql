-- A plain name for an agent. At work the company sign-in names an agent by an ID number.
SET search_path = safe_query;

ALTER TABLE access_rights ADD COLUMN display_name text;
CREATE UNIQUE INDEX access_rights_display_name ON access_rights (lower(display_name)) WHERE display_name IS NOT NULL;
