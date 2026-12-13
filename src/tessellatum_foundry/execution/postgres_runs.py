"""PostgreSQL-backed Run and Validation Report repository.

The repository is bound to one trusted tenant/project at construction time.
Callers must never build this adapter from request-supplied scope values.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from tessellatum_foundry.execution.runs import (
    _ALLOWED_TRANSITION_FIELDS,
    _ALLOWED_TRANSITIONS,
    _IMMUTABLE_FIELDS,
    _SET_ONCE_FIELDS,
    _TERMINAL_STATES,
    RunStateError,
)
from tessellatum_foundry.storage.artifacts import utc_timestamp
from tessellatum_foundry.validation.contracts import ContractRegistry


class PostgresRunRepository:
    """Tenant-bound implementation of the RunRepository interface.

    The connection factory must return psycopg 3 connections configured with
    dict_row. Tenant/project scope is fixed by the trusted composition root and
    is applied transaction-locally to every database transaction.
    """

    def __init__(
        self,
        connection_factory,
        *,
        tenant_id: str,
        project_id: str,
        contracts: ContractRegistry | None = None,
    ) -> None:
        if not callable(connection_factory):
            raise TypeError("connection_factory must be callable.")
        self._connect = connection_factory
        self.tenant_id, self.project_id = self._scope(tenant_id, project_id)
        self.contracts = contracts or ContractRegistry()

    @staticmethod
    def _scope(tenant_id: str, project_id: str) -> tuple[str, str]:
        for name, value in (("tenant_id", tenant_id), ("project_id", project_id)):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} is required.")
        return tenant_id, project_id

    def _set_scope(self, cur: Any) -> None:
        cur.execute(
            """SELECT
                set_config('foundry.tenant_id', %s, true),
                set_config('foundry.project_id', %s, true)""",
            (self.tenant_id, self.project_id),
        )

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)

    @staticmethod
    def _without_events(record: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in record.items() if key != "events"}

    def create_queued_run(
        self,
        *,
        run_id: str,
        cell: dict[str, str],
        capability: dict[str, str],
        input_snapshots: list[dict[str, Any]],
        normalized_parameters: dict[str, Any],
        attempt: int = 1,
        retry_of_run_id: str | None = None,
        recipe: dict[str, str] | None = None,
        recipe_execution_id: str | None = None,
        recipe_node_id: str | None = None,
        recipe_node_order: int | None = None,
    ) -> dict[str, Any]:
        created_at = utc_timestamp()
        record: dict[str, Any] = {
            "run_id": run_id,
            "attempt": attempt,
            "cell": cell,
            "capability": capability,
            "status": "queued",
            "created_at": created_at,
            "input_snapshots": input_snapshots,
            "normalized_parameters": normalized_parameters,
            "events": [{"timestamp": created_at, "event_type": "run_queued"}],
        }
        if retry_of_run_id is not None:
            record["retry_of_run_id"] = retry_of_run_id
        if recipe is not None:
            record["recipe"] = recipe
        if recipe_execution_id is not None:
            record["recipe_execution_id"] = recipe_execution_id
        if recipe_node_id is not None:
            record["recipe_node_id"] = recipe_node_id
        if recipe_node_order is not None:
            record["recipe_node_order"] = recipe_node_order
        self.contracts.validate("run.schema.json", record)

        try:
            with self._connect() as conn, conn.cursor() as cur:
                self._set_scope(cur)
                cur.execute(
                    """INSERT INTO foundry_runs (
                        tenant_id, project_id, run_id, status, created_at, payload
                    ) VALUES (%s, %s, %s, 'queued', %s, %s::jsonb)
                    RETURNING creation_sequence""",
                    (
                        self.tenant_id, self.project_id, run_id, created_at,
                        self._json(self._without_events(record)),
                    ),
                )
                row = cur.fetchone()
                record["creation_sequence"] = row["creation_sequence"]
                self.contracts.validate("run.schema.json", record)
                cur.execute(
                    """UPDATE foundry_runs SET payload=%s::jsonb
                    WHERE tenant_id=%s AND project_id=%s AND run_id=%s""",
                    (
                        self._json(self._without_events(record)),
                        self.tenant_id, self.project_id, run_id,
                    ),
                )
                cur.execute(
                    """INSERT INTO foundry_run_events (
                        tenant_id, project_id, run_id, event_sequence,
                        occurred_at, event_type
                    ) VALUES (%s, %s, %s, 1, %s, 'run_queued')""",
                    (self.tenant_id, self.project_id, run_id, created_at),
                )
        except Exception as error:
            if getattr(error, "sqlstate", None) == "23505":
                raise RunStateError(f"Run {run_id} already exists.") from error
            raise
        return record

    def get_run(self, run_id: str) -> dict[str, Any]:
        with self._connect() as conn, conn.cursor() as cur:
            self._set_scope(cur)
            cur.execute(
                """SELECT payload FROM foundry_runs
                WHERE tenant_id=%s AND project_id=%s AND run_id=%s""",
                (self.tenant_id, self.project_id, run_id),
            )
            row = cur.fetchone()
            if row is None:
                raise FileNotFoundError(f"Run {run_id} was not found.")
            record = dict(row["payload"])
            cur.execute(
                """SELECT occurred_at, event_type, detail
                FROM foundry_run_events
                WHERE tenant_id=%s AND project_id=%s AND run_id=%s
                ORDER BY event_sequence""",
                (self.tenant_id, self.project_id, run_id),
            )
            record["events"] = [
                {
                    "timestamp": event["occurred_at"].isoformat(),
                    "event_type": event["event_type"],
                    **({"detail": event["detail"]} if event["detail"] is not None else {}),
                }
                for event in cur.fetchall()
            ]
        self.contracts.validate("run.schema.json", record)
        return record

    def transition(
        self,
        run_id: str,
        *,
        expected_status: str,
        new_status: str,
        fields: dict[str, Any] | None = None,
        event_type: str,
        event_detail: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        changes = fields or {}
        with self._connect() as conn, conn.cursor() as cur:
            self._set_scope(cur)
            cur.execute(
                """SELECT payload, status FROM foundry_runs
                WHERE tenant_id=%s AND project_id=%s AND run_id=%s
                FOR UPDATE""",
                (self.tenant_id, self.project_id, run_id),
            )
            row = cur.fetchone()
            if row is None:
                raise FileNotFoundError(f"Run {run_id} was not found.")
            current = dict(row["payload"])
            current["status"] = row["status"]
            if row["status"] in _TERMINAL_STATES:
                raise RunStateError(f"Terminal Run {run_id} is immutable.")
            if row["status"] != expected_status:
                raise RunStateError(
                    f"Run {run_id} is {row['status']!r}, not expected {expected_status!r}."
                )
            if new_status not in _ALLOWED_TRANSITIONS.get(row["status"], set()):
                raise RunStateError(f"Invalid Run transition: {row['status']} -> {new_status}.")
            for name in _IMMUTABLE_FIELDS:
                if name in changes and changes[name] != current.get(name):
                    raise RunStateError(f"Run provenance field {name!r} is immutable.")
            for name in _SET_ONCE_FIELDS:
                if name in changes and name in current and changes[name] != current[name]:
                    raise RunStateError(
                        f"Run execution identity field {name!r} cannot be changed."
                    )
            permitted = _ALLOWED_TRANSITION_FIELDS[(row["status"], new_status)]
            unexpected = set(changes) - permitted
            if unexpected:
                raise RunStateError(
                    "Fields " + ", ".join(sorted(unexpected))
                    + f" are not permitted for transition {row['status']} -> {new_status}."
                )

            updated = {**current, **changes, "status": new_status}
            event = {"timestamp": utc_timestamp(), "event_type": event_type}
            if event_detail:
                event["detail"] = event_detail
            cur.execute(
                """SELECT occurred_at, event_type, detail
                FROM foundry_run_events
                WHERE tenant_id=%s AND project_id=%s AND run_id=%s
                ORDER BY event_sequence""",
                (self.tenant_id, self.project_id, run_id),
            )
            previous_events = [
                {
                    "timestamp": item["occurred_at"].isoformat(),
                    "event_type": item["event_type"],
                    **({"detail": item["detail"]} if item["detail"] is not None else {}),
                }
                for item in cur.fetchall()
            ]
            self.contracts.validate(
                "run.schema.json", {**updated, "events": [*previous_events, event]}
            )
            cur.execute(
                """UPDATE foundry_runs
                SET status=%s, payload=%s::jsonb, updated_at=clock_timestamp()
                WHERE tenant_id=%s AND project_id=%s AND run_id=%s""",
                (
                    new_status, self._json(self._without_events(updated)),
                    self.tenant_id, self.project_id, run_id,
                ),
            )
            cur.execute(
                """SELECT COALESCE(MAX(event_sequence), 0) + 1 AS next_sequence
                FROM foundry_run_events
                WHERE tenant_id=%s AND project_id=%s AND run_id=%s""",
                (self.tenant_id, self.project_id, run_id),
            )
            sequence = cur.fetchone()["next_sequence"]
            cur.execute(
                """INSERT INTO foundry_run_events (
                    tenant_id, project_id, run_id, event_sequence,
                    occurred_at, event_type, detail
                ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)""",
                (
                    self.tenant_id, self.project_id, run_id, sequence,
                    event["timestamp"], event_type,
                    self._json(event_detail) if event_detail else None,
                ),
            )
        return self.get_run(run_id)

    def save_validation_report(self, report: dict[str, Any]) -> dict[str, Any]:
        self.contracts.validate("validation-report.schema.json", report)
        report_id = report["report_id"]
        canonical = self._json(report)
        checksum = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        with self._connect() as conn, conn.cursor() as cur:
            self._set_scope(cur)
            cur.execute(
                """INSERT INTO foundry_validation_reports (
                    tenant_id, project_id, report_id, checksum_sha256, payload
                ) VALUES (%s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (tenant_id, project_id, report_id) DO NOTHING
                RETURNING payload""",
                (self.tenant_id, self.project_id, report_id, checksum, canonical),
            )
            row = cur.fetchone()
            if row is not None:
                return row["payload"]
            cur.execute(
                """SELECT checksum_sha256, payload
                FROM foundry_validation_reports
                WHERE tenant_id=%s AND project_id=%s AND report_id=%s""",
                (self.tenant_id, self.project_id, report_id),
            )
            existing = cur.fetchone()
            if existing is None:
                raise RuntimeError("Validation Report conflict could not be resolved.")
            if existing["checksum_sha256"].strip() != checksum or existing["payload"] != report:
                raise RunStateError(
                    f"Validation Report {report_id} already exists with different content."
                )
            return existing["payload"]

    def get_validation_report(self, report_id: str) -> dict[str, Any]:
        with self._connect() as conn, conn.cursor() as cur:
            self._set_scope(cur)
            cur.execute(
                """SELECT payload FROM foundry_validation_reports
                WHERE tenant_id=%s AND project_id=%s AND report_id=%s""",
                (self.tenant_id, self.project_id, report_id),
            )
            row = cur.fetchone()
        if row is None:
            raise FileNotFoundError(f"Validation Report {report_id} was not found.")
        report = row["payload"]
        self.contracts.validate("validation-report.schema.json", report)
        return report

    def list_runs(self) -> list[dict[str, Any]]:
        with self._connect() as conn, conn.cursor() as cur:
            self._set_scope(cur)
            cur.execute(
                """SELECT run_id FROM foundry_runs
                WHERE tenant_id=%s AND project_id=%s
                ORDER BY created_at, creation_sequence, run_id""",
                (self.tenant_id, self.project_id),
            )
            run_ids = [row["run_id"] for row in cur.fetchall()]
        return [self.get_run(run_id) for run_id in run_ids]

    def list_runs_for_recipe_execution(
        self, recipe_execution_id: str
    ) -> list[dict[str, Any]]:
        return [
            run for run in self.list_runs()
            if run.get("recipe_execution_id") == recipe_execution_id
        ]

    def list_cache_candidates(self, cache_key: str) -> list[dict[str, Any]]:
        candidates = [
            run for run in self.list_runs()
            if run["status"] == "succeeded"
            and run.get("cache", {}).get("cache_key") == cache_key
            and run.get("outputs")
            and run.get("validation_report_ids")
        ]
        return sorted(
            candidates,
            key=lambda run: (run.get("finished_at", ""), run["run_id"]),
            reverse=True,
        )
