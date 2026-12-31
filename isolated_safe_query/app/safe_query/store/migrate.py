"""One-time setup of Safe Query's own database. Runs in its own short-lived container.

Uses the database admin login only here. Creates the owner role and Safe Query's
own login, applies new schema files in order, and seeds empty tables from the
reviewed seed files. Never run by Safe Query while it serves requests.
"""
from __future__ import annotations

import os
from pathlib import Path

import psycopg
from psycopg import sql

from .. import config, secret_store

SCHEMA_DIR = Path(__file__).parent / "schema"


def admin_connect(dbname: str):
    return psycopg.connect(
        host=os.environ.get("SAFE_QUERY_DB_HOST", "safe-query-db"), dbname=dbname, user="postgres",
        password=secret_store.fetch("POSTGRES_PASSWORD"), autocommit=True)


def ensure_roles_and_database() -> None:
    with admin_connect("postgres") as conn:
        if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'sq_owner'").fetchone():
            conn.execute("CREATE ROLE sq_owner NOLOGIN")
        app_password = secret_store.fetch("SQ_APP_DB_PASSWORD")
        if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'sq_app'").fetchone():
            conn.execute(sql.SQL("CREATE ROLE sq_app LOGIN PASSWORD {}").format(sql.Literal(app_password)))
        else:
            conn.execute(sql.SQL("ALTER ROLE sq_app LOGIN PASSWORD {}").format(sql.Literal(app_password)))
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = 'safe_query'").fetchone():
            conn.execute("CREATE DATABASE safe_query OWNER sq_owner")


def apply_schema() -> list[str]:
    applied = []
    with admin_connect("safe_query") as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS public.schema_migrations "
                     "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")
        done = {r[0] for r in conn.execute("SELECT name FROM public.schema_migrations")}
        conn.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
        for path in sorted(SCHEMA_DIR.glob("*.sql")):
            if path.name in done:
                continue
            with conn.transaction():
                conn.execute("SET ROLE sq_owner")
                conn.execute(path.read_text(encoding="utf-8"))
                conn.execute("RESET ROLE")
                conn.execute("INSERT INTO public.schema_migrations (name) VALUES (%s)", (path.name,))
            applied.append(path.name)
    return applied


def seed() -> None:
    access = config.load("access_seed")["agents"]
    labels = config.load("labels_seed")
    with admin_connect("safe_query") as conn:
        conn.execute("SET search_path = safe_query")
        # Seeds only add what is missing: a new agent, or a new source for a seeded agent.
        # Nothing is ever removed or overwritten, so the manager's later changes are kept.
        # What a manager changed or removed on the Agents page is theirs: it is never seeded again.
        history = conn.execute("SELECT agent, source, value FROM settings WHERE switch = 'access'").fetchall()
        removed = {a for a, source, value in history if source == "*" and value == "removed"}
        owned = {(a, source) for a, source, _ in history}
        for agent, info in access.items():
            if agent in removed:
                continue
            new_agent = not conn.execute("SELECT 1 FROM access_rights WHERE agent = %s", (agent,)).fetchone()
            if new_agent:
                conn.execute("INSERT INTO access_rights (agent, team, responsible) VALUES (%s, %s, %s)",
                             (agent, info["team"], info["responsible"]))
            for name, value in info.get("limits", {}).items():  # seeded once; the manager owns it after that
                if not conn.execute("SELECT 1 FROM settings WHERE agent = %s AND switch = %s", (agent, name)).fetchone():
                    conn.execute("INSERT INTO settings (agent, source, switch, value, changed_by, why) "
                                 "VALUES (%s, '*', %s, %s, 'seed file', 'first setup')", (agent, name, str(float(value))))
            for source, rules in info.get("sources", {}).items():
                if (agent, source) in owned:
                    continue
                if not new_agent and conn.execute("SELECT 1 FROM access_tables WHERE agent = %s AND source = %s",
                                                  (agent, source)).fetchone():
                    continue  # this source was seeded before: the manager owns it now
                for table in rules.get("tables", []):
                    conn.execute("INSERT INTO access_tables (agent, source, table_name) VALUES (%s, %s, %s) "
                                 "ON CONFLICT DO NOTHING", (agent, source, table.upper()))
        seeded = {tuple(r) for r in conn.execute("SELECT source, schema_name, table_name, column_name FROM column_labels")}
        if labels.get("sources"):
            who = labels.get("confirmed_by", "seed file")
            for source, tables in labels.get("sources", {}).items():
                for table, columns in tables.items():
                    sch, _, tab = table.partition(".")
                    for column, label in columns.items():
                        row = (source, sch.upper(), tab.upper(), column.upper(), label, "person", None, who)
                        if row[:4] in seeded:
                            continue  # a label is seeded once; people own it after that
                        conn.execute("INSERT INTO column_labels (source, schema_name, table_name, column_name, label, "
                                     "how_known, suggested_by, confirmed_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", row)
                        conn.execute("INSERT INTO column_label_history (source, schema_name, table_name, column_name, "
                                     "label, how_known, suggested_by, confirmed_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", row)


def setup_langgraph() -> None:
    """LangGraph's saved state of each request: its own schema, owned by sq_owner.
    Safe Query may read and write this working state (it is not a record)."""
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg.rows import dict_row

    with admin_connect("safe_query") as conn:
        conn.execute("CREATE SCHEMA IF NOT EXISTS langgraph AUTHORIZATION sq_owner")
    with psycopg.connect(
            host=os.environ.get("SAFE_QUERY_DB_HOST", "safe-query-db"), dbname="safe_query", user="postgres",
            password=secret_store.fetch("POSTGRES_PASSWORD"), autocommit=True, row_factory=dict_row,
            options="-c search_path=langgraph -c role=sq_owner") as conn:
        PostgresSaver(conn).setup()
        conn.execute("GRANT USAGE ON SCHEMA langgraph TO sq_app")
        conn.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA langgraph TO sq_app")


def main() -> None:
    ensure_roles_and_database()
    applied = apply_schema()
    setup_langgraph()
    seed()
    print("schema files applied:", applied or "none new")
    print("safe-query database ready")


if __name__ == "__main__":
    main()
