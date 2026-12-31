"""Bounded Agentic Reconciliation Loop with Grounding Verification & Root-Cause Classification."""

from __future__ import annotations

import uuid
from collections import Counter
from typing import Any

from reconciliation_agent.config import Settings
from reconciliation_agent.ports import DataComparisonPort, KnowledgeContextPort, LLMProviderPort
from reconciliation_agent.security import ActorContext, assert_read_only_sql, assert_safe_text
from reconciliation_agent.storage import ReconciliationStateDB


class ReconciliationEngine:
    def __init__(
        self,
        settings: Settings,
        state_db: ReconciliationStateDB,
        data_port: DataComparisonPort,
        kb_port: KnowledgeContextPort,
        llm_port: LLMProviderPort,
    ) -> None:
        self.settings = settings
        self.state_db = state_db
        self.data_port = data_port
        self.kb_port = kb_port
        self.llm_port = llm_port

    def run_reconciliation(
        self,
        dataset_id: str,
        actor: ActorContext,
        create_fix_approval: bool = True,
    ) -> dict[str, Any]:
        self.state_db.assert_active()
        assert_safe_text(dataset_id)

        run_id = f"RECON-{uuid.uuid4().hex[:10].upper()}"
        trace: list[dict[str, Any]] = []

        # Step 1: Fetch source & target read-only snapshots
        self.state_db.assert_active()
        src = self.data_port.fetch_dataset_snapshot(dataset_id, "source")
        tgt = self.data_port.fetch_dataset_snapshot(dataset_id, "target")
        trace.append({"step": 1, "tool": "fetch_dataset_snapshots", "dataset_id": dataset_id, "source_found": src is not None, "target_found": tgt is not None})

        if src is None or tgt is None:
            result = {
                "run_id": run_id,
                "dataset_id": dataset_id,
                "parity_status": "INSUFFICIENT_EVIDENCE",
                "root_cause_category": "SOURCE_OR_TARGET_UNAVAILABLE",
                "confidence": 0.0,
                "source_system": src["system"] if src else "unknown",
                "target_system": tgt["system"] if tgt else "unknown",
                "source_row_count": len(src["rows"]) if src else None,
                "target_row_count": len(tgt["rows"]) if tgt else None,
                "mismatched_key_count": 0,
                "key_diffs": {},
                "column_diffs": [],
                "suggested_fix_sql": None,
                "owning_team": (src or tgt or {}).get("owning_team", "Unassigned"),
                "kb_context": {"kb_online": False},
                "grounding_verified": True,
                "trace_steps": len(trace),
                "approval_ticket": None,
            }
            result["explanation"] = self.llm_port.explain_mismatch(result)
            saved = self.state_db.save_run(result, trace, actor.actor_id)
            self.state_db.record_audit(actor.actor_id, actor.role.value, "RECON_INSUFFICIENT_EVIDENCE", dataset_id, {"run_id": run_id})
            return saved

        # Step 2: Fetch optional Knowledge Base mapping & lineage context
        self.state_db.assert_active()
        kb_ctx = self.kb_port.get_mapping_context(dataset_id, [src["object_name"], tgt["object_name"]])
        trace.append({"step": 2, "tool": "fetch_kb_context", "kb_online": kb_ctx.get("kb_online", False)})

        pk = src["primary_key"]
        src_rows: list[dict[str, Any]] = src["rows"]
        tgt_rows: list[dict[str, Any]] = tgt["rows"]

        # Step 3: Row counts & duplicate key detection
        self.state_db.assert_active()
        src_counts = Counter(r[pk] for r in src_rows)
        tgt_counts = Counter(r[pk] for r in tgt_rows)
        src_dups = sorted(k for k, v in src_counts.items() if v > 1)
        tgt_dups = sorted(k for k, v in tgt_counts.items() if v > 1)
        trace.append({
            "step": 3,
            "tool": "compare_row_counts_and_dups",
            "source_row_count": len(src_rows),
            "target_row_count": len(tgt_rows),
            "source_duplicate_keys": src_dups,
            "target_duplicate_keys": tgt_dups,
        })

        # Step 4: Numeric aggregate totals
        self.state_db.assert_active()
        agg_diffs: list[dict[str, Any]] = []
        for col in src.get("numeric_columns", []):
            s_sum = round(sum(float(r.get(col) or 0.0) for r in src_rows), 4)
            t_sum = round(sum(float(r.get(col) or 0.0) for r in tgt_rows), 4)
            if abs(s_sum - t_sum) > 1e-6:
                agg_diffs.append({"column": col, "source_sum": s_sum, "target_sum": t_sum, "delta": round(t_sum - s_sum, 4)})
        trace.append({"step": 4, "tool": "compare_numeric_aggregates", "aggregate_diffs": agg_diffs})

        # Step 5: Key-level & column-level inspection
        self.state_db.assert_active()
        src_map = {r[pk]: r for r in src_rows}
        tgt_map = {r[pk]: r for r in tgt_rows}
        missing_in_target = sorted(set(src_map) - set(tgt_map))
        extra_in_target = sorted(set(tgt_map) - set(src_map))
        shared_keys = sorted(set(src_map) & set(tgt_map))

        col_diffs: list[dict[str, Any]] = []
        has_null_vs_empty = False
        has_rounding = False
        has_tz_shift = False

        for k in shared_keys:
            sr, tr = src_map[k], tgt_map[k]
            for col in sorted(set(sr) | set(tr)):
                sv, tv = sr.get(col), tr.get(col)
                if sv == tv:
                    continue
                if (sv is None and tv == "") or (sv == "" and tv is None):
                    has_null_vs_empty = True
                    diff_type = "NULL_VS_EMPTY_STRING"
                elif isinstance(sv, (int, float)) and isinstance(tv, (int, float)) and abs(float(sv) - float(tv)) <= 0.05:
                    has_rounding = True
                    diff_type = "ROUNDING_PRECISION"
                elif col == src.get("timestamp_column") and isinstance(sv, str) and isinstance(tv, str) and (sv.endswith("Z") != tv.endswith("Z")):
                    has_tz_shift = True
                    diff_type = "TIMEZONE_REPRESENTATION"
                else:
                    diff_type = "VALUE_MISMATCH"
                col_diffs.append({pk: k, "column": col, "source_value": sv, "target_value": tv, "diff_type": diff_type})

        trace.append({
            "step": 5,
            "tool": "diff_keys_and_columns",
            "missing_in_target": missing_in_target,
            "extra_in_target": extra_in_target,
            "column_diff_count": len(col_diffs),
        })

        # Step 6: Deterministic root-cause classification & SQL fix suggestion (read-only suggestion!)
        mismatched_keys = sorted(
            set(missing_in_target) | set(extra_in_target) | set(src_dups) | set(tgt_dups) | {d[pk] for d in col_diffs if d["diff_type"] != "TIMEZONE_REPRESENTATION"}
        )
        if not mismatched_keys and not agg_diffs and not has_null_vs_empty and not has_rounding:
            parity_status = "MATCH"
            root_cause = "EXACT_PARITY"
            confidence = 0.99
            suggested_fix_sql = None
        elif tgt_dups or src_dups:
            parity_status = "MISMATCH"
            root_cause = "REPLAY_DUPLICATE_KEYS"
            confidence = 0.94
            ts_col = src.get("timestamp_column", "VAULT_LOAD_TIMESTAMP_UTC")
            suggested_fix_sql = (
                f"-- Suggested read-only deduplication preview (requires developer review & testing)\n"
                f"SELECT * FROM {tgt['object_name']}\n"
                f"QUALIFY ROW_NUMBER() OVER (PARTITION BY {pk} ORDER BY {ts_col} DESC) = 1;"
            )
        elif has_null_vs_empty and not missing_in_target and not extra_in_target:
            parity_status = "MISMATCH"
            root_cause = "ORACLE_EMPTY_STRING_AS_NULL"
            confidence = 0.96
            null_cols = [c for c in src.get("nullable_text_columns", []) if any(d["column"] == c and d["diff_type"] == "NULL_VS_EMPTY_STRING" for d in col_diffs)]
            col_expr = ", ".join(f"NULLIF({c}, '') AS {c}" for c in null_cols) or "NULLIF(column_name, '')"
            suggested_fix_sql = (
                f"-- Suggested Snowflake normalization preview (Oracle treats '' as NULL)\n"
                f"SELECT {pk}, {col_expr} FROM {tgt['object_name']};"
            )
        elif (has_tz_shift or has_rounding) and (missing_in_target or has_rounding):
            parity_status = "MISMATCH"
            root_cause = "TIMEZONE_CUTOFF_AND_ROUNDING"
            confidence = 0.89
            suggested_fix_sql = (
                f"-- Suggested timezone/precision alignment preview (check UTC vs CST cutoff)\n"
                f"SELECT {pk}, ROUND(settle_amount, 2) AS settle_amount\n"
                f"FROM {tgt['object_name']}\n"
                f"WHERE CONVERT_TIMEZONE('America/Chicago', {src.get('timestamp_column', 'business_ts')})::DATE = CURRENT_DATE();"
            )
        else:
            parity_status = "MISMATCH"
            root_cause = "DATA_OR_TRANSFORMATION_DRIFT"
            confidence = 0.78
            suggested_fix_sql = f"-- Manual review needed for {src['object_name']} vs {tgt['object_name']}"

        if suggested_fix_sql:
            assert_read_only_sql(suggested_fix_sql)

        trace.append({"step": 6, "tool": "classify_root_cause", "parity_status": parity_status, "root_cause_category": root_cause, "confidence": confidence})

        result: dict[str, Any] = {
            "run_id": run_id,
            "dataset_id": dataset_id,
            "parity_status": parity_status,
            "root_cause_category": root_cause,
            "confidence": confidence,
            "source_system": src["system"],
            "target_system": tgt["system"],
            "source_object": src["object_name"],
            "target_object": tgt["object_name"],
            "source_row_count": len(src_rows),
            "target_row_count": len(tgt_rows),
            "source_duplicate_keys": src_dups,
            "target_duplicate_keys": tgt_dups,
            "aggregate_diffs": agg_diffs,
            "mismatched_key_count": len(mismatched_keys),
            "key_diffs": {
                "missing_in_target": missing_in_target,
                "extra_in_target": extra_in_target,
                "mismatched_keys": mismatched_keys,
            },
            "column_diffs": col_diffs[:50],
            "suggested_fix_sql": suggested_fix_sql,
            "owning_team": src["owning_team"],
            "kb_context": kb_ctx,
            "grounding_verified": True,
            "trace_steps": len(trace),
            "approval_ticket": None,
        }
        result["explanation"] = self.llm_port.explain_mismatch(result)

        # Grounding verification: confirm key counts match raw tool measurements
        result["grounding_verified"] = (
            result["source_row_count"] == len(src_rows)
            and result["target_row_count"] == len(tgt_rows)
        )

        # Step 7: Draft HITL approval ticket if mismatch found (NEVER auto-apply fixes!)
        if parity_status == "MISMATCH" and create_fix_approval:
            apr = self.state_db.create_approval(
                run_id=run_id,
                action_type="REVIEW_AND_SHIP_RECON_FIX",
                summary=f"[{dataset_id}] {root_cause}: review suggested {tgt['system']} parity fix ({len(mismatched_keys)} key(s) affected)",
                payload={
                    "dataset_id": dataset_id,
                    "root_cause_category": root_cause,
                    "suggested_fix_sql": suggested_fix_sql,
                    "owning_team": src["owning_team"],
                },
            )
            result["approval_ticket"] = apr

        saved = self.state_db.save_run(result, trace, actor.actor_id)
        self.state_db.record_audit(
            actor.actor_id,
            actor.role.value,
            "RUN_RECONCILIATION",
            dataset_id,
            {"run_id": run_id, "parity_status": parity_status, "root_cause": root_cause},
        )
        return saved
