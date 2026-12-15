"""Trusted composition root for the durable Gazette route worker.

The caller must inject a Job repository and stage-effect ledger connected to
the same trusted PostgreSQL deployment. Jobs are claimed from that database;
tenant/project scope is never accepted from worker environment or HTTP input.
"""
from __future__ import annotations

from tessellatum_foundry.execution.gazette_route_http_driver import (
    FoundryRouteApiClient,
    HttpGazetteRouteStageDriver,
)
from tessellatum_foundry.execution.gazette_route_operation import GazetteRouteOperation
from tessellatum_foundry.execution.gazette_worker_gateway import (
    WorkerGatewayGazetteRouteStageDriver,
)
from tessellatum_foundry.execution.idempotent_gazette_driver import (
    IdempotentGazetteRouteStageDriver,
)
from tessellatum_foundry.execution.job_worker import (
    JobOperationRegistry,
    JobRepository,
    JobWorker,
)
from tessellatum_foundry.execution.stage_effects import PostgresStageEffectLedger


def create_gazette_job_worker(
    *,
    repository: JobRepository,
    stage_effect_ledger: PostgresStageEffectLedger,
    route_api_client: FoundryRouteApiClient,
    worker_id: str,
    lease_seconds: int = 300,
    max_steps_per_claim: int = 1,
) -> JobWorker:
    """Compose the allowlisted Gazette operation with durable stage-call guard.

    The caller is responsible for providing trusted PostgreSQL connections,
    running approved migrations, keeping the route API credential server-side,
    and ensuring the route API's Artifact store is durable and appropriately
    isolated. This factory does not start a process or apply migrations.
    """
    if repository is None or stage_effect_ledger is None or route_api_client is None:
        raise ValueError("Job repository, stage-effect ledger and route API client are required.")
    if not isinstance(worker_id, str) or not worker_id.strip():
        raise ValueError("A trusted worker identity is required.")
    if not isinstance(lease_seconds, int) or isinstance(lease_seconds, bool) or not 30 <= lease_seconds <= 3600:
        raise ValueError("Worker lease must be between 30 and 3600 seconds.")

    http_driver = HttpGazetteRouteStageDriver(route_api_client)
    guarded_driver = IdempotentGazetteRouteStageDriver(
        http_driver, stage_effect_ledger, lease_seconds=lease_seconds
    )
    operations = JobOperationRegistry()
    operations.register("gazette.route.reconstruct", GazetteRouteOperation(guarded_driver))
    return JobWorker(
        repository=repository,
        operations=operations,
        worker_id=worker_id,
        lease_seconds=lease_seconds,
        max_steps_per_claim=max_steps_per_claim,
    )



def create_gazette_gateway_job_worker(
    *,
    repository: JobRepository,
    stage_effect_ledger: PostgresStageEffectLedger,
    worker_gateway_client: FoundryRouteApiClient,
    worker_id: str,
    lease_seconds: int = 300,
    max_steps_per_claim: int = 1,
) -> JobWorker:
    """Compose Gazette Jobs against the isolated worker gateway, not the GIS API.

    The client token must be a registered machine credential understood by
    the gateway's WorkerPrincipalResolver. The gateway independently verifies
    the live Job claim and tenant/project scope for every stage request.
    """
    if repository is None or stage_effect_ledger is None or worker_gateway_client is None:
        raise ValueError("Job repository, stage-effect ledger and worker gateway client are required.")
    if not isinstance(worker_id, str) or not worker_id.strip():
        raise ValueError("A trusted worker identity is required.")
    if (
        not isinstance(lease_seconds, int) or isinstance(lease_seconds, bool)
        or not 30 <= lease_seconds <= 3600
    ):
        raise ValueError("Worker lease must be between 30 and 3600 seconds.")

    gateway_driver = WorkerGatewayGazetteRouteStageDriver(worker_gateway_client)
    guarded_driver = IdempotentGazetteRouteStageDriver(
        gateway_driver, stage_effect_ledger, lease_seconds=lease_seconds
    )
    operations = JobOperationRegistry()
    operations.register("gazette.route.reconstruct", GazetteRouteOperation(guarded_driver))
    return JobWorker(
        repository=repository,
        operations=operations,
        worker_id=worker_id,
        lease_seconds=lease_seconds,
        max_steps_per_claim=max_steps_per_claim,
    )
