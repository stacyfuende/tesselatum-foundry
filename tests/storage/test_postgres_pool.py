from __future__ import annotations

import os

import pytest

from tessellatum_foundry.storage.postgres_pool import (
    PostgresPoolConfigurationError,
    create_postgres_connection_pool,
)

_DSN = os.environ.get("FOUNDRY_POSTGIS_DSN")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"conninfo": ""},
        {"min_size": -1},
        {"min_size": 3, "max_size": 2},
        {"max_size": 0},
        {"timeout": 0},
        {"timeout": float("inf")},
        {"max_waiting": 0},
    ],
)
def test_pool_rejects_invalid_configuration(kwargs):
    conninfo = kwargs.pop("conninfo", "postgresql://unused")
    with pytest.raises(PostgresPoolConfigurationError):
        create_postgres_connection_pool(conninfo, **kwargs)


@pytest.mark.skipif(_DSN is None, reason="FOUNDRY_POSTGIS_DSN is not configured")
def test_pool_returns_dict_row_connections_and_releases_transaction_scope():
    pool = create_postgres_connection_pool(
        _DSN, min_size=1, max_size=1, timeout=10, max_waiting=2
    )
    try:
        with pool.connection() as conn:
            row = conn.execute(
                "SELECT current_user AS database_user, "
                "set_config('foundry.tenant_id', 'tenant-a', true) AS scoped_tenant"
            ).fetchone()
            assert row["database_user"]
            assert row["scoped_tenant"] == "tenant-a"

        with pool.connection() as conn:
            row = conn.execute(
                "SELECT current_setting('foundry.tenant_id', true) AS scoped_tenant"
            ).fetchone()
            assert row["scoped_tenant"] in (None, "")
    finally:
        pool.close()
