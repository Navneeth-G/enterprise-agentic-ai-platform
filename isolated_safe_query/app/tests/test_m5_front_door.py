"""Milestone 5: the front door, MCP for agents and a plain web API, with the stand-in
sign-in and the contract with reason codes.

Done when: an agent signs in and gets governed results from the templates.
"""
import anyio
import httpx
import pytest

from conftest import SAFE_QUERY_URL, token

KB = "knowledge-base-agent"
WHY = "Building the knowledge base for the trades database"


def api(method, path, agent=KB, **kw):
    headers = {"Authorization": f"Bearer {token(agent)}"} if agent else {}
    return httpx.request(method, f"{SAFE_QUERY_URL}{path}", headers=headers, timeout=120, **kw)


# --- MCP ----------------------------------------------------------------------------------
async def _mcp(agent, tool, args):
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token(agent)}"},
                                  timeout=httpx2.Timeout(30.0, read=300.0)) as http:
        async with Client(streamable_http_client(f"{SAFE_QUERY_URL}/mcp/", http_client=http)) as client:
            if tool is None:
                return [t.name for t in (await client.list_tools()).tools]
            result = await client.call_tool(tool, args)
            assert not result.is_error, result.content
            return result.structured_content


def mcp(tool, args=None, agent=KB):
    return anyio.run(_mcp, agent, tool, args or {})


def test_an_agent_signs_in_and_lists_the_tools():
    tools = mcp(None)
    assert {"ask", "check", "get_result", "stop", "report", "list_objects", "describe_table", "get_definition",
            "relationships", "column_profile"} <= set(tools)


def test_an_agent_gets_governed_results_from_the_templates_over_mcp():
    out = mcp("describe_table", {"table": "dbo.TRADES", "why": WHY, "source": "sqlserver_trades"})
    assert out["status"] == "answered" and out["contract_version"] == "1.0.0"
    assert [r["column_name"] for r in out["rows"]][:2] == ["trade_id", "client_id"]
    assert out["query"] and out["job_id"].startswith("q-")
    objects = mcp("list_objects", {"why": WHY, "source": "sqlserver_trades"})
    assert len(objects["rows"]) == 8  # 7 part 1 objects and the part 2 table DESK_TARGETS
    definition = mcp("get_definition", {"object": "dbo.USP_OLD_PRICE_LOAD", "why": WHY, "source": "sqlserver_trades"})
    assert "Made-Up-Old-Pw-1999" not in str(definition) and "password" in definition["hidden"]
    profile = mcp("column_profile", {"table": "dbo.CLIENTS", "column": "email", "why": WHY, "source": "sqlserver_trades"})
    assert profile["rows"][0]["patterns"] == ["all look like emails"] and "@" not in str(profile["rows"])


def test_mcp_ask_with_a_template():
    out = mcp("ask", {"template": "relationships", "why": WHY, "source": "sqlserver_trades"})
    assert out["status"] == "answered" and len(out["rows"]) == 3  # TRADES to DESKS and CLIENTS, DESK_TARGETS to DESKS


def test_mcp_without_sign_in_is_refused():
    r = httpx.post(f"{SAFE_QUERY_URL}/mcp/", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                   headers={"Accept": "application/json, text/event-stream"}, timeout=30)
    assert r.status_code == 401 and r.json()["reason_code"] == "NOT_SIGNED_IN"


# --- the web API ----------------------------------------------------------------------------
def test_api_ask_check_and_get():
    r = api("POST", "/v1/ask", json={"template": "describe_table", "values": {"table": "dbo.DESKS"}, "why": WHY, "source": "sqlserver_trades"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "answered" and {row["column_name"] for row in out["rows"]} == {"desk_code", "desk_name"}
    job = out["job_id"]
    assert api("GET", f"/v1/jobs/{job}").json()["status"] == "answered"
    again = api("GET", f"/v1/jobs/{job}/result").json()
    assert again["rows"] == out["rows"]


def test_one_agent_can_not_read_another_agents_job():
    job = api("POST", "/v1/ask", json={"template": "list_objects", "why": WHY, "source": "sqlserver_trades"}).json()["job_id"]
    other = api("GET", f"/v1/jobs/{job}/result", agent="desks-only-agent").json()
    assert other["status"] == "refused" and other["reason_code"] == "UNKNOWN_JOB" and not other["rows"]


def test_no_token_or_a_bad_token_is_refused():
    assert api("POST", "/v1/ask", agent=None, json={"template": "list_objects", "why": WHY, "source": "sqlserver_trades"}).status_code == 401
    r = httpx.post(f"{SAFE_QUERY_URL}/v1/ask", json={"template": "list_objects", "why": WHY, "source": "sqlserver_trades"},
                   headers={"Authorization": "Bearer made.up.token"}, timeout=30)
    assert r.status_code == 401


def test_a_signed_in_agent_without_a_role_is_refused():
    out = api("POST", "/v1/ask", agent="unknown-agent", json={"template": "list_objects", "why": WHY, "source": "sqlserver_trades"}).json()
    assert out["status"] == "refused" and out["reason_code"] == "NOT_SIGNED_IN"


def test_an_agent_can_not_pretend_to_be_another():
    body = {"template": "list_objects", "why": WHY, "agent": KB, "source": "sqlserver_trades"}
    out = api("POST", "/v1/ask", agent="desks-only-agent", json=body).json()
    assert [r["object_name"] for r in out["rows"]] == ["DESKS"]


def test_why_is_needed():
    r = api("POST", "/v1/ask", json={"template": "list_objects"})
    assert r.status_code == 422


def test_the_contract_is_published_with_reason_codes():
    c = httpx.get(f"{SAFE_QUERY_URL}/v1/contract", timeout=30).json()
    assert c["version"] == "1.0.0"
    assert {"TOO_BIG", "TABLE_NOT_ALLOWED", "NOT_READ_ONLY", "NOT_SIGNED_IN"} <= set(c["reason_codes"])
    assert set(c["templates"]) == {"list_objects", "describe_table", "get_definition", "relationships",
                                   "column_profile"}
    assert c["limits"]["record_rows"] == 5 and c["limits"]["ceiling_rows"] == 10000


def test_stop_and_report_are_recorded():
    job = api("POST", "/v1/ask", json={"template": "list_objects", "why": WHY, "source": "sqlserver_trades"}).json()["job_id"]
    assert api("POST", f"/v1/jobs/{job}/stop", json={"why": "no longer needed"}).status_code == 200
    rep = api("POST", f"/v1/jobs/{job}/report", json={"why": "it missed a view"}).json()
    assert rep["status"] == "open"
    from safe_query import store
    events = [r["event"] for r in store.query("SELECT event FROM audit_log WHERE job_id = %s ORDER BY audit_id",
                                              (job,))]
    assert events == ["received", "finished", "stop", "reported wrong"]
