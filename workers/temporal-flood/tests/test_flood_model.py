import numpy as np
import pytest
from affine import Affine

from flood_model import FloodConfig, classify, clean_mask, polygonize, run_model


def test_high_twi_relaxes_threshold_and_adds_detection():
    radar = np.array([[-11.8, -11.8, -11.8]], dtype=float)
    cti = np.array([[0, 1.2e9, 1.2e9]], dtype=float)
    out = classify(radar, cti, config=FloodConfig(morphology_radius_pixels=0))
    assert out["fixed"].tolist() == [[False, False, False]]
    assert out["adaptive"].tolist() == [[False, True, True]]
    assert out["adaptive_threshold_db"][0, 1] == pytest.approx(-11.4)


def test_exclusions_and_invalid_pixels_are_respected():
    radar = np.full((2, 2), -20.0)
    cti = np.full((2, 2), 1.2e9)
    forest = np.array([[True, False], [False, False]])
    jrc = np.array([[0, 100], [99, 0]])
    valid = np.array([[True, True], [False, True]])
    out = classify(radar, cti, forest=forest, jrc_occurrence=jrc, valid=valid,
                   config=FloodConfig(morphology_radius_pixels=0))
    assert out["fixed"].tolist() == [[False, False], [False, True]]
    assert out["adaptive"].tolist() == [[False, False], [False, True]]
    assert out["eligible"].tolist() == [[False, False], [False, True]]


def test_worldcover_addback_is_opt_in():
    radar = np.full((1, 2), -5.0)
    cti = np.zeros((1, 2))
    wc = np.array([[True, False]])
    default = classify(radar, cti, worldcover_water=wc)
    enabled = classify(radar, cti, worldcover_water=wc,
                       config=FloodConfig(add_worldcover_water_bodies=True))
    assert not default["fixed"].any()
    assert enabled["fixed"].tolist() == [[True, False]]


def test_opening_removes_small_isolated_noise_and_keeps_large_patch():
    mask = np.zeros((15, 15), dtype=bool)
    mask[2:9, 2:9] = True
    mask[12, 12] = True
    cleaned = clean_mask(mask, radius_pixels=1)
    assert cleaned[12, 12] == False
    assert cleaned[5, 5] == True


def test_polygonize_uses_projected_geometry_area_and_minimum():
    mask = np.zeros((10, 10), dtype=bool)
    mask[1:4, 1:4] = True
    features = polygonize(mask, transform=Affine(10, 0, 0, 0, -10, 100), min_area_m2=500)
    assert len(features) == 1
    assert features[0]["area_m2"] == pytest.approx(900)
    assert polygonize(mask, transform=Affine(10, 0, 0, 0, -10, 100), min_area_m2=901) == []


def test_run_model_returns_separate_outputs_and_statistics():
    radar = np.full((20, 20), -20.0)
    cti = np.full((20, 20), 1.2e9)
    result = run_model(radar, cti, transform=Affine(10, 0, 0, 0, -10, 200),
                       config=FloodConfig(morphology_radius_pixels=0, min_area_m2=500))
    assert result["statistics"]["fixed_polygon_count"] == 1
    assert result["statistics"]["adaptive_polygon_count"] == 1
    assert result["statistics"]["fixed_area_m2"] == 40000
    assert result["statistics"]["area_difference_m2"] == 0


def test_rejects_misaligned_rasters():
    with pytest.raises(ValueError, match="share one grid"):
        classify(np.zeros((2, 2)), np.zeros((2, 3)))
