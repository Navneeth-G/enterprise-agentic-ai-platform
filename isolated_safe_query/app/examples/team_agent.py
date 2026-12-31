"""A sample of another team's agent asking Safe Query. See CONNECT_YOUR_AGENT.md.

Settings, from the environment:
  SAFE_QUERY_URL      where Safe Query answers, e.g. http://localhost:8000
  TOKEN_URL           where the company sign-in hands out tokens
  CLIENT_ID           this agent's sign-in name or ID
  CLIENT_SECRET       this agent's sign-in password
  SAFE_QUERY_SOURCE   which database, needed when the agent may use more than one
  TOKEN_SCOPE         only if the sign-in asks for one

Try it:  python -m examples.team_agent mcp "How many desks are there?" "Trying the connection"
"""
from __future__ import annotations

import json
import os
import sys
import time

import anyio
import httpx

WAIT_S = 5      # how often to ask whether a long question is finished
GIVE_UP_S = 900


def sign_in() -> str:
    """An agent signs in with its own name and password (client credentials), never a person's."""
    data = {"grant_type": "client_credentials", "client_id": os.environ["CLIENT_ID"],
            "client_secret": os.environ["CLIENT_SECRET"]}
    if os.environ.get("TOKEN_SCOPE"):
        data["scope"] = os.environ["TOKEN_SCOPE"]
    reply = httpx.post(os.environ["TOKEN_URL"], data=data, timeout=30)
    reply.raise_for_status()
    return reply.json()["access_token"]


def _request(question: str, why: str) -> dict:
    request = {"question": question, "why": why}
    if os.environ.get("SAFE_QUERY_SOURCE"):
        request["source"] = os.environ["SAFE_QUERY_SOURCE"]
    return request


def ask_api(question: str, why: str) -> dict:
    """The plain web way."""
    base = os.environ["SAFE_QUERY_URL"].rstrip("/")
    with httpx.Client(headers={"Authorization": f"Bearer {sign_in()}"}, timeout=120) as http:
        out = http.post(f"{base}/v1/ask", json=_request(question, why)).raise_for_status().json()
        until = time.time() + GIVE_UP_S
        while out["status"] == "running" and time.time() < until:
            time.sleep(WAIT_S)
            out = http.get(f"{base}/v1/jobs/{out['job_id']}/result").raise_for_status().json()
    return out


async def _ask_mcp(question: str, why: str) -> dict:
    """The MCP way: the same questions and the same checks."""
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    base = os.environ["SAFE_QUERY_URL"].rstrip("/")
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {sign_in()}"},
                                  timeout=httpx2.Timeout(30.0, read=300.0)) as http:
        async with Client(streamable_http_client(f"{base}/mcp/", http_client=http)) as client:
            out = (await client.call_tool("ask", _request(question, why))).structured_content
            until = time.time() + GIVE_UP_S
            while out["status"] == "running" and time.time() < until:
                await anyio.sleep(WAIT_S)
                out = (await client.call_tool("get_result", {"job_id": out["job_id"]})).structured_content
    return out


def run(way: str, question: str, why: str) -> dict:
    """way is "mcp" or "api". Gives back Safe Query's reply."""
    return ask_api(question, why) if way == "api" else anyio.run(_ask_mcp, question, why)


if __name__ == "__main__":
    print(json.dumps(run(*sys.argv[1:4]), indent=1))
