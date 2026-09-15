"""Region grid (Phase 3.2): the pure boundary math the gateway routes
with, workers hand off across, and ghost-sync scopes with."""
import pytest

from iron_front.server.region import RegionGrid


def test_single_region_grid_owns_everything():
    grid = RegionGrid(60.0, 60.0)
    assert grid.count == 1
    assert grid.region_for(0.0, 0.0) == 0
    assert grid.region_for(59.9, 59.9) == 0
    assert grid.neighbors(0) == []


def test_strips_partition_and_neighbors_are_orthogonal():
    grid = RegionGrid(60.0, 60.0, cols=3)
    assert grid.count == 3
    assert grid.region_for(10.0, 30.0) == 0
    assert grid.region_for(25.0, 30.0) == 1
    assert grid.region_for(50.0, 30.0) == 2
    assert grid.neighbors(1) == [0, 2]
    assert grid.neighbors(0) == [1]


def test_grid_2d_and_edge_clamping():
    grid = RegionGrid(100.0, 100.0, cols=2, rows=2)
    assert grid.region_for(10.0, 10.0) == 0
    assert grid.region_for(90.0, 10.0) == 1
    assert grid.region_for(10.0, 90.0) == 2
    assert grid.region_for(99.999, 99.999) == 3  # max edge belongs to someone
    assert sorted(grid.neighbors(0)) == [1, 2]


def test_bounds_are_exact_and_half_open():
    grid = RegionGrid(60.0, 40.0, cols=3)
    bounds = grid.bounds(1)
    assert (bounds.min_x, bounds.max_x) == (20.0, 40.0)
    assert bounds.contains(20.0, 7.0)
    assert not bounds.contains(40.0, 7.0)  # half-open: max edge is the next region's


def test_boundary_band_grows_outward_but_stays_on_the_map():
    grid = RegionGrid(60.0, 60.0, cols=2)
    band = grid.boundary_band(0, 5.0)  # region 0 spans x 0..30
    assert (band.min_x, band.max_x) == (0.0, 35.0)
    edge_band = grid.boundary_band(0, 500.0)
    assert edge_band.max_x == 60.0  # clamped to the map, never past it


def test_bad_grids_are_rejected():
    with pytest.raises(ValueError):
        RegionGrid(60.0, 60.0, cols=0)
    with pytest.raises(ValueError):
        RegionGrid(-1.0, 60.0)
    grid = RegionGrid(60.0, 60.0, cols=2)
    with pytest.raises(ValueError):
        grid.bounds(9)
