"""Optional Read-Only Safe Query Structural Discovery Connector.

Allows the Knowledge Base Agent (`knowledge-base-agent`) to ask ANY Safe Query gateway
for structural metadata (`list_objects`, `describe_table`, `get_definition`, `relationships`,
`column_profile`) over HTTP without ever holding direct database credentials.
"""

from __future__ import annotations

from typing import Any

import httpx


class SafeQueryDiscoveryClient:
    """Loosely coupled HTTP client calling Safe Query's read-only structural templates."""

    SUPPORTED_TEMPLATES = (
        "list_objects",
        "describe_table",
        "get_definition",
        "relationships",
        "column_profile",
    )

    def __init__(self, base_url: str, bearer_token: str = ""):
        self.base_url = base_url.rstrip("/")
        self.bearer_token = bearer_token

    def run_template(
        self, source: str, template: str, values: dict[str, Any] | None = None, why: str = "KB metadata discovery"
    ) -> dict[str, Any]:
        if template not in self.SUPPORTED_TEMPLATES:
            raise ValueError(f"Unsupported Safe Query template '{template}'.")
        if not self.base_url:
            return {"status": "skipped", "reason": "SAFE_QUERY_URL not configured"}

        headers = {"Content-Type": "application/json"}
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"

        payload = {
            "source": source,
            "template": template,
            "values": values or {},
            "why": why,
        }
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(f"{self.base_url}/v1/ask", headers=headers, json=payload)
            resp.raise_for_status()
            return resp.json()
