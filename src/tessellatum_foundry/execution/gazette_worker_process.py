"""Single-process, loopback-isolated Gazette worker runtime.

This entrypoint deliberately does not run migrations, create Storage buckets,
or expose the worker gateway publicly. It requires pre-provisioned trusted
PostgreSQL, a private Supabase Storage bucket, and server-side credentials.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import signal
import tempfile
import threading
from urllib.parse import urlsplit
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Mapping

from tessellatum_foundry.api.artifacts_http import create_artifact_content_server
from tessellatum_foundry.api.jobs_http import create_jobs_server
from tessellatum_foundry.api.operator_gateway import create_operator_gateway_server
from tessellatum_foundry.api.review_decisions_http import create_review_decisions_server
from tessellatum_foundry.api.reviewer_assertion import ReviewerAssertionSigner
from tessellatum_foundry.api.reconciliation_assertion import ReconciliationAssertionSigner
from tessellatum_foundry.execution.stage_effect_reconciliation import PostgresStageEffectReconciliationEvidenceVerifier
from tessellatum_foundry.api.supabase_identity import SupabaseAuthPrincipalResolver
from tessellatum_foundry.api.worker_gateway import create_worker_gateway_server
from tessellatum_foundry.api.worker_identity import AuthenticatedWorker
from tessellatum_foundry.api.worker_runtime import create_tenant_scoped_gazette_stage_executor
from tessellatum_foundry.execution import (
    PostgresGazetteReviewArtifactVerifier,
    PostgresJobRepository,
    WorkerJobRepository,
    PostgresStageEffectLedger,
    WorkerStageEffectLedger,
    create_gazette_gateway_job_worker,
    create_gazette_stage_handlers,
)
from tessellatum_foundry.execution.gazette_route_http_driver import FoundryRouteApiClient
from tessellatum_foundry.storage import PostgresArtifactCatalog, SupabaseStorageObjectStore
from tessellatum_foundry.storage.postgres_pool import create_postgres_connection_pool

_LOG = logging.getLogger("tessellatum.foundry.gazette_worker")


@dataclass(frozen=True, slots=True)
class WorkerSettings:
    database_url: str
    worker_database_url: str
    application_database_role: str
    worker_database_role: str
    supabase_url: str
    storage_key: str
    artifact_bucket: str
    ors_api_key: str
    worker_token: str
    worker_id: str
    runtime_root: Path
    poll_seconds: float
    gateway_port: int
    postgres_pool_max: int
    overpass_endpoint: str
    publishable_key: str | None = None
    operator_user_id: str | None = None
    reviewer_assertion_secret: bytes | None = None
    reviewer_assertion_key_id: str = "review-v1"
    reconciliation_assertion_secret: bytes | None = None
    reconciliation_assertion_key_id: str = "reconciliation-v1"
    tenant_id: str | None = None
    project_id: str | None = None
    public_port: int | None = None
    jobs_port: int | None = None
    artifacts_port: int | None = None
    reviews_port: int | None = None


def load_settings(env: Mapping[str, str] | None = None, *, require_operator: bool = False) -> WorkerSettings:
    """Validate all mandatory configuration before opening external connections."""
    values = os.environ if env is None else env

    def required(name: str, minimum: int = 1) -> str:
        value = values.get(name, "")
        if not isinstance(value, str) or len(value.strip()) < minimum:
            raise ValueError(f"Required runtime setting {name} is missing or too short.")
        return value.strip()

    try:
        poll_seconds = float(values.get("FOUNDRY_WORKER_POLL_SECONDS", "2"))
        gateway_port = int(values.get("FOUNDRY_INTERNAL_GATEWAY_PORT", "8765"))
        pool_max = int(values.get("FOUNDRY_POSTGRES_POOL_MAX", "4"))
    except (TypeError, ValueError):
        raise ValueError("Worker polling, gateway port and pool size must be numeric.") from None
    if not 0.25 <= poll_seconds <= 30:
        raise ValueError("FOUNDRY_WORKER_POLL_SECONDS must be between 0.25 and 30.")
    if not 1024 <= gateway_port <= 65535:
        raise ValueError("FOUNDRY_INTERNAL_GATEWAY_PORT must be between 1024 and 65535.")
    if not 1 <= pool_max <= 8:
        raise ValueError("FOUNDRY_POSTGRES_POOL_MAX must be between 1 and 8.")

    supabase_url = required("SUPABASE_URL", 12)
    parsed_supabase = urlsplit(supabase_url)
    if (
        parsed_supabase.scheme != "https" or not parsed_supabase.hostname
        or parsed_supabase.username or parsed_supabase.password
        or parsed_supabase.query or parsed_supabase.fragment
    ):
        raise ValueError("SUPABASE_URL must be a clean HTTPS project origin.")
    overpass_endpoint = values.get(
        "FOUNDRY_OVERPASS_ENDPOINT", "https://overpass-api.de/api/interpreter"
    ).strip()
    if not overpass_endpoint.startswith("https://"):
        raise ValueError("FOUNDRY_OVERPASS_ENDPOINT must use HTTPS.")

    ors_api_key = values.get("ORS_API_KEY", "") or values.get("OPENROUTESERVICE_API_KEY", "")
    if not isinstance(ors_api_key, str) or len(ors_api_key.strip()) < 16:
        raise ValueError(
            "Required runtime setting ORS_API_KEY (or OPENROUTESERVICE_API_KEY) is missing or too short."
        )

    operator = {}
    if require_operator:
        try:
            public_port = int(values.get("PORT", "10000"))
            jobs_port = int(values.get("FOUNDRY_JOBS_API_PORT", "8766"))
            artifacts_port = int(values.get("FOUNDRY_ARTIFACTS_API_PORT", "8767"))
            reviews_port = int(values.get("FOUNDRY_REVIEWS_API_PORT", "8768"))
        except (TypeError, ValueError):
            raise ValueError("Operator API ports must be numeric.") from None
        ports = (gateway_port, jobs_port, artifacts_port, reviews_port)
        if any(not 1024 <= item <= 65535 for item in ports) or not 1 <= public_port <= 65535:
            raise ValueError("Operator API ports are outside the permitted range.")
        if len(set(ports)) != len(ports) or public_port in ports:
            raise ValueError("Public and loopback operator ports must be distinct.")
        reviewer_secret_text = values.get("FOUNDRY_REVIEW_ASSERTION_SECRET", "").strip()
        if reviewer_secret_text and len(reviewer_secret_text.encode("utf-8")) < 32:
            raise ValueError("FOUNDRY_REVIEW_ASSERTION_SECRET must contain at least 32 bytes.")
        reviewer_key_id = values.get("FOUNDRY_REVIEW_ASSERTION_KEY_ID", "review-v1").strip()
        if not reviewer_key_id or "." in reviewer_key_id:
            raise ValueError("FOUNDRY_REVIEW_ASSERTION_KEY_ID must be non-empty and contain no periods.")
        reconciliation_secret_text = values.get("FOUNDRY_RECONCILIATION_ASSERTION_SECRET", "").strip()
        if reconciliation_secret_text and len(reconciliation_secret_text.encode("utf-8")) < 32:
            raise ValueError("FOUNDRY_RECONCILIATION_ASSERTION_SECRET must contain at least 32 bytes.")
        reconciliation_key_id = values.get("FOUNDRY_RECONCILIATION_ASSERTION_KEY_ID", "reconciliation-v1").strip()
        if not reconciliation_key_id or "." in reconciliation_key_id:
            raise ValueError("FOUNDRY_RECONCILIATION_ASSERTION_KEY_ID must be non-empty and contain no periods.")
        operator = {
            "publishable_key": required("SUPABASE_PUBLISHABLE_KEY", 16),
            "operator_user_id": required("FOUNDRY_OPERATOR_USER_ID", 36),
            "reviewer_assertion_secret": reviewer_secret_text.encode("utf-8") if reviewer_secret_text else None,
            "reviewer_assertion_key_id": reviewer_key_id,
            "reconciliation_assertion_secret": reconciliation_secret_text.encode("utf-8") if reconciliation_secret_text else None,
            "reconciliation_assertion_key_id": reconciliation_key_id,
            "tenant_id": required("FOUNDRY_TENANT_ID", 1),
            "project_id": required("FOUNDRY_PROJECT_ID", 1),
            "public_port": public_port,
            "jobs_port": jobs_port,
            "artifacts_port": artifacts_port,
            "reviews_port": reviews_port,
        }

    application_role = required("FOUNDRY_APPLICATION_DB_ROLE", 1)
    worker_role = required("FOUNDRY_WORKER_DB_ROLE", 1)
    role_pattern = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
    if not role_pattern.fullmatch(application_role) or not role_pattern.fullmatch(worker_role):
        raise ValueError("Database role settings must be simple PostgreSQL role identifiers.")
    if application_role == worker_role or application_role in {"postgres", "service_role"} or worker_role in {"postgres", "service_role"}:
        raise ValueError("Application and worker database roles must be distinct restricted logins.")

    return WorkerSettings(
        database_url=required("FOUNDRY_DATABASE_URL", 16),
        worker_database_url=required("FOUNDRY_WORKER_DATABASE_URL", 16),
        application_database_role=application_role,
        worker_database_role=worker_role,
        supabase_url=supabase_url,
        storage_key=required("SUPABASE_SERVICE_ROLE_KEY", 32),
        artifact_bucket=required("FOUNDRY_ARTIFACT_BUCKET", 1),
        ors_api_key=ors_api_key.strip(),
        worker_token=required("FOUNDRY_WORKER_TOKEN", 32),
        worker_id=required("FOUNDRY_WORKER_ID", 1),
        runtime_root=Path(values.get("FOUNDRY_RUNTIME_ROOT", tempfile.gettempdir() + "/foundry-runtime")),
        poll_seconds=poll_seconds,
        gateway_port=gateway_port,
        postgres_pool_max=pool_max,
        overpass_endpoint=overpass_endpoint,
        **operator,
    )


class StaticWorkerPrincipalResolver:
    """Constant-time single-worker secret resolver for a private loopback gateway.

    The raw token is never stored on the resolver or logged. Rotate the secret
    through the deployment's secret manager; do not reuse a user session token.
    """

    def __init__(self, *, token: str, worker_id: str) -> None:
        if not isinstance(token, str) or len(token) < 32:
            raise ValueError("Worker token must contain at least 32 characters.")
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValueError("Worker ID is required.")
        self._token_digest = hashlib.sha256(token.encode("utf-8")).digest()
        self.worker_id = worker_id
        self._operations = frozenset({"gazette.route.reconstruct"})

    def resolve(self, bearer_token: str) -> AuthenticatedWorker | None:
        if not isinstance(bearer_token, str):
            return None
        supplied = hashlib.sha256(bearer_token.encode("utf-8")).digest()
        if not hmac.compare_digest(supplied, self._token_digest):
            return None
        return AuthenticatedWorker(
            issuer="tessellatum-foundry-private-worker",
            subject=self.worker_id,
            audience="foundry-internal-gazette-gateway",
            worker_id=self.worker_id,
            operations=self._operations,
        )


def _assert_database_login(
    pool, expected_role: str, label: str, *,
    expected_principal_type: str, expected_worker_id: str | None = None,
    expected_reviewer_member: bool | None = None,
    expected_reconciliation_member: bool | None = None,
) -> None:
    """Fail closed unless the live PostgreSQL login is the configured restricted principal."""
    with pool.connection() as conn:
        row = conn.execute(
            """
            SELECT role.rolname::text AS session_user, role.rolcanlogin,
                   role.rolinherit, role.rolsuper, role.rolbypassrls, role.rolcreaterole,
                   role.rolcreatedb, role.rolreplication,
                   foundry_security.current_principal_type() AS principal_type,
                   foundry_security.current_worker_id() AS worker_id,
                   pg_has_role(session_user, 'foundry_runtime', 'MEMBER') AS runtime_member,
                   pg_has_role(session_user, 'foundry_reviewer_runtime', 'MEMBER') AS reviewer_member,
                   pg_has_role(session_user, 'foundry_reconciliation_runtime', 'MEMBER') AS reconciliation_member,
                   EXISTS (
                       SELECT 1 FROM pg_roles AS privileged_role
                       WHERE privileged_role.rolname IN
                           ('postgres', 'service_role', 'foundry_function_owner', 'foundry_security_owner', 'foundry_worker_function_owner', 'foundry_reviewer_function_owner', 'foundry_reconciliation_function_owner')
                         AND pg_has_role(session_user, privileged_role.oid, 'MEMBER')
                   ) AS privileged_membership
            FROM pg_roles AS role
            WHERE role.rolname = session_user
            """
        ).fetchone()
    identity = dict(row) if isinstance(row, Mapping) else dict(zip(
        ("session_user", "rolcanlogin", "rolinherit", "rolsuper", "rolbypassrls",
         "rolcreaterole", "rolcreatedb", "rolreplication",
         "principal_type", "worker_id", "runtime_member", "reviewer_member", "reconciliation_member", "privileged_membership"), row
    ))
    if identity.get("session_user") != expected_role:
        raise RuntimeError(
            f"Configured {label} database role does not match the authenticated PostgreSQL login."
        )
    if (
        identity.get("rolcanlogin") is not True
        or identity.get("rolinherit") is not True
        or any(identity.get(flag) is not False for flag in (
            "rolsuper", "rolbypassrls", "rolcreaterole", "rolcreatedb", "rolreplication"
        ))
    ):
        raise RuntimeError(
            f"Configured {label} database login is not a restricted non-privileged role."
        )
    if identity.get("principal_type") != expected_principal_type:
        raise RuntimeError(
            f"Configured {label} database login has the wrong Foundry principal type."
        )
    if identity.get("worker_id") != expected_worker_id:
        raise RuntimeError(
            f"Configured {label} database login does not match its mapped worker identity."
        )
    if identity.get("runtime_member") is not True:
        raise RuntimeError(
            f"Configured {label} database login is not a member of the restricted runtime role."
        )
    if identity.get("privileged_membership") is not False:
        raise RuntimeError(
            f"Configured {label} database login inherits a privileged database role."
        )
    if (
        expected_reviewer_member is not None
        and identity.get("reviewer_member") is not expected_reviewer_member
    ):
        raise RuntimeError(
            f"Configured {label} database login has an unexpected reviewer capability membership."
        )
    if (
        expected_reconciliation_member is not None
        and identity.get("reconciliation_member") is not expected_reconciliation_member
    ):
        raise RuntimeError(
            f"Configured {label} database login has an unexpected reconciliation capability membership."
        )


def run(*, serve_operator: bool = False) -> None:
    """Start the durable worker and, optionally, its owner-authenticated operator API."""
    settings = load_settings(require_operator=serve_operator)
    object_store = SupabaseStorageObjectStore(
        supabase_url=settings.supabase_url,
        service_role_key=settings.storage_key,
        bucket=settings.artifact_bucket,
    )
    object_store.assert_private_bucket()
    from tessellatum_foundry.capabilities.network_route import OpenRouteServiceAdapter
    network_route_worker = OpenRouteServiceAdapter(api_key=settings.ors_api_key)
    operator_resolver = None
    if serve_operator:
        operator_resolver = SupabaseAuthPrincipalResolver(
            supabase_url=settings.supabase_url,
            publishable_key=settings.publishable_key,
            owner_user_id=settings.operator_user_id,
            tenant_id=settings.tenant_id,
            project_id=settings.project_id,
        )

    application_pool = create_postgres_connection_pool(
        settings.database_url,
        min_size=1,
        max_size=settings.postgres_pool_max,
        timeout=10,
        max_waiting=16,
    )
    try:
        worker_pool = create_postgres_connection_pool(
            settings.worker_database_url,
            min_size=1,
            max_size=settings.postgres_pool_max,
            timeout=10,
            max_waiting=16,
        )
    except Exception:
        application_pool.close()
        raise
    try:
        _assert_database_login(
            application_pool, settings.application_database_role, "application",
            expected_principal_type="application",
            expected_reviewer_member=settings.reviewer_assertion_secret is not None,
            expected_reconciliation_member=settings.reconciliation_assertion_secret is not None,
        )
        _assert_database_login(
            worker_pool, settings.worker_database_role, "worker",
            expected_principal_type="worker", expected_worker_id=settings.worker_id,
            expected_reviewer_member=False,
            expected_reconciliation_member=False,
        )
    except Exception:
        worker_pool.close()
        application_pool.close()
        raise
    servers = []
    server_threads = []
    stop = threading.Event()

    def request_stop(_signum, _frame) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    try:
        application_catalog = PostgresArtifactCatalog(application_pool.connection, object_store)
        worker_catalog = PostgresArtifactCatalog(worker_pool.connection, object_store)
        application_jobs = PostgresJobRepository(application_pool.connection)
        worker_jobs = WorkerJobRepository(
            PostgresJobRepository(worker_pool.connection),
            worker_id=settings.worker_id,
        )
        stage_effect_ledger = PostgresStageEffectLedger(worker_pool.connection)
        stage_effects = WorkerStageEffectLedger(
            stage_effect_ledger,
            worker_id=settings.worker_id,
        )
        gateway_stage_effects = WorkerStageEffectLedger(
            stage_effect_ledger,
            worker_id=settings.worker_id,
            operation="gazette.route.reconstruct.gateway",
        )
        resolver = StaticWorkerPrincipalResolver(
            token=settings.worker_token,
            worker_id=settings.worker_id,
        )
        handlers = create_gazette_stage_handlers(
            overpass_endpoint=settings.overpass_endpoint,
        )

        runtime_root = settings.runtime_root.resolve()

        def scoped_runtime_root(scope) -> Path:
            scope_key = hashlib.sha256(
                (scope.tenant_id + "\0" + scope.project_id).encode("utf-8")
            ).hexdigest()
            path = runtime_root / scope_key
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                path.chmod(0o700)
            except OSError:
                pass
            return path

        executor = create_tenant_scoped_gazette_stage_executor(
            connection_factory=worker_pool.connection,
            runtime_root=scoped_runtime_root,
            handlers=handlers,
            network_route_worker=network_route_worker,
        )
        worker_gateway_server = create_worker_gateway_server(
            resolver=resolver,
            job_repository=worker_jobs,
            artifact_catalog=worker_catalog,
            stage_executor=executor,
            stage_effect_ledger=gateway_stage_effects,
            host="127.0.0.1",
            port=settings.gateway_port,
        )
        servers.append(("worker-gateway", worker_gateway_server))

        if serve_operator:
            review_verifier = PostgresGazetteReviewArtifactVerifier(application_catalog)
            reconciliation_signer = (
                ReconciliationAssertionSigner(
                    settings.reconciliation_assertion_secret,
                    key_id=settings.reconciliation_assertion_key_id,
                )
                if settings.reconciliation_assertion_secret is not None
                else None
            )
            reconciliation_repository = PostgresStageEffectLedger(application_pool.connection)
            reconciliation_verifier = PostgresStageEffectReconciliationEvidenceVerifier(application_catalog)
            review_signer = (
                ReviewerAssertionSigner(
                    settings.reviewer_assertion_secret,
                    key_id=settings.reviewer_assertion_key_id,
                )
                if settings.reviewer_assertion_secret is not None
                else None
            )
            jobs_api = create_jobs_server(
                principal_resolver=operator_resolver,
                repository=application_jobs,
                artifact_verifier=review_verifier,
                reviewer_assertion_signer=review_signer,
                stage_effect_repository=reconciliation_repository,
                reconciliation_evidence_verifier=reconciliation_verifier,
                reconciliation_assertion_signer=reconciliation_signer,
                host="127.0.0.1",
                port=settings.jobs_port,
            )
            artifacts_api = create_artifact_content_server(
                principal_resolver=operator_resolver,
                artifact_catalog=application_catalog,
                host="127.0.0.1",
                port=settings.artifacts_port,
            )
            reviews_api = create_review_decisions_server(
                principal_resolver=operator_resolver,
                artifact_catalog=application_catalog,
                host="127.0.0.1",
                port=settings.reviews_port,
            )
            public_api = create_operator_gateway_server(
                upstreams={
                    "jobs": ("127.0.0.1", settings.jobs_port),
                    "artifacts": ("127.0.0.1", settings.artifacts_port),
                    "reviews": ("127.0.0.1", settings.reviews_port),
                },
                host="0.0.0.0",
                port=settings.public_port,
            )
            servers.extend([
                ("jobs-api", jobs_api),
                ("artifacts-api", artifacts_api),
                ("reviews-api", reviews_api),
                ("operator-gateway", public_api),
            ])

        for name, server in servers:
            thread = threading.Thread(
                target=server.serve_forever,
                name=f"foundry-{name}",
                daemon=True,
            )
            thread.start()
            server_threads.append((server, thread))

        gateway_client = FoundryRouteApiClient(
            f"http://127.0.0.1:{settings.gateway_port}",
            settings.worker_token,
            allow_loopback_http=True,
        )
        worker = create_gazette_gateway_job_worker(
            repository=worker_jobs,
            stage_effect_ledger=stage_effects,
            worker_gateway_client=gateway_client,
            worker_id=settings.worker_id,
            lease_seconds=300,
            max_steps_per_claim=1,
        )
        _LOG.info("Gazette worker started; internal gateway and domain APIs are loopback-only.")
        if serve_operator:
            _LOG.info("Owner-authenticated operator API is listening on the configured public port.")
        while not stop.is_set():
            try:
                # Expired-lease recovery is a maintenance capability, not a worker
                # capability. Leave stale claims for the separately provisioned
                # maintenance workflow; this runtime must never attempt recovery.
                result = worker.run_once()
                if result is None:
                    stop.wait(settings.poll_seconds)
                elif result.get("status") in {"failed", "succeeded", "waiting_for_review"}:
                    _LOG.info("Gazette Job reached status=%s", result.get("status"))
            except Exception as error:
                # Do not log request payloads, provider responses, or credentials.
                _LOG.error("Gazette worker iteration failed (%s)", type(error).__name__)
                stop.wait(settings.poll_seconds)
    finally:
        for server, thread in reversed(server_threads):
            if thread.is_alive():
                server.shutdown()
                thread.join(timeout=5)
            server.server_close()
        for _name, server in servers:
            if not any(server is existing for existing, _thread in server_threads):
                server.server_close()
        worker_pool.close()
        application_pool.close()


def _configure_logging() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def main() -> None:
    _configure_logging()
    run()


def main_operator() -> None:
    _configure_logging()
    run(serve_operator=True)


if __name__ == "__main__":
    main()
