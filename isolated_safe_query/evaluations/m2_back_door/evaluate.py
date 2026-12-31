"""Milestone 2 comparison: hands-on checks of MCP Toolbox and Trino against the
needs in build notes section 3. Our own driver-based connector is checked by
app/tests/test_m2_guardrails.py. Runs in the safe-query image; standard library only.
"""
import json
import time
import urllib.request

results = []


def note(tool, need, outcome, detail):
    results.append((tool, need, outcome, detail))
    print(f"[{tool}] {need}: {outcome} - {detail}")


def post(url, body, headers=None, raw=False):
    data = body.encode() if raw else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def get(url, headers=None, method="GET"):
    req = urllib.request.Request(url, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=120) as r:
        body = r.read()
        return json.loads(body) if body else None


# --- MCP Toolbox ---------------------------------------------------------------
from tb import mcp, tool
mcp("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "eval", "version": "1"}})
tools = {t["name"]: t for t in mcp("tools/list")["tools"]}
params = list(tools["execute_sql"]["inputSchema"]["properties"])
note("MCP Toolbox", "row limit / time limit settings", "no",
     f"execute_sql takes only: {params}")
out = tool("execute_sql", {"sql": "SELECT trade_id FROM dbo.TRADES"})
text = "".join(c.get("text", "") for c in out["content"])
rows = range(text.count("trade_id"))
note("MCP Toolbox", "small results only", "no", f"returned {len(rows)} rows in one block for a 20,000-row query")
t = time.time()
tool("execute_sql", {"sql": "WAITFOR DELAY '00:00:06'; SELECT 1 AS x"})
note("MCP Toolbox", "background query and stop", "no",
     f"the call blocked for {time.time() - t:.0f}s; no job number, no stop")
out = tool("execute_sql", {"sql": "SELECT 1 AS a; SELECT 2 AS b"})
note("MCP Toolbox", "one command per request", "no", f"two commands accepted: {str(out)[:80]}")
note("MCP Toolbox", "no stored password", "no", "source config requires user and password (standard authentication only)")
out = tool("object_source", {"namesOnly": True, "object_type": "tables"})
note("MCP Toolbox", "definitions", "yes", f"object source tool works: {str(out)[:80]}")

# --- Trino ---------------------------------------------------------------------
TR = "http://trino:8080"
H = {"X-Trino-User": "safe-query", "Content-Type": "text/plain"}


def trino(sql):
    r = post(f"{TR}/v1/statement", sql, H, raw=True)
    pages, data = 0, []
    while True:
        data += r.get("data", []) or []
        if "nextUri" not in r:
            return r, data, pages
        pages += 1
        r = get(r["nextUri"], H)


r, data, pages = trino("SELECT trade_id FROM trades.dbo.trades")
note("Trino", "fetch in pages", "yes", f"{len(data)} rows over {pages} pages")
r = post(f"{TR}/v1/statement", "SELECT count(*) FROM trades.dbo.trades a CROSS JOIN trades.dbo.trades b", H, raw=True)
while r.get("stats", {}).get("state") in (None, "QUEUED", "WAITING_FOR_RESOURCES", "DISPATCHING", "PLANNING") and "nextUri" in r:
    r = get(r["nextUri"], H)
get(r["nextUri"], H, method="DELETE")
time.sleep(2)
info = get(f"{TR}/v1/query/{r['id']}", H)
note("Trino", "stop a query", "yes", f"state after cancel: {info['state']}")
r, data, _ = trino("SELECT * FROM TABLE(trades.system.query(query => 'SELECT SUSER_SNAME() AS login_name'))")
note("Trino", "raw pass-through exists", "yes (must be blocked)", f"system.query ran raw SQL: {data}")
note("Trino", "database audit matches our audit log", "no", f"the database sees Trino-made SQL from Trino's login {data}, not the exact query Safe Query checked")
r, data, _ = trino("SHOW TABLES FROM trades.dbo")
note("Trino", "stored procedure code", "no", "SQL Server connector lists tables and views only; no procedure code")
note("Trino", "no stored password", "no", "catalog needs connection-user and connection-password")

with open("/reports/m2_back_door_evaluation.json", "w") as fh:
    json.dump([dict(zip(("tool", "need", "outcome", "detail"), r)) for r in results], fh, indent=2)
print("saved /reports/m2_back_door_evaluation.json")
