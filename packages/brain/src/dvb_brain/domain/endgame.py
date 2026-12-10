"""Return time and end poses of the end of the match (TODO 7.4, ADR 0019)."""

from collections.abc import Iterable
from dataclasses import dataclass

from shapely import Point

from dvb_brain.domain.arena import Zone
from dvb_brain.domain.geometry import Pose, angle_diff
from dvb_brain.domain.planner import Path


@dataclass(frozen=True, slots=True)
class EndgameSettings:
    speed: float  # m/s, of the return, and of its estimate
    accel: float  # m/s², the MAX_ACCEL setting of the motor board (ADR 0010)
    angular_speed: float  # rad/s, for the estimate of the turns
    tolerance: float  # m, of the end pose
    period: float  # s, between two estimates


def return_time(path: Path, heading: float, settings: EndgameSettings) -> float:
    """Time to run path from heading, in s: the turn to its first line included (ADR 0013)."""
    duration = path.estimated_duration(settings.speed, settings.accel, settings.angular_speed)
    if len(path.points) > 1:
        first_line = (path.points[1] - path.points[0]).angle()
        duration += abs(angle_diff(first_line, heading)) / settings.angular_speed
    return duration


def end_poses(zones: Iterable[Zone], radius: float) -> tuple[Pose, ...]:
    """Return the poses of the zones where a disc of radius stays whole in its zone.

    radius is the one of the robot plus the tolerance of the end pose: arrived anywhere within
    it, the robot is entirely in the zone (RJ E.3.c), in the order of the zones and their poses.
    """
    return tuple(
        pose
        for zone in zones
        for pose in zone.robot_poses
        if zone.polygon.covers(point := Point(pose.x, pose.y))
        and zone.polygon.boundary.distance(point) >= radius
    )
