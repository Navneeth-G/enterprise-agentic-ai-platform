"""Task 5: a manager adds, changes and removes an agent on the dashboard (design section 29)."""
from conftest import SOURCE
from safe_query import access
from safe_query.signin import Identity
from safe_query.store import migrate
from test_m5_front_door import WHY, api
from test_m10_dashboard import DASH, csrf, manager, sign_in, viewer  # noqa: F401  (manager, viewer: fixtures)

MIA = Identity("person", "mia.manager", ("managers",), "mia.manager@example.com")
NEW = "unknown-agent"       # it can sign in, and has no role


def post(c, path, **form):
    return c.post(f"{DASH}{path}", data={**form, "csrf": csrf(c, "/agents")})


def ask_as(agent):
    return api("POST", "/v1/ask", agent=agent,
               json={"template": "list_objects", "why": WHY, "source": SOURCE}).json()


def names():
    return {a["agent"]: a for a in access.listing()}


def test_the_manager_adds_an_agent_and_it_can_ask(manager):
    try:
        r = post(manager, "/agents", agent=NEW, team="trial-team", responsible="dana.devlin@example.com",
                 why="trying it")
        assert r.status_code == 303, r.text
        r = post(manager, "/agents/tables", agent=NEW, source=SOURCE, tables=["DBO.DESKS"], why="trying it")
        assert r.status_code == 303, r.text
        assert [row["object_name"] for row in ask_as(NEW)["rows"]] == ["DESKS"]
        page = manager.get(f"{DASH}/agents").text
        assert NEW in page and "trial-team" in page and "DevOps" in page
    finally:
        post(manager, "/agents/remove", agent=NEW, why="trial over", sure="yes")
    assert ask_as(NEW)["reason_code"] == "NOT_SIGNED_IN"
    assert NEW not in names()


def test_removing_needs_i_am_sure(manager):
    r = post(manager, "/agents/remove", agent="desks-only-agent", why="by mistake")
    assert r.status_code == 403 and "desks-only-agent" in names()


def test_only_a_manager_can_change_agents(viewer):
    r = post(viewer, "/agents", agent=NEW, team="trial-team", responsible="dana.devlin@example.com", why="viewer")
    assert r.status_code == 403 and NEW not in names()
    assert viewer.get(f"{DASH}/agents").status_code == 200


def test_bad_names_and_unknown_tables_are_refused(manager):
    who = {"team": "trial-team", "responsible": "dana.devlin@example.com", "why": "a test"}
    assert post(manager, "/agents", agent="Bad Name!", **who).status_code == 403
    assert post(manager, "/agents", agent="label-helper", **who).status_code == 403
    r = post(manager, "/agents/tables", agent="desks-only-agent", source=SOURCE, tables=["DBO.NOT_THERE"],
             why="a test")
    assert r.status_code == 403 and names()["desks-only-agent"]["sources"][SOURCE] == ["DBO.DESKS"]


def test_what_a_manager_removed_stays_removed_after_setup_runs_again():
    before = names()["desks-only-agent"]
    try:
        access.set_tables(MIA, "desks-only-agent", "oracle_trades", [], "test")
        migrate.seed()
        assert "oracle_trades" not in names()["desks-only-agent"]["sources"]
        access.remove_agent(MIA, "desks-only-agent", "test")
        migrate.seed()
        assert "desks-only-agent" not in names()
    finally:
        access.save_agent(MIA, "desks-only-agent", before["team"], before["responsible"], "test: put back")
        for source, tables in before["sources"].items():
            access.set_tables(MIA, "desks-only-agent", source, tables, "test: put back")
    assert names()["desks-only-agent"] == before
