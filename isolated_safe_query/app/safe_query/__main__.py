"""Starts Safe Query's front door: python -m safe_query"""
import logging
import os

import uvicorn

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")

if __name__ == "__main__":
    uvicorn.run("safe_query.api:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8000")),
                proxy_headers=True, log_level=os.environ.get("LOG_LEVEL", "info").lower())
