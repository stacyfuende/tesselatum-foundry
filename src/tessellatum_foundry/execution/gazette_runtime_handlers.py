"""Composed allowlist of concrete Gazette worker stages."""
from __future__ import annotations

from typing import Any

from tessellatum_foundry.execution.gazette_place_acquisition import (
    create_gazette_place_acquisition_handler,
)
from tessellatum_foundry.execution.gazette_source_acquisition import (
    create_gazette_source_acquisition_handler,
)
from tessellatum_foundry.execution.gazette_stage_handlers import (
    create_gazette_core_stage_handlers,
)
from tessellatum_foundry.execution.gazette_reconstruction_stage import (
    create_gazette_reconstruction_handler,
)
from tessellatum_foundry.execution.gazette_validation_stage import (
    create_gazette_validation_handler,
)
from tessellatum_foundry.execution.gazette_report_stage import (
    create_gazette_report_handler,
)


def create_gazette_stage_handlers(
    *,
    overpass_transport: Any | None = None,
    overpass_endpoint: str = "https://overpass-api.de/api/interpreter",
    overpass_timeout: float = 30.0,
    geocoder_transport: Any | None = None,
    nominatim_endpoint: str = "https://nominatim.openstreetmap.org/search",
    geocoder_sleep: Any | None = None,
) -> dict[str, Any]:
    """Return core stages plus route-scoped ORS/Overpass acquisition.

    The caller separately injects a configured NetworkRouteWorker into
    create_tenant_scoped_gazette_stage_executor. The transport is injectable so
    automated tests do not contact public Overpass infrastructure.
    """
    return {
        **create_gazette_core_stage_handlers(),
        "place_gazetteer_acquisition": create_gazette_place_acquisition_handler(
            overpass_transport=overpass_transport,
            overpass_endpoint=overpass_endpoint,
            overpass_timeout=overpass_timeout,
            geocoder_transport=geocoder_transport,
            nominatim_endpoint=nominatim_endpoint,
            geocoder_sleep=geocoder_sleep,
        ),
        "source_acquisition": create_gazette_source_acquisition_handler(
            overpass_transport=overpass_transport,
            overpass_endpoint=overpass_endpoint,
            overpass_timeout=overpass_timeout,
        ),
        "reconstruction": create_gazette_reconstruction_handler(),
        "validation": create_gazette_validation_handler(),
        "report": create_gazette_report_handler(),
    }
