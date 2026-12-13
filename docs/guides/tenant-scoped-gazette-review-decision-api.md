# Tenant-scoped Gazette review decision API

The review-decision boundary is implemented in
`tessellatum_foundry.api.review_decisions_http`. It is a separate HTTP server
factory so a trusted host can compose it with the Jobs and Artifact APIs without
exposing the legacy shared-service-token network API.

## Host composition

Create it with the same trusted `PrincipalResolver` and tenant-scoped immutable
Artifact catalog used by the other authenticated APIs:

```python
from tessellatum_foundry.api.review_decisions_http import create_review_decisions_server

review_server = create_review_decisions_server(
    principal_resolver=principal_resolver,
    artifact_catalog=artifact_catalog,
    host="127.0.0.1",
    port=8083,
)
```

The host is responsible for lifecycle management, TLS/ingress, origin policy,
and trusted credential validation. The factory does not implement JWT parsing,
JWKS retrieval, user login, or production secret management.

## Submit a decision

`POST /v1/reviews/decisions` requires a bearer credential whose verified
principal has the `gazette.review.submit` action. Example road decision:

```json
{
  "queue_artifact": {
    "artifact_id": "road-queue-GN16879-01-outbound",
    "version": "1.0.0",
    "checksum": "<sha256>"
  },
  "decision_artifact_id": "road-review-GN16879-01-outbound-0001",
  "decision_artifact_version": "1.0.0",
  "review_type": "road",
  "entry_id": "outbound-0000",
  "source_id": "way/123",
  "decision": "select",
  "rationale": "The source feature matches the gazetted road instruction."
}
```

For place review, set `review_type` to `place`; `entry_id` is the place
queue entry ID. Supported decisions are the existing place-review decisions:
`select`, `approve_anchor`, `reject`, and `needs_more_evidence`. Anchor
approval still requires that the same candidate was previously selected.
`max_snap_distance_m` is optional and defaults to 50 metres, bounded by the
place-review domain rule.

The server derives reviewer identity and review time. It rejects extra request
fields, so callers cannot supply tenant/project scope, reviewer identity, or
timestamps. It loads the exact queue version within the principal's tenant and
project, verifies the SHA-256 checksum and expected Artifact role, applies the
existing domain decision function, and writes a new immutable JSON Artifact.
The output Artifact uses the same queue role and includes the exact parent queue
reference in `metadata.parent_queue_artifact`, as required by the review-resume
verifier.

The caller supplies a new Artifact ID and version. For the first decision,
omit `previous_decision_artifact`. For each subsequent decision, supply the
reference returned for the immediately preceding decision as
`previous_decision_artifact`. The API verifies that this Artifact belongs to
the same tenant/project, has the expected review role, and is a direct child of
the original paused queue snapshot. It applies the next decision to that
Artifact's content, preserving all earlier choices. Every decision Artifact
retains the original paused queue as its `parent_queue_artifact`, and records
the preceding decision reference separately. This lets the reviewer accumulate
a complete review state while the Job resume verifier still checks the exact
original checkpoint. Reusing an existing immutable identity with different
content is a conflict; clients must create a fresh Artifact ID/version for each
decision. The Jobs review-resume endpoint remains a separate operation: it
verifies that the final decision Artifact is a direct child of the exact queue
snapshot at which the Job paused before re-queuing the Job.

## Current boundary and limitations

- The API is implemented and has focused tests for trusted reviewer identity,
  tenant/project scoping, queue checksum, queue role, candidate validation, and
  parent lineage, and cumulative multi-decision review state.
- The server factory is not yet wired into a deployed host or operator UI.
- Production identity/JWKS validation, durable object storage, PostgreSQL
  connection/role configuration, TLS/ingress, and deployment composition remain
  environment-specific and unconfigured.
- No production migrations, service deployments, or paid resources are required
  by this code change.
