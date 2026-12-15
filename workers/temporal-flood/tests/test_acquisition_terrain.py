import numpy as np
from acquisition import Scene, linear_power_to_db, temporal_composite
from terrain import d8_flow_accumulation, priority_flood_fill, terrain_wetness_index


def test_priority_flood_fills_interior_pit():
    dem = np.array([[5, 5, 5, 5, 5], [5, 4, 4, 4, 5],
                    [5, 4, 0, 4, 5], [5, 4, 4, 4, 5], [5, 5, 5, 5, 5]], dtype=float)
    filled = priority_flood_fill(dem)
    assert np.isclose(filled[2, 2], 5)
    assert np.allclose(filled[1:4, 1:4], 5)


def test_flow_accumulation_routes_contributing_cells():
    dem = np.array([[9, 8, 7], [8, 7, 6], [7, 6, 5]], dtype=float)
    acc = d8_flow_accumulation(dem, 30)
    assert np.nanmax(acc) > 1
    assert np.nanmin(acc) == 1


def test_terrain_wetness_preserves_nodata():
    dem = np.array([[9, 8, 7], [8, 7, 6], [7, 6, 5]], dtype=float)
    dem[0, 0] = np.nan
    twi = terrain_wetness_index(dem, 30)
    assert np.isnan(twi[0, 0])
    assert np.isfinite(twi[1:, 1:]).all()


def test_temporal_composite_latest_and_median(monkeypatch):
    import acquisition
    dates = []
    for i, value in enumerate((-12.0, -10.0, -14.0)):
        dates.append(Scene(str(i), __import__("datetime").datetime(2024, 1, i+1),
                           "ascending", 12, str(i), "vh"))
    values = iter([np.ma.array([[v]], mask=[[False]]) for v in (-12., -10., -14.)])
    monkeypatch.setattr(acquisition, "read_asset_on_grid",
                        lambda *a, **k: next(values))
    median, count = temporal_composite(dates, crs="EPSG:32737", transform=None,
                                       width=1, height=1, mode="median")
    assert median[0, 0] == -12
    assert count[0, 0] == 3


def test_linear_rtc_backscatter_is_converted_to_db():
    values = np.ma.array([[1.0, 0.1, 0.01, 0.0]], mask=[[False, False, False, False]])
    db = linear_power_to_db(values)
    assert np.isclose(db[0, 0], 0)
    assert np.isclose(db[0, 1], -10)
    assert np.isclose(db[0, 2], -20)
    assert np.ma.getmaskarray(db)[0, 3]
