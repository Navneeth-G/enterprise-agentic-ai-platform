"""Loop Engineering Engine: Bounded Plan -> Act -> Observe -> Critique -> Decide Execution Loop.

Guarantees:
1. Per-step Global Kill-Switch verification (instant preemption if Manager triggers lockdown)
2. Strict max-step upper bound (prevents runaway agent loops & token burn)
3. Explicit Self-Critique & Epistemic Confidence Calibration (refuses to guess on missing facts)
4. Full observable execution trace returned for debugging and auditability
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable


@dataclass
class LoopStepTrace:
    step_number: int
    phase: str  # PLAN | ACT | OBSERVE | CRITIQUE | ABSTAIN | COMPLETE
    action_name: str
    reasoning: str
    observation_summary: str
    confidence_after_step: float
    elapsed_ms: float


@dataclass
class LoopExecutionResult:
    goal: str
    outcome_status: str  # GROUNDED_ANSWER | PARTIAL_DISPUTED | ABSTAIN_UNKNOWN | BLOCKED_GUARDRAIL
    final_confidence: float
    iterations_used: int
    max_iterations: int
    steps: list[LoopStepTrace] = field(default_factory=list)
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "outcome_status": self.outcome_status,
            "final_confidence": round(self.final_confidence, 2),
            "iterations_used": self.iterations_used,
            "max_iterations": self.max_iterations,
            "steps": [asdict(s) for s in self.steps],
            "payload": self.payload,
        }


class AgenticLoopRunner:
    """Bounded, kill-switch-aware Plan-Act-Observe-Critique agentic loop orchestrator."""

    def __init__(self, max_steps: int = 5, kill_switch_check: Callable[[], None] | None = None):
        self.max_steps = max(2, min(10, max_steps))
        self.kill_switch_check = kill_switch_check

    def run_staged_loop(
        self,
        goal: str,
        step_handlers: list[tuple[str, str, Callable[[dict[str, Any]], tuple[str, str, float, bool]]]],
        initial_state: dict[str, Any] | None = None,
    ) -> LoopExecutionResult:
        """Execute a bounded sequence of agentic reasoning & verification steps.

        Each handler returns: (reasoning, observation_summary, updated_confidence, should_terminate)
        """
        state = dict(initial_state or {})
        traces: list[LoopStepTrace] = []
        current_conf = 0.0

        for idx, (phase, action_name, handler) in enumerate(step_handlers[: self.max_steps], start=1):
            if self.kill_switch_check is not None:
                self.kill_switch_check()

            t0 = time.perf_counter()
            reasoning, obs, current_conf, should_stop = handler(state)
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            traces.append(
                LoopStepTrace(
                    step_number=idx,
                    phase=phase,
                    action_name=action_name,
                    reasoning=reasoning,
                    observation_summary=obs,
                    confidence_after_step=round(current_conf, 2),
                    elapsed_ms=elapsed,
                )
            )
            if should_stop:
                break

        outcome = state.get("outcome_status", "GROUNDED_ANSWER" if current_conf >= 0.5 else "ABSTAIN_UNKNOWN")
        return LoopExecutionResult(
            goal=goal,
            outcome_status=outcome,
            final_confidence=current_conf,
            iterations_used=len(traces),
            max_iterations=self.max_steps,
            steps=traces,
            payload=state,
        )
