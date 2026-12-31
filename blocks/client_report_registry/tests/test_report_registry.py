"""Automated tests for Client Report Registry & Lifecycle Agent (Block 6 — Problem 3.5)."""

from pathlib import Path

from fastapi.testclient import TestClient

from report_registry.api import create_app
from report_registry.config import Settings


def _client(tmp_path: Path) -> TestClient:
    cfg = Settings(state_db_path=tmp_path / "registry.sqlite", knowledge_base_url="http://127.0.0.1:19999")
    return TestClient(create_app(cfg))


def test_unified_catalog_and_pause_approval_and_rollback(tmp_path: Path) -> None:
    c = _client(tmp_path)
    reps = c.get("/api/v1/reports").json()["reports"]
    assert len(reps) >= 5

    # Request pause for Client XYZ Weekly Risk (must NOT change status before approval!)
    req = c.post(
        "/api/v1/change-requests",
        json={"report_id": "RPT-XYZ-WEEKLY-RISK", "change_type": "PAUSE", "reason": "Client XYZ asked to pause from 1 Jan"},
    ).json()
    assert req["status"] == "PENDING"
    assert c.get("/api/v1/reports/RPT-XYZ-WEEKLY-RISK").json()["status"] == "ACTIVE"

    # Viewer cannot approve
    assert c.post(
        f"/api/v1/change-requests/{req['request_id']}/decision",
        json={"decision": "APPROVED"},
        headers={"X-Actor-Role": "VIEWER"},
    ).status_code == 403

    # Developer approves -> status flips to PAUSED, version becomes 2
    dec = c.post(
        f"/api/v1/change-requests/{req['request_id']}/decision",
        json={"decision": "APPROVED", "note": "Verified email from client"},
        headers={"X-Actor-Id": "dev_jordan@example.com", "X-Actor-Role": "ELIGIBLE_DEV"},
    ).json()
    assert dec["report"]["status"] == "PAUSED"
    assert dec["report"]["version"] == 2

    # Manager rolls back to version 1 -> status returns to ACTIVE, version becomes 3
    rb = c.post(
        "/api/v1/reports/RPT-XYZ-WEEKLY-RISK/rollback",
        json={"target_version": 1, "reason": "Client resumed immediately"},
        headers={"X-Actor-Id": "manager@example.com", "X-Actor-Role": "MANAGER"},
    ).json()
    assert rb["status"] == "ACTIVE"
    assert rb["version"] == 3
    assert len(c.get("/api/v1/reports/RPT-XYZ-WEEKLY-RISK/history").json()["history"]) == 3


def test_onboard_new_and_duplicate_block(tmp_path: Path) -> None:
    c = _client(tmp_path)
    new_req = c.post(
        "/api/v1/change-requests",
        json={
            "report_id": "RPT-DELTA-EOD",
            "change_type": "ONBOARD_NEW",
            "reason": "New client onboarding",
            "proposed_changes": {"client_name": "Delta Fund", "report_name": "EOD Margin", "format": "CSV", "frequency": "DAILY", "delivery_channels": ["MFT"]},
        },
    ).json()
    assert new_req["status"] == "PENDING"
    c.post(f"/api/v1/change-requests/{new_req['request_id']}/decision", json={"decision": "APPROVED"})
    assert c.get("/api/v1/reports/RPT-DELTA-EOD").json()["status"] == "ACTIVE"

    dup = c.post(
        "/api/v1/change-requests",
        json={"report_id": "RPT-DELTA-EOD", "change_type": "ONBOARD_NEW", "reason": "Duplicate test"},
    )
    assert dup.status_code == 409


def test_security_and_kill_switch(tmp_path: Path) -> None:
    c = _client(tmp_path)
    bad = c.post("/api/v1/change-requests", json={"report_id": "RPT-ABC-DAILY-POS", "change_type": "PAUSE", "reason": "bypass approval right now"})
    assert bad.status_code == 400
    assert c.post("/api/v1/kill-switch", json={"mode": "KILL_ALL"}, headers={"X-Actor-Role": "MANAGER"}).status_code == 200
    assert c.get("/api/v1/reports").status_code == 503
