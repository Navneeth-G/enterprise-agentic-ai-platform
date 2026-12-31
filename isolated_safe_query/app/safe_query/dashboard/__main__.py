import uvicorn

uvicorn.run("safe_query.dashboard:app", host="0.0.0.0", port=8090, proxy_headers=False, log_level="info")
