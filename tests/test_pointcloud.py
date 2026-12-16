"""Point cloud member tests: the payload, its validation, and what it is not.

Run: python tests/test_pointcloud.py
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kur1ous import _ensure_native  # noqa: E402
from kur1ous.pointcloud import PointCloud  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def sample() -> PointCloud:
    return PointCloud("hero_points", [[0.0, 0.0, 0.0], [1.0, 2.0, 3.0], [-0.5, 0.25, 4.0]])


def test_a_point_cloud_round_trips():
    cloud = sample()
    assert PointCloud.decode(cloud.encode()) == cloud
    assert len(cloud) == 3


def test_the_shipped_fixture_loads():
    cloud = PointCloud.load(os.path.join(FIXTURES, "hero_points.krspt"))
    assert cloud.name == "hero_points"
    assert len(cloud) == 3
    assert cloud.points[1] == [1.0, 0.0, 0.0]


def test_an_empty_cloud_is_refused():
    try:
        PointCloud("none", []).encode()
    except Exception as exc:
        assert "at least one point" in str(exc), str(exc)
    else:
        raise AssertionError("an empty point cloud was written")


def test_a_non_finite_coordinate_is_refused_with_its_index():
    try:
        PointCloud("bad", [[0.0, 0.0, 0.0], [1.0, float("nan"), 3.0]]).encode()
    except Exception as exc:
        assert "NaN" in str(exc) or "not finite" in str(exc) or "point 1" in str(exc), str(exc)
    else:
        raise AssertionError("a NaN coordinate was written")


def test_the_payload_has_points_and_no_polygons():
    payload = json.loads(_ensure_native().decode_pointcloud(sample().encode()))
    assert set(payload) == {"name", "points"}, payload.keys()
    assert len(payload["points"]) == 3
    assert "polys" not in payload, "a point cloud is not geometry"


def test_a_point_cloud_container_records_kind_0x0c():
    container = sample().encode()
    # 16-byte container header, then the 64-byte record: magic at +0, kind at +4.
    assert container[16:20] == b"KRS1"
    assert container[20] == 0x0C, "the point cloud kind"


if __name__ == "__main__":
    test_a_point_cloud_round_trips()
    test_the_shipped_fixture_loads()
    test_an_empty_cloud_is_refused()
    test_a_non_finite_coordinate_is_refused_with_its_index()
    test_the_payload_has_points_and_no_polygons()
    test_a_point_cloud_container_records_kind_0x0c()
    print("point cloud tests: ok")
