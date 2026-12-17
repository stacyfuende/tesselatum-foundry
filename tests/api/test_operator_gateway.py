import pytest

from tessellatum_foundry.api.operator_gateway import (
    _upstream_for,
    create_operator_gateway_server,
)


def test_operator_gateway_routes_only_supported_method_path_pairs():
    assert _upstream_for("GET", "/v1/jobs") == "jobs"
    assert _upstream_for("GET", "/v1/jobs/job-123") == "jobs"
    assert _upstream_for("GET", "/v1/jobs/job%3A123") == "jobs"
    assert _upstream_for("GET", "/v1/jobs/job-123/events") == "jobs"
    assert _upstream_for("GET", "/v1/jobs/job%2Fother") is None
    assert _upstream_for("GET", "/v1/jobs/job%5Cother") is None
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



def test_owner_console_is_same_origin_and_exposes_only_public_auth_config(monkeypatch):
    import json
    import socket
    import threading
    import urllib.request
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "viewer" / "operator-console"
    monkeypatch.setenv("FOUNDRY_OPERATOR_UI_ROOT", str(root))
    monkeypatch.setenv("SUPABASE_URL", "https://project.example.supabase.co")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_public_value_123456")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "must-never-be-exposed")
    monkeypatch.setenv("FOUNDRY_OPERATOR_USER_ID", "owner-id-must-never-be-exposed")

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = create_operator_gateway_server(
        upstreams={
            "jobs": ("127.0.0.1", 8766),
            "artifacts": ("127.0.0.1", 8767),
            "reviews": ("127.0.0.1", 8768),
        },
        host="127.0.0.1",
        port=port,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        with urllib.request.urlopen(base + "/operator/") as response:
            html = response.read().decode("utf-8")
            assert response.status == 200
            assert response.headers["Content-Type"].startswith("text/html")
            assert "Content-Security-Policy" in response.headers
            assert "Continue with Google" in html
        with urllib.request.urlopen(base + "/operator/operator.js") as response:
            assert response.status == 200
            script = response.read().decode("utf-8")
            assert "signInWithOAuth" in script
            assert "/v1/reviews/decisions" in script
            assert "approve_anchor" in script
            assert "/review" in script
            assert "previous_decision_artifact" in script
            assert "gazette-publication" in html
            assert "gazette-route-number" in html
            assert "outbound-text" in html
            assert "stops-geojson" in html
            assert "parseStopsGeoJSON" in script
            assert 'source: {' in script
            assert 'stops,' in script
            assert "OpenRouteService and OpenStreetMap Overpass" in script
            assert "request: { route_id: routeId, direction }" not in script
        with urllib.request.urlopen(base + "/operator-config") as response:
            config = json.loads(response.read())
        assert config == {
            "supabase_url": "https://project.example.supabase.co",
            "publishable_key": "sb_publishable_public_value_123456",
        }
        assert "must-never-be-exposed" not in json.dumps(config)
        assert "owner-id-must-never-be-exposed" not in json.dumps(config)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
