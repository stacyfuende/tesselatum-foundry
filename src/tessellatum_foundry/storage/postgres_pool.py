"""Bounded synchronous PostgreSQL connection-pool construction for Foundry runtimes."""

from __future__ import annotations

import logging
import math

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


class PostgresPoolConfigurationError(ValueError):
    """The PostgreSQL pool configuration is unsafe or incomplete."""


def create_postgres_connection_pool(
    conninfo: str,
    *,
    min_size: int = 1,
    max_size: int = 8,
    timeout: float = 10.0,
    max_waiting: int = 32,
) -> ConnectionPool:
    """Open a bounded psycopg pool configured for Foundry's dict-row adapters.

    Pass the returned pool's `connection` method as the connection factory
    to PostgresArtifactCatalog, PostgresRunRepository, PostgresDefinitionStore,
    and the durable Job/stage-effect repositories. Scope is still applied
    transaction-locally by each tenant-bound repository.

    Credentials and TLS settings belong in the supplied conninfo or libpq
    environment. This function never logs or rewrites connection information.
    """
    if not isinstance(conninfo, str) or not conninfo.strip():
        raise PostgresPoolConfigurationError("A non-empty PostgreSQL conninfo is required.")
    if (
        not isinstance(min_size, int) or isinstance(min_size, bool)
        or not isinstance(max_size, int) or isinstance(max_size, bool)
        or min_size < 0 or max_size < 1 or min_size > max_size
    ):
        raise PostgresPoolConfigurationError(
            "Pool sizes must be integers with 0 <= min_size <= max_size and max_size >= 1."
        )
    if (
        not isinstance(timeout, (int, float)) or isinstance(timeout, bool)
        or not math.isfinite(timeout) or timeout <= 0
    ):
        raise PostgresPoolConfigurationError("Pool checkout timeout must be finite and positive.")
    if (
        not isinstance(max_waiting, int) or isinstance(max_waiting, bool)
        or max_waiting < 1
    ):
        raise PostgresPoolConfigurationError("max_waiting must be a positive integer.")

    pool = ConnectionPool(
        conninfo=conninfo,
        min_size=min_size,
        max_size=max_size,
        timeout=float(timeout),
        max_waiting=max_waiting,
        kwargs={"row_factory": dict_row},
        open=False,
    )
    # psycopg_pool includes raw libpq connection details in some warning messages.
    # Those details can contain database passwords, so suppress its internal logger
    # and expose only a credential-free initialization error to the runtime logs.
    logging.getLogger("psycopg.pool").disabled = True
    try:
        pool.open(wait=True, timeout=float(timeout))
    except Exception:
        pool.close()
        raise PostgresPoolConfigurationError(
            "PostgreSQL connection pool initialization failed; connection details are suppressed."
        ) from None
    return pool
