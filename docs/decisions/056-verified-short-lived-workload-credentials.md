# ADR-056: Verified short-lived workload credentials

- **Status:** Accepted (HS256 resolver implemented; deployment wiring pending)
- **Date:** 2026-12-13

## Context

ADR-054 defined a worker-principal contract but left the deployment credential resolver abstract. The route API must distinguish a registered machine worker from a user or a caller holding the older shared service token.

## Decision

1. Implement a standard-library HS256 JWT resolver for workload credentials.
2. Signing keys are injected by deployment configuration as a key-ID-to-secret mapping. Every key must contain at least 256 bits of secret material. The resolver does not issue tokens or read secrets from repository files.
3. The resolver pins issuer and audience, requires a registered subject, validates signature, token type, issue/not-before/expiry times, and limits token lifetime to 15 minutes by default (configurable up to one hour).
4. A token ID (jti) is mandatory. A deployment-provided revocation lookup is consulted on every resolution; lookup failure fails closed.
5. Worker ID and allowed operations are taken only from a server-owned subject registry. Claims cannot grant their own worker ID or operation permissions.
6. Key IDs support controlled key rotation. Deployments should retain old verification keys only for the maximum accepted token lifetime.

## Security limits

- HS256 is appropriate only where the issuer and API can securely share and rotate a high-entropy secret. A managed asymmetric workload identity or mTLS adapter may be preferable where available.
- This resolver is not mounted in the HTTP server. It does not by itself make any route endpoint worker-authenticated.
- The Job claim and stage authorizer in ADR-054 remain mandatory after token verification.
- Deployment must protect signing keys, worker registry and revocation service; use TLS; and ensure the token issuer does not issue credentials to untrusted workloads.
