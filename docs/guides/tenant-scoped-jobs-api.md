# Running the tenant-scoped Jobs API

The Jobs HTTP boundary is deliberately separate from the existing network-route
service-token API. It is created with two injected dependencies:

- a `PrincipalResolver` supplied by the trusted host application; and
- a `PostgresJobRepository` using a psycopg 3 connection factory with
  `dict_row` rows.

The resolver is the security boundary. Before returning an
`AuthenticatedPrincipal`, it must validate the incoming credential's
signature or introspection result, issuer, audience, expiry, token constraints,
and authoritative tenant/project membership. It must derive granted actions
from trusted roles/scopes, not request data. The Foundry interface does not
validate JWTs or implement an identity provider.

Example composition (the resolver implementation is host-owned):

```python
import psycopg
from psycopg.rows import dict_row

from tessellatum_foundry.api.jobs_http import create_jobs_server
from tessellatum_foundry.execution.jobs import PostgresJobRepository

def connection_factory():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)

repository = PostgresJobRepository(connection_factory)
server = create_jobs_server(
    principal_resolver=trusted_host_resolver,
    repository=repository,
    host="127.0.0.1",
    port=8081,
)
server.serve_forever()
```

## HTTP contract

- `POST /v1/jobs`: JSON body with exactly `operation` and `request`;
  requires `Authorization: Bearer …`, `Idempotency-Key`, and action
  `jobs:create`. Returns 201 for a new Job or 200 for an idempotent replay.
- `GET /v1/jobs?limit=50`: lists at most 100 newest Jobs in the authenticated tenant/project; requires action `jobs:read`. The optional `limit` must be a single integer from 1 to 100.
- `GET /v1/jobs/{job_id}`: requires action `jobs:read`.
- `GET /v1/jobs/{job_id}/events`: requires action `jobs:read`.

Tenant and project IDs are never accepted as scope selectors. If included in a
submission body they must match the trusted principal or the request is
rejected; the repository scope always comes from that principal. Reads outside
the principal's project return the same 404 as an unknown Job.

## Deployment boundary

Bind the service to loopback or a private network and place it behind a trusted
application gateway with TLS, request rate limits, and secret management. Do
not expose this development HTTP server directly to the public internet. The
existing service-wide bearer token does not authenticate Jobs users and is
not accepted by this API.

The host must still supply and test its real identity adapter, configure the
PostgreSQL connection/pool and apply migration `0001_durable_jobs.sql` through
its approved migration process. This guide does not authorize a live migration,
deployment, or public exposure. Worker execution, cancellation, and review
resume endpoints are not part of this initial HTTP boundary.
