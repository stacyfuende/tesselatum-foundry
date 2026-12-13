from __future__ import annotations

from copy import deepcopy

import pytest

from tessellatum_foundry.execution.gazette_route_operation import (
    GazetteRouteOperation,
    GazetteStageResult,
)
from tessellatum_foundry.execution.job_worker import JobExecutionContext, JobOperationError


class FakeDriver:
    def __init__(self, results):
        self.results = results
        self.stages = []

    def execute(self, *, stage, request, checkpoint, context):
        self.stages.append(stage)
        result = self.results[stage]
        return result


def context():
    class Repository:
        def heartbeat(self, **kwargs):
            return kwargs
    return JobExecutionContext(
        Repository(),
        {"tenant_id": "t", "project_id": "p", "job_id": "j"},
        "worker",
        60,
    )


def job():
    return {
        "operation": "gazette.route.reconstruct",
        "request": {"route_id": "GN16879-01", "direction": "outbound"},
    }


def test_gazette_operation_advances_in_declared_order():
    driver = FakeDriver({
        "route_candidate": GazetteStageResult("continue", {"candidate": {"id": "candidate"}}),
    })
    operation = GazetteRouteOperation(driver)
    step = operation.advance(job(), {}, context())
    assert step.stage == "route_candidate"
    assert step.checkpoint["next_stage"] == "source_acquisition"
    assert driver.stages == ["route_candidate"]


def test_review_stage_must_persist_immutable_queue_reference():
    driver = FakeDriver({
        "road_review": GazetteStageResult(
            "waiting_for_review",
            {"road_review_queue": {"artifact_id": "queue", "version": "1.0.0"}},
        )
    })
    operation = GazetteRouteOperation(driver)
    with pytest.raises(JobOperationError, match="immutable road_review_queue"):
        operation.advance(
            job(),
            {"next_stage": "road_review", "route_id": "GN16879-01", "direction": "outbound"},
            context(),
        )


def test_reconstruction_requires_both_immutable_review_decisions():
    driver = FakeDriver({
        "reconstruction": GazetteStageResult("continue", {"candidate": {"artifact_id": "x"}})
    })
    operation = GazetteRouteOperation(driver)
    checkpoint = {
        "next_stage": "reconstruction",
        "route_id": "GN16879-01",
        "direction": "outbound",
        "road_review_decision": {
            "artifact_id": "road-decisions", "version": "1.0.0", "checksum": "abc"
        },
    }
    with pytest.raises(JobOperationError, match="place_review_decision"):
        operation.advance(job(), checkpoint, context())
    assert driver.stages == []


def test_workflow_cannot_succeed_before_report_or_approve_route():
    driver = FakeDriver({
        "validation": GazetteStageResult("succeeded", {"route_approval_status": "not_approved"})
    })
    operation = GazetteRouteOperation(driver)
    checkpoint = {
        "next_stage": "validation",
        "route_id": "GN16879-01",
        "direction": "outbound",
        "road_review_decision": {"artifact_id": "r", "version": "1", "checksum": "a"},
        "place_review_decision": {"artifact_id": "p", "version": "1", "checksum": "b"},
    }
    with pytest.raises(JobOperationError, match="only after report"):
        operation.advance(job(), checkpoint, context())


def test_report_stage_must_keep_route_not_approved():
    driver = FakeDriver({
        "report": GazetteStageResult("succeeded", {"route_approval_status": "approved"})
    })
    operation = GazetteRouteOperation(driver)
    checkpoint = {
        "next_stage": "report",
        "route_id": "GN16879-01",
        "direction": "outbound",
        "road_review_decision": {"artifact_id": "r", "version": "1", "checksum": "a"},
        "place_review_decision": {"artifact_id": "p", "version": "1", "checksum": "b"},
    }
    with pytest.raises(JobOperationError, match="not_approved"):
        operation.advance(job(), checkpoint, context())


def test_checkpoint_cannot_be_reused_for_another_route_or_direction():
    driver = FakeDriver({})
    operation = GazetteRouteOperation(driver)
    with pytest.raises(JobOperationError, match="another route"):
        operation.advance(
            job(),
            {"route_id": "GN16879-02", "direction": "outbound"},
            context(),
        )
