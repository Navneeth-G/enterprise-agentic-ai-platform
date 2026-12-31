"""Tasks 11 to 13: other teams' agents, a company address and company sign-in."""
import datetime as dt
from pathlib import Path

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from conftest import token
from safe_query import access, api, contract, signin
from safe_query.reasons import Refused
from test_m5_front_door import WHY
from test_m10_dashboard import DASH, manager  # noqa: F401  (manager: a fixture)
from test_m15_agents_page import MIA

PUBLIC = "http://safequery.example.test:8000"     # the made-up company address
KB = "knowledge-base-agent"
AGENT_ID = "3f2a9c10-1111-4222-8333-944455556666"   # made up: company sign-in names agents by ID number


# --- task 11: the company address ----------------------------------------------------------------
def mcp_post(url, host=None):
    headers = {"Authorization": f"Bearer {token(KB)}", "Accept": "application/json, text/event-stream"}
    if host:
        headers["Host"] = host
    return httpx.post(f"{url}/mcp/", headers=headers, timeout=60,
                      json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})


def test_the_company_address_is_accepted_over_mcp():
    r = mcp_post(PUBLIC)
    assert r.status_code == 200, r.text
    assert "ask" in [t["name"] for t in r.json()["result"]["tools"]]


def test_an_unlisted_address_is_still_refused():
    assert mcp_post(PUBLIC, host="elsewhere.example").status_code == 421


def test_public_names_are_added_bare_and_with_a_port(monkeypatch):
    monkeypatch.setenv("SAFE_QUERY_PUBLIC_HOSTS", "safequery.example.test, sq.example.test")
    assert {"safequery.example.test", "safequery.example.test:*", "sq.example.test", "sq.example.test:*",
            "localhost", "safe-query:*"} <= set(api.allowed_hosts())


# --- task 12: ready for company sign-in ----------------------------------------------------------
@pytest.fixture
def company_token(monkeypatch):
    """Tokens as a company sign-in would make them, signed with a key made for this test."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    class Keys:
        def get_signing_key_from_jwt(self, _):
            return type("K", (), {"key": key.public_key()})

    monkeypatch.setattr(signin, "_jwks", Keys())

    def make(**claims):
        issuer, _, audience = signin._settings()
        base = {"iss": issuer, "aud": audience, "exp": dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5)}
        return jwt.encode({**base, **claims}, key, algorithm="RS256")

    return make


def test_a_company_agent_token_is_that_agent(company_token):
    assert signin.verify(company_token(azp=AGENT_ID)) == signin.Identity("agent", AGENT_ID)


def test_the_older_token_shape_works_too(company_token):
    assert signin.verify(company_token(appid=AGENT_ID)).name == AGENT_ID


def test_company_app_roles_count_as_groups(company_token):
    who = signin.verify(company_token(preferred_username="someone@example.com", roles=["managers"],
                                      groups=["0f3a-made-up"]))
    assert who.kind == "person" and who.in_group("managers")


def test_the_dashboard_shows_the_name(manager):
    before = next(a for a in access.listing() if a["agent"] == KB)
    try:
        access.save_agent(MIA, KB, before["team"], before["responsible"], "test", name="Knowledge base team")
        assert access.display_name(KB) == "Knowledge base team"
        httpx.post(f"{PUBLIC}/v1/ask", headers={"Authorization": f"Bearer {token(KB)}"}, timeout=120,
                   json={"template": "list_objects", "why": WHY, "source": "sqlserver_trades"})
        assert "Knowledge base team" in manager.get(f"{DASH}/").text
    finally:
        access.save_agent(MIA, KB, before["team"], before["responsible"], "test: put back", name="")
    assert access.display_name(KB) == KB


def test_two_agents_cannot_share_a_name():
    agents_ = {a["agent"]: a for a in access.listing()}
    one, two = agents_["test-agent"], agents_["desks-only-agent"]
    try:
        access.save_agent(MIA, "test-agent", one["team"], one["responsible"], "test", name="Twin")
        with pytest.raises(Refused) as refused:
            access.save_agent(MIA, "desks-only-agent", two["team"], two["responsible"], "test", name="twin")
        assert refused.value.code == "CHECK_FAILED"
    finally:
        access.save_agent(MIA, "test-agent", one["team"], one["responsible"], "test: put back", name="")


# --- task 13: a sample agent and a guide ---------------------------------------------------------
GUIDE = Path(__file__).resolve().parent.parent / "examples" / "CONNECT_YOUR_AGENT.md"


@pytest.mark.parametrize("way", ["mcp", "api"])
def test_another_teams_agent_asks_from_outside(way, monkeypatch):
    import os

    from examples import team_agent

    monkeypatch.setenv("SAFE_QUERY_URL", PUBLIC)
    monkeypatch.setenv("TOKEN_URL", "http://sign-in:8080/realms/safe-query/protocol/openid-connect/token")
    monkeypatch.setenv("CLIENT_ID", KB)
    monkeypatch.setenv("CLIENT_SECRET", os.environ["AGENT_SECRET_KNOWLEDGE_BASE"])
    monkeypatch.setenv("SAFE_QUERY_SOURCE", "sqlserver_trades")     # this agent may use two
    out = team_agent.run(way, "How many desks are there?", "Trying the connection")
    assert out["status"] == "answered", out


def test_the_guide_explains_every_status():
    text = GUIDE.read_text(encoding="utf-8")
    assert all(s in text for s in contract.STATUSES)
