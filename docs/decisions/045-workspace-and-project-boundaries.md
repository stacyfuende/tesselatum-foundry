# ADR-045: Workspace and Project boundaries

**Status:** Proposed  
**Date:** 2026-12-18

## Context

The existing execution model is local-first and does not yet define a hosted multi-tenant control plane. The developer-platform direction requires a durable tenant boundary and a place to group data, workflows, environments and deployments. Core already provides Tessellatum identity and shared platform foundations.

## Decision proposed

Introduce two distinct platform concepts:

- **Workspace** is the tenant and authorization boundary. It owns membership, policy, data classification, sharing and resource budgets.
- **Project** is a named unit of spatial work inside a Workspace. It owns domain context, Artifacts, Recipes, environments, Runs and Deployments.

A Project cannot widen the permissions granted by its Workspace. Cross-Workspace access requires an explicit grant and audit record.

Core remains authoritative for human identity and shared organisation membership. Foundry owns spatial Project semantics and execution policy. Do not create a competing identity provider.

## Consequences

- Existing single-owner app access is treated as a private preview mode, not a multi-tenant implementation.
- Canonical Artifact, Cell, Recipe and Run contracts remain separate from tenancy metadata.
- Persistence and RLS design must be reviewed before implementation.
- No schema migration is authorized by this proposal.
- Tests must prove both authorized access and denied cross-Workspace access.

## Alternatives considered

- One global Foundry namespace: rejected because it makes tenant isolation implicit.
- Project as tenant boundary: deferred; organisations may need multiple projects and consistent membership/policy.
- A separate identity service: rejected because it duplicates Core identity without a demonstrated need.
