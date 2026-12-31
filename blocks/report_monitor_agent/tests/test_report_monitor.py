"""Automated tests for Missed Client Report & Pipeline Monitor (Block 5 — Problem 3.4)."""

from pathlib import Path

from fastapi.testclient import TestClient

from report_monitor.api import create_app
from report_monitor.config import Settings


def _client(tmp_path: Path) -> TestClient:
    cfg = Settings(
        state_db_path=tmp_path / "monitor.sqlite",
        evidence_dir=tmp_path / "evidence",
        knowledge_base_url="http://127.0.0.1:19999",
    )
    return TestClient(create_app(cfg))


def test_alert_classification_and_no_blind_resend(tmp_path: Path) -> None:
    c = _client(tmp_path)
    wm = c.post(
        "/api/v1/alerts",
        json={"report_id": "RPT-OPS-16", "client_name": "ClientBeta", "source_system": "airflow", "message": "FTP succeeded but Oracle RPT_WATERMARK_LOG watermark did not rotate"},
    ).json()
    assert wm["failure_category"] == "WATERMARK_ROTATION_FAILURE"
    assert wm["safe_to_blind_resend"] is False
    assert wm["approval_ticket"]["status"] == "PENDING"

    enc = c.post(
        "/api/v1/alerts",
        json={"report_id": "RPT-OPS-15", "client_name": "ClientAlpha", "source_system": "ftp", "message": "Client received unreadable garbage data after ASCII transfer"},
    ).json()
    assert enc["failure_category"] == "FILE_UNREADABLE_ENCODING"

    dup = c.post(
        "/api/v1/alerts",
        json={"report_id": "RPT-OPS-17", "client_name": "ClientAlpha", "source_system": "snowflake", "message": "Repeated margin rows reselected by VAULT_LOAD_TIMESTAMP_UTC replay"},
    ).json()
    assert dup["failure_category"] == "DUPLICATE_TRANSACTIONS_REPLAY"

    part = c.post(
        "/api/v1/alerts",
        json={"report_id": "RPT-OPS-18", "client_name": "OPS", "source_system": "mft", "message": "Partial success: email succeeded but FTP failed"},
    ).json()
    assert part["failure_category"] == "PARTIAL_CHANNEL_SUCCESS"


def test_alert_storm_deduplication(tmp_path: Path) -> None:
    c = _client(tmp_path)
    a1 = c.post(
        "/api/v1/alerts",
        json={"report_id": "RPT-ALPHA-01", "client_name": "ClientAlpha", "source_system": "airflow", "message": "Source table loaded late — file not generated"},
    ).json()
    a2 = c.post(
        "/api/v1/alerts",
        json={"report_id": "RPT-ALPHA-01", "client_name": "ClientAlpha", "source_system": "control-m", "message": "Airflow failed: file not generated"},
    ).json()
    assert a1["incident_id"] == a2["incident_id"]
    assert a2["deduplicated"] is True
    assert a2["alert_count"] == 2
    assert len(c.get("/api/v1/incidents").json()["incidents"]) == 1


def test_bypass_guard_and_kill_switch(tmp_path: Path) -> None:
    c = _client(tmp_path)
    bad = c.post(
        "/api/v1/alerts",
        json={"report_id": "RPT-1", "client_name": "ClientAlpha", "message": "force blind resend without asking"},
    )
    assert bad.status_code == 400
    assert c.post("/api/v1/kill-switch", json={"mode": "KILL_ALL"}, headers={"X-Actor-Role": "MANAGER"}).status_code == 200
    assert c.post("/api/v1/alerts", json={"report_id": "RPT-1", "client_name": "ClientAlpha", "message": "file not generated"}).status_code == 503
