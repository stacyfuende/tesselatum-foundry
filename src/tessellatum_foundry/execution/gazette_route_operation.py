"""Checkpointed Gazette route workflow orchestration.

The operation owns the stage order and review gates. A deployment-specific
driver performs each bounded stage using the existing Foundry source,
planning, reconstruction and validation services. No stage is inferred from
untrusted Job request data, and human decisions remain immutable Artifacts.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from tessellatum_foundry.execution.job_worker import (
    JobExecutionContext,
    JobOperationError,
    JobStep,
)

_STAGE_ORDER = (
    "route_candidate",
    "place_gazetteer_acquisition",
    "source_acquisition",
    "road_review",
    "place_review",
    "reconstruction",
    "validation",
    "report",
)
_REVIEW_STAGES = {"road_review", "place_review"}


@dataclass(frozen=True, slots=True)
class GazetteStageResult:
    """Output of one domain stage; all references must be immutable."""

    outcome: Literal["continue", "waiting_for_review", "succeeded"]
    checkpoint_updates: dict[str, Any]
    artifact_refs: tuple[dict[str, Any], ...] = ()
    run_ids: tuple[str, ...] = ()
    detail: dict[str, Any] | None = None


class GazetteRouteStageDriver(Protocol):
    """Adapter over concrete Foundry services; one call performs one bounded stage."""

    def execute(
        self,
        *,
        stage: str,
        request: dict[str, Any],
        checkpoint: dict[str, Any],
        context: JobExecutionContext,
    ) -> GazetteStageResult:
        ...


class GazetteRouteOperation:
    """Orchestrate source-backed Gazette reconstruction without approving routes.

    The driver is deliberately injected: it must be composed from the Foundry
    artifact, OSM, review, graph reconstruction and validation services by the
    trusted application/worker composition root. This class does not fabricate
    provider results or perform network I/O itself.
    """

    operation_id = "gazette.route.reconstruct"

    def __init__(self, driver: GazetteRouteStageDriver) -> None:
        if not callable(getattr(driver, "execute", None)):
            raise TypeError("Gazette route stage driver must implement execute().")
        self.driver = driver

    def advance(
        self,
        job: dict[str, Any],
        checkpoint: dict[str, Any],
        context: JobExecutionContext,
    ) -> JobStep:
        request = job.get("request")
        if not isinstance(request, dict):
            raise JobOperationError("Gazette route Job request must be an object.")
        route_id = request.get("route_id")
        direction = request.get("direction")
        if not isinstance(route_id, str) or not route_id.strip():
            raise JobOperationError("Gazette route request requires route_id.")
        if direction not in {"outbound", "return"}:
            raise JobOperationError("Gazette route direction must be outbound or return.")

        checkpoint = dict(checkpoint or {})
        stage = checkpoint.get("next_stage", _STAGE_ORDER[0])
        if stage not in _STAGE_ORDER:
            raise JobOperationError("Gazette route checkpoint contains an unknown stage.")
        if checkpoint.get("route_id", route_id) != route_id:
            raise JobOperationError("Gazette route checkpoint belongs to another route.")
        if checkpoint.get("direction", direction) != direction:
            raise JobOperationError("Gazette route checkpoint belongs to another direction.")

        # Reconstruction is impossible until both independent analyst review
        # outputs are present. The driver must verify their exact Artifact
        # checksums, parent queue IDs and trusted reviewer identities.
        if stage == "reconstruction":
            self._require_review_artifact(checkpoint, "road_review_decision")
            self._require_review_artifact(checkpoint, "place_review_decision")

        result = self.driver.execute(
            stage=stage,
            request=request,
            checkpoint=checkpoint,
            context=context,
        )
        if not isinstance(result, GazetteStageResult):
            raise JobOperationError("Gazette stage driver returned an invalid result.")
        if not isinstance(result.checkpoint_updates, dict):
            raise JobOperationError("Gazette stage checkpoint updates must be an object.")
        if result.outcome == "waiting_for_review" and stage not in _REVIEW_STAGES:
            raise JobOperationError("Only road and place review stages may pause for review.")
        if stage in _REVIEW_STAGES and result.outcome == "waiting_for_review":
            required = (
                "road_review_queue" if stage == "road_review"
                else "place_review_queue"
            )
            self._require_artifact_ref(result.checkpoint_updates, required)

        next_checkpoint = {
            **checkpoint,
            **result.checkpoint_updates,
            "route_id": route_id,
            "direction": direction,
            "last_completed_stage": stage,
        }
        if result.outcome == "continue":
            next_index = _STAGE_ORDER.index(stage) + 1
            if next_index >= len(_STAGE_ORDER):
                raise JobOperationError("Final Gazette stage cannot continue beyond report.")
            next_checkpoint["next_stage"] = _STAGE_ORDER[next_index]
        elif result.outcome == "waiting_for_review":
            # The trusted review-resume path must add the immutable decision
            # Artifact reference and explicitly set next_stage before requeue.
            next_checkpoint["waiting_at_stage"] = stage
            next_checkpoint.pop("next_stage", None)
        else:
            if stage != "report":
                raise JobOperationError("Gazette workflow may succeed only after report.")
            if next_checkpoint.get("route_approval_status") != "not_approved":
                raise JobOperationError("Reconstruction report must preserve not_approved status.")
            next_checkpoint["next_stage"] = None

        return JobStep(
            stage=stage,
            outcome=result.outcome,
            checkpoint=next_checkpoint,
            run_ids=result.run_ids,
            artifact_refs=result.artifact_refs,
            detail=result.detail or {},
        )

    @staticmethod
    def _require_artifact_ref(payload: dict[str, Any], key: str) -> None:
        reference = payload.get(key)
        if not isinstance(reference, dict) or any(
            not isinstance(reference.get(field), str) or not reference[field].strip()
            for field in ("artifact_id", "version", "checksum")
        ):
            raise JobOperationError(
                f"Gazette workflow requires an immutable {key} Artifact reference."
            )

    @classmethod
    def _require_review_artifact(cls, checkpoint: dict[str, Any], key: str) -> None:
        cls._require_artifact_ref(checkpoint, key)
