"""Apache Airflow 2.x DAG Definition for Agentic Knowledge Base Compilation & Kill-Switch Check.

Drop this file into your Apache Airflow `dags/` directory to visualize and orchestrate
the 7-stage Knowledge Base Compilation Pipeline directly in Airflow (showing live Light Green
running, Dark Green success, and Red failed/killed node states) alongside the Manager Command Center UI.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timedelta

from airflow import DAG
from airflow.exceptions import AirflowFailException
from airflow.operators.python import PythonOperator

KB_API_BASE = os.getenv("AGENTIC_KB_API_URL", "http://host.docker.internal:8095")


def _api_call(path: str, method: str = "GET", payload: dict | None = None) -> dict:
    req = urllib.request.Request(
        f"{KB_API_BASE}{path}",
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={
            "Content-Type": "application/json",
            "X-Actor-Id": "airflow_scheduler@example.com",
            "X-Actor-Role": "ELIGIBLE_DEV",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise AirflowFailException(f"HTTP {exc.code} from Agentic KB API ({path}): {body}") from exc


def check_manager_kill_switch(**_ctx) -> None:
    ks = _api_call("/api/v1/kill-switch")
    if ks.get("kill_switch_mode") != "ACTIVE":
        raise AirflowFailException(
            f"Halted by Manager Kill Switch: mode={ks.get('kill_switch_mode')} ({ks.get('reason')})"
        )


def trigger_incremental_kb_compile(**ctx) -> str:
    run = _api_call(
        "/api/v1/dag/trigger",
        method="POST",
        payload={
            "force_full_rebuild": False,
            "promote_to_production": False,
            "trigger_source": "apache_airflow_dag",
        },
    )
    ctx["ti"].xcom_push(key="kb_dag_run", value=run)
    return run.get("produced_version", "unknown")


def verify_stage_outcome(stage_order: int, **ctx) -> dict:
    check_manager_kill_switch()
    run = ctx["ti"].xcom_pull(task_ids="trigger_kb_compiler", key="kb_dag_run") or {}
    stages = {s["stage_order"]: s for s in run.get("stages", [])}
    st = stages.get(stage_order, {})
    if st.get("color_state") == "RED_FAILED":
        raise AirflowFailException(f"Stage {stage_order} failed: {st.get('logs')}")
    return st.get("metrics", {})


with DAG(
    dag_id="agentic_enterprise_kb_compiler",
    description="7-Stage Agentic Knowledge Base & Multi-DB Lineage Compiler with Manager Kill-Switch Gate",
    start_date=datetime(2026, 1, 1),
    schedule=None,
    catchup=False,
    default_args={"owner": "ai-engineering", "retries": 0, "retry_delay": timedelta(minutes=1)},
    tags=["agentic-ai", "knowledge-base", "lineage", "context-engineering"],
) as dag:
    t0_kill_switch = PythonOperator(
        task_id="0_verify_manager_kill_switch_off",
        python_callable=check_manager_kill_switch,
    )
    t_run = PythonOperator(
        task_id="trigger_kb_compiler",
        python_callable=trigger_incremental_kb_compile,
    )
    t1 = PythonOperator(task_id="1_raw_file_and_hash_scan", python_callable=verify_stage_outcome, op_kwargs={"stage_order": 1})
    t2 = PythonOperator(task_id="2_sql_ast_and_collibra_lineage", python_callable=verify_stage_outcome, op_kwargs={"stage_order": 2})
    t3 = PythonOperator(task_id="3_agentic_entity_and_claim_loop", python_callable=verify_stage_outcome, op_kwargs={"stage_order": 3})
    t4 = PythonOperator(task_id="4_gap_and_conflict_detection", python_callable=verify_stage_outcome, op_kwargs={"stage_order": 4})
    t5 = PythonOperator(task_id="5_human_governance_alert_gate", python_callable=verify_stage_outcome, op_kwargs={"stage_order": 5})
    t6 = PythonOperator(task_id="6_compile_snapshot_bundle", python_callable=verify_stage_outcome, op_kwargs={"stage_order": 6})
    t7 = PythonOperator(task_id="7_validate_blob_registry", python_callable=verify_stage_outcome, op_kwargs={"stage_order": 7})

    t0_kill_switch >> t_run >> t1 >> t2 >> t3 >> t4 >> t5 >> t6 >> t7
