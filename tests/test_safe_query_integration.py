"""Cross-Project Integration Test: Isolated Safe Query <-> Agentic Knowledge Base over HTTP JSON.

Proves:
1. Loose Coupling / Total Isolation: Any team's Safe Query engine connects ONLY via standard HTTP
   `GET /api/v1/catalog/export/{source}` (zero shared database, zero Python code coupling).
2. Privacy & Join Governance: PII labels (`client_name: private`, `email: private`) and verified
   join keys (`dbo.TRADES.client_id = dbo.CLIENTS.client_id`) flow cleanly into Safe Query.
3. Live Manager Truth Propagation: When the Manager locks a column/table meaning at 100% in the
   Knowledge Base and promotes `v002`, Safe Query automatically receives `sureness: "final"` and
   the updated meaning on its next lookup.
4. Resilient Fallback: If the Knowledge Base is unreachable or halted by Kill Switch, Safe Query
   falls back cleanly to its local YAML catalog without crashing.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agentic_kb.config import Settings
from agentic_kb.container import PlatformContainer
from agentic_kb.interfaces.api import create_app


@pytest.fixture()
def kb_client(tmp_path: Path) -> TestClient:
    raw_dir = tmp_path / "raw_files"
    raw_dir.mkdir(parents=True, exist_ok=True)
    repo_root = Path(__file__).resolve().parents[1]
    shutil.copy2(repo_root / "raw_files" / "synthetic_demo_runbook.md", raw_dir / "synthetic_demo_runbook.md")

    settings = Settings(
        raw_files_dir=raw_dir,
        blob_root_dir=tmp_path / "blob_storage",
        state_db_path=tmp_path / "state" / "control_plane.sqlite",
        llm_provider="deterministic_only",
        collibra_mode="mock",
        smtp_mode="inbox_only",
    )
    container = PlatformContainer(settings=settings)
    app = create_app(container=container)
    with TestClient(app) as client:
        yield client


def test_universal_catalog_export_for_any_teams_safe_query(kb_client: TestClient) -> None:
    """Any external SQL gateway calling GET /api/v1/catalog/export/{source} gets verified schema, PII labels & joins."""
    ss = kb_client.get("/api/v1/catalog/export/sqlserver_trades").json()
    assert ss["provider"] == "agentic_knowledge_base"
    assert ss["snapshot_version"] == "v001"
    assert "dbo.TRADES" in ss["tables"]
    assert "dbo.CLIENTS" in ss["tables"]
    assert ss["tables"]["dbo.CLIENTS"]["columns"]["client_name"]["label"] == "private"
    assert "dbo.TRADES.client_id = dbo.CLIENTS.client_id" in ss["joins"]

    ora = kb_client.get("/api/v1/catalog/export/oracle_trades").json()
    assert "TRADES.TRADES" in ora["tables"]
    assert ora["tables"]["TRADES.CLIENTS"]["columns"]["EMAIL"]["label"] == "private"


def test_isolated_safe_query_consumes_live_kb_and_receives_manager_locks(
    kb_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify isolated_safe_query/app/safe_query/catalog.py pulls live from KB and falls back safely."""
    sq_app_dir = Path(__file__).resolve().parents[1] / "isolated_safe_query" / "app"
    if not sq_app_dir.exists():
        pytest.skip("isolated_safe_query/app not present")

    if str(sq_app_dir) not in sys.path:
        sys.path.insert(0, str(sq_app_dir))

    from safe_query import catalog as sq_catalog

    # Route Safe Query's HTTP hook to our isolated Knowledge Base FastAPI TestClient
    monkeypatch.setenv("KNOWLEDGE_BASE_URL", "http://kb.internal.test")
    monkeypatch.setattr(
        sq_catalog,
        "_remote_kb_fetcher",
        lambda _url, src: kb_client.get(f"/api/v1/catalog/export/{src}").json(),
    )
    sq_catalog.clear_remote_kb_cache()

    loaded_v1 = sq_catalog.load("sqlserver_trades")
    assert loaded_v1 is not None
    assert loaded_v1["provider"] == "agentic_knowledge_base"
    assert loaded_v1["snapshot_version"] == "v001"

    # Privacy labels enforced in Safe Query from Knowledge Base export!
    pii_labels = sq_catalog.catalog_labels("sqlserver_trades")
    assert pii_labels[("DBO", "CLIENTS", "CLIENT_NAME")] == "private"
    assert pii_labels[("DBO", "CLIENTS", "EMAIL")] == "private"

    # Initially `instrument` column on dbo.TRADES was an "AI guess"
    assert loaded_v1["tables"]["dbo.TRADES"]["columns"]["instrument"]["sureness"] == "AI guess"

    # Now Manager locks `column:instrument` on `table:sqlserver.dbo.TRADES` at 100% and promotes v002!
    lock_resp = kb_client.post(
        "/api/v1/governance/manager-lock",
        json={
            "entity_id": "table:sqlserver.dbo.TRADES",
            "attribute_name": "column:instrument",
            "canonical_value": "Approved ISIN or ticker symbol traded by EQ/FX/FI/CM desks",
            "recompile_and_promote": True,
        },
        headers={"X-Actor-Id": "manager_platform_lead@example.com", "X-Actor-Role": "MANAGER"},
    )
    assert lock_resp.status_code == 200

    # Clear Safe Query's 10s TTL cache -> Safe Query immediately sees v002 with sureness='final'!
    sq_catalog.clear_remote_kb_cache()
    loaded_v2 = sq_catalog.load("sqlserver_trades")
    assert loaded_v2["snapshot_version"] == "v002"
    inst_col = loaded_v2["tables"]["dbo.TRADES"]["columns"]["instrument"]
    assert inst_col["sureness"] == "final"
    assert "Approved ISIN" in inst_col["meaning"]

    # Finally, if KB activates KILL_ALL (503), Safe Query gracefully falls back to its local YAML file!
    kb_client.post(
        "/api/v1/kill-switch",
        json={"mode": "KILL_ALL", "reason": "Test fallback resilience"},
        headers={"X-Actor-Id": "manager_platform_lead@example.com", "X-Actor-Role": "MANAGER"},
    )
    sq_catalog.clear_remote_kb_cache()
    fallback_cat = sq_catalog.load("sqlserver_trades")
    assert fallback_cat is not None
    assert fallback_cat.get("provider") != "agentic_knowledge_base"
    assert "dbo.TRADES" in fallback_cat["tables"]
