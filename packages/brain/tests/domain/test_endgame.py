"""Return time and end poses of the end of the match (TODO 7.4, ADR 0019)."""

import math

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st
from shapely import box

from dvb_brain.domain.arena import Side, Zone, ZoneKind
from dvb_brain.domain.endgame import EndgameSettings, end_poses, return_time
from dvb_brain.domain.geometry import Pose, Vec2
from dvb_brain.domain.planner import Path

SETTINGS = EndgameSettings(speed=0.5, accel=1.0, angular_speed=math.pi, tolerance=0.02, period=0.5)
SIDE = 0.5  # m, of the square end zone of these tests

coordinate = st.floats(-1.0, 3.0, allow_nan=False)
point = st.builds(Vec2, coordinate, coordinate)
heading = st.floats(-math.pi, math.pi, allow_nan=False)


def end_zone(*poses: Pose) -> Zone:
    return Zone(
        id="end",
        kinds=frozenset({ZoneKind.END}),
        owner=Side.BLUE,
        polygon=box(0.0, 0.0, SIDE, SIDE),
        height=0.0,
        tags=frozenset(),
        mirror_id="end",
        robot_poses=poses,
    )


def test_return_time_adds_the_first_rotation_to_the_path() -> None:
    path = Path((Vec2(0.0, 0.0), Vec2(1.0, 0.0), Vec2(1.0, 1.0)))

    duration = return_time(path, math.pi / 2, SETTINGS)

    # The path turns a quarter at its inner point; the robot first turns a quarter to face it
    along = path.estimated_duration(SETTINGS.speed, SETTINGS.accel, SETTINGS.angular_speed)
    assert duration == pytest.approx(along + 0.5)


def test_return_time_from_the_end_pose_is_nothing() -> None:
    assert return_time(Path((Vec2(1.0, 1.0),)), 0.3, SETTINGS) == 0.0


@given(points=st.lists(point, min_size=2, max_size=5), heading=heading)
def test_return_time_counts_the_path_and_at_most_a_half_turn_more(
    points: list[Vec2], heading: float
) -> None:
    path = Path(tuple(points))
    along = path.estimated_duration(SETTINGS.speed, SETTINGS.accel, SETTINGS.angular_speed)

    duration = return_time(path, heading, SETTINGS)

    assert along <= duration <= along + math.pi / SETTINGS.angular_speed + 1e-9


def test_end_poses_keep_the_poses_where_the_robot_fits_whole() -> None:
    # RJ E.3.c: 10 points with the footprint entirely in the zone, 5 otherwise
    middle, edge = Pose(0.25, 0.25, 0.0), Pose(0.1, 0.25, 0.0)

    assert end_poses([end_zone(middle, edge)], radius=0.2) == (middle,)


@given(
    x=st.floats(0.0, SIDE, allow_nan=False),
    y=st.floats(0.0, SIDE, allow_nan=False),
    radius=st.floats(0.01, SIDE / 2, allow_nan=False),
)
def test_an_end_pose_is_kept_when_the_disc_of_the_robot_is_in_its_zone(
    x: float, y: float, radius: float
) -> None:
    pose = Pose(x, y, 0.0)
    room = min(x, SIDE - x, y, SIDE - y)  # m, from the pose to the side of the zone
    assume(abs(room - radius) > 1e-9)  # not decided by a rounding
    fits = room > radius

    assert end_poses([end_zone(pose)], radius) == ((pose,) if fits else ())
