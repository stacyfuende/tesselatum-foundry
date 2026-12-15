import pytest

from tessellatum_foundry.api.operator_gateway import (
    _upstream_for,
    create_operator_gateway_server,
)


def test_operator_gateway_routes_only_supported_method_path_pairs():
    assert _upstream_for("GET", "/v1/jobs") == "jobs"
    assert _upstream_for("GET", "/v1/jobs/job-123") == "jobs"
    assert _upstream_for("GET", "/v1/jobs/job-123/events") == "jobs"
    assert _upstream_for("GET", "/v1/jobs/../events") is None
    assert _upstream_for("GET", "/v1/jobs/./events") is None
    assert _upstream_for("POST", "/v1/jobs/../review") is None
    assert _upstream_for("GET", "/v1/artifacts/artifact-1/../content") is None
    assert _upstream_for("GET", "/v1/artifacts/artifact-1/./content") is None
    assert _upstream_for("GET", "/v1/artifacts/artifact-1/%2e%2e/content") is None
    assert _upstream_for("POST", "/v1/jobs") == "jobs"
    assert _upstream_for("POST", "/v1/jobs/job-123/review") == "jobs"
    assert _upstream_for("GET", "/v1/artifacts/artifact-1/1.0.0/content") == "artifacts"
    assert _upstream_for("POST", "/v1/reviews/decisions") == "reviews"
    assert _upstream_for("DELETE", "/v1/jobs/job-123") is None
    assert _upstream_for("POST", "/v1/artifacts/a/1/content") is None
    assert _upstream_for("GET", "/v1/reviews/decisions") is None
    assert _upstream_for("GET", "/v1/jobs/job-123/review") is None
    assert _upstream_for("POST", "/admin/secrets") is None


def test_gateway_requires_exact_loopback_upstreams():
    with pytest.raises(ValueError):
        create_operator_gateway_server(
            upstreams={
                "jobs": ("127.0.0.1", 8766),
                "artifacts": ("127.0.0.1", 8767),
                "reviews": ("0.0.0.0", 8768),
            },
        )
    with pytest.raises(ValueError):
        create_operator_gateway_server(
            upstreams={"jobs": ("127.0.0.1", 8766)},
        )


def test_gateway_rejects_invalid_concurrency_and_port():
    upstreams = {
        "jobs": ("127.0.0.1", 8766),
        "artifacts": ("127.0.0.1", 8767),
        "reviews": ("127.0.0.1", 8768),
    }
    with pytest.raises(ValueError):
        create_operator_gateway_server(upstreams=upstreams, max_concurrency=0)
    with pytest.raises(ValueError):
        create_operator_gateway_server(upstreams=upstreams, port=0)
