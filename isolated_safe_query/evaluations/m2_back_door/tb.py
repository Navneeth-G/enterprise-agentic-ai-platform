import json, urllib.request
_id = [0]
def mcp(method, params=None):
    _id[0] += 1
    body = {"jsonrpc": "2.0", "id": _id[0], "method": method, "params": params or {}}
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    r = urllib.request.urlopen(urllib.request.Request("http://mcp-toolbox:5000/mcp", json.dumps(body).encode(), h), timeout=120)
    return json.loads(r.read())["result"]
def tool(name, args):
    res = mcp("tools/call", {"name": name, "arguments": args})
    return res
