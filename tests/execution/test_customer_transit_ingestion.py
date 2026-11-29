import json

import pytest

from tessellatum_foundry.execution.capabilities import CapabilityRegistry
from tessellatum_foundry.execution.customer_ingestion import (
    CustomerSourceIngestionError,
    ingest_customer_geojson,
)
from tessellatum_foundry.storage.artifacts import FileSystemArtifactStore


def transit_request():
    return {
        "request_id": "panda-roam-routes-001",
        "job_type": "standardize_transit_routes",
        "product_name": "Panda Roam Nairobi bus routes",
        "source_file": {
            "file_name": "nairobi-bus-routes.geojson",
            "media_type": "application/geo+json",
            "coordinate_reference_system": {"authority": "EPSG", "code": 4326},
        },
        "audience": "Panda Roam transit data team",
        "decision_context": "Standardize supplied route lines for mapping and later network analysis.",
        "geographic_scope": "Nairobi metropolitan region",
        "route_properties": {"route_id_field": "route_id"},
    }


def geojson(features):
    return json.dumps({"type": "FeatureCollection", "features": features}).encode()


def route(route_id="R1", geometry=None):
    return {
        "type": "Feature",
        "properties": {"route_id": route_id, "route_name": "Test route"},
        "geometry": geometry or {
            "type": "LineString",
            "coordinates": [[36.8, -1.29], [36.9, -1.30]],
        },
    }


def ingest(tmp_path, content, request=None):
    return ingest_customer_geojson(
        request or transit_request(),
        content,
        artifact_store=FileSystemArtifactStore(tmp_path),
        capabilities=CapabilityRegistry(),
    )


def test_transit_ingestion_accepts_route_lines_and_binds_transit_recipe(tmp_path):
    result = ingest(tmp_path, geojson([
        route(),
        route("R2", {
            "type": "MultiLineString",
            "coordinates": [
                [[36.81, -1.28], [36.82, -1.29]],
                [[36.82, -1.29], [36.83, -1.30]],
            ],
        }),
    ]))

    assert result["status"] == "source_ingested"
    assert result["feature_count"] == 2
    assert result["source_bounds"] == pytest.approx([36.8, -1.30, 36.9, -1.28])
    assert result["artifact"]["spatial"]["geometry_types"] == [
        "LineString", "MultiLineString"
    ]
    assert "standardize-routes.features" in result["resolved_input_bindings"]
    assert result["artifact"]["metadata"]["ingestion_validation"] == (
        "customer-transit-route-lines-v1"
    )


def test_transit_ingestion_rejects_missing_route_identifier(tmp_path):
    item = route()
    item["properties"] = {"route_name": "No stable ID"}
    with pytest.raises(CustomerSourceIngestionError, match="route identifier"):
        ingest(tmp_path, geojson([item]))


def test_transit_ingestion_rejects_point_geometry(tmp_path):
    item = route(geometry={"type": "Point", "coordinates": [36.8, -1.29]})
    with pytest.raises(CustomerSourceIngestionError, match="LineString or MultiLineString"):
        ingest(tmp_path, geojson([item]))


def test_transit_ingestion_rejects_lines_with_fewer_than_two_positions(tmp_path):
    item = route(geometry={"type": "LineString", "coordinates": [[36.8, -1.29]]})
    with pytest.raises(CustomerSourceIngestionError, match="fewer than two positions"):
        ingest(tmp_path, geojson([item]))


def test_transit_ingestion_rejects_route_coordinates_outside_nairobi(tmp_path):
    item = route(geometry={
        "type": "LineString",
        "coordinates": [[39.6, -4.0], [39.7, -4.1]],
    })
    with pytest.raises(CustomerSourceIngestionError, match="Nairobi intake envelope"):
        ingest(tmp_path, geojson([item]))
