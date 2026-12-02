"""Safety zone of the avoidance (architecture, section 8.4; TODO 6.1; ADR 0015).

The robot only drives straight lines and turns on the spot (section 7.1). In a straight line, the
lidar tracks are watched in a rectangle ahead, in the direction the robot moves, as long as the
robot needs to stand still; during a turn, in the disc it sweeps. A track in the zone stops the
robot; still or turning, the robot may start a straight line before the next scan, so the
zone also covers its worst-case stopping distance from rest, along its heading. Further ahead, a
lookahead of fixed length slows it down, by steps that do not depend on
its speed, so that slowing down never lifts the step it caused. Near an element in place or one
of our constructions, the zone is shortened and the speed reduced, never removed.
"""

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from shapely import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry

from dvb_brain.domain.arena import Arena
from dvb_brain.domain.geometry import Pose, Vec2
from dvb_brain.domain.navmap import disc, dynamic_obstacles, elements_in_place
from dvb_brain.domain.world import Track, WorldSnapshot


@dataclass(frozen=True, slots=True)
class AvoidanceSettings:
    """Settings of the avoidance, in SI (config/robot.json)."""

    # s, from the lidar scan to the stop sent, plus the age of the motion status (ADR 0015)
    reaction_time: float
    decel: float  # m/s², MAX_ACCEL of the motor board: stop(SMOOTH) brakes at it (ADR 0010)
    margin: float  # m, added to the length of the zone and to each of its sides
    reduced_margin: float  # m, the margin near an element in place or one of our constructions
    reduced_speed: float  # m/s, the speed cap there
    lookahead: float  # m, ahead of the front of the robot: an opponent there slows it down
    slowdown_speed: float  # m/s, the speed cap with an opponent in the lookahead
    mask_margin: float  # m, a track centred this close to one of our constructions is ignored
    wait: float  # s, how long the navigator waits for an opponent to clear the way (6.3)
    max_stops: int  # stops by an opponent in one go_to after which the navigator gives up (6.3)


@dataclass(frozen=True, slots=True)
class AvoidanceDecision:
    stop: tuple[Track, ...]  # the tracks in the safety zone: the robot must stop
    speed_cap: float | None  # m/s, None: the speed of the move; always None during a turn
    translating: bool  # a straight line: the steps of speed apply; a turn: they do not


def stopping_distance(v: float, decel: float, reaction_time: float) -> float:
    """Return the distance covered at speed v during the reaction time, then braking at decel."""
    speed = abs(v)
    return speed * reaction_time + speed * speed / (2.0 * decel)


def translating(v: float, omega: float, radius: float) -> bool:
    """Tell whether the robot drives a straight line rather than turning on the spot."""
    return abs(v) > abs(omega) * radius


def safety_zone(
    pose: Pose, v: float, omega: float, radius: float, margin: float, settings: AvoidanceSettings
) -> BaseGeometry:
    """Return the zone where a track stops the robot.

    In a straight line, a rectangle from the robot axis, ahead in the direction of v, as long as
    the front of the robot needs to stand still, plus the margin; as wide as the robot plus the
    margin on each side. The robot may still be accelerating: the stopping distance is that of
    the speed it can reach at the end of the reaction time (ADR 0015). During a turn on the spot,
    or still, the disc the robot sweeps, plus the margin; the status shows v = 0 when a straight
    line starts, forward or backwards, so the zone also goes as far as the worst-case stopping
    distance from rest, both ways along the heading.
    """
    length = radius + _worst_stop(abs(v), settings) + margin
    if translating(v, omega, radius):
        return _ahead(pose, v, 0.0, length, radius + margin)
    start = _ahead(pose, 0.0, -length, length, radius + margin)
    return disc(pose.position, radius + margin).union(start)


def _worst_stop(speed: float, settings: AvoidanceSettings) -> float:
    """Return the stopping distance at the speed the robot may reach within the reaction time."""
    worst = speed + settings.decel * settings.reaction_time
    return stopping_distance(worst, settings.decel, settings.reaction_time)


def lookahead_zone(pose: Pose, v: float, radius: float, settings: AvoidanceSettings) -> Polygon:
    """Return the band the robot will sweep ahead of its front, over a fixed length."""
    return _ahead(pose, v, radius, radius + settings.lookahead, radius)


def unmasked(
    tracks: Iterable[Track], constructions: Sequence[BaseGeometry], mask_margin: float
) -> tuple[Track, ...]:
    """Drop the tracks centred within mask_margin of one of our constructions (section 8.4).

    An opponent is much larger than the margin: near a construction, its centre stays out of it.
    """
    return tuple(
        track
        for track in tracks
        if all(shape.distance(_point(track.center)) > mask_margin for shape in constructions)
    )


def known_footprints(arena: Arena, world: WorldSnapshot) -> tuple[Polygon, ...]:
    """Return the footprints of the elements still in place and of our constructions."""
    elements = (arena.elements[element_id].footprint() for element_id in elements_in_place(world))
    constructions = (c.value.footprint for c in world.our_constructions.values())
    return (*elements, *constructions)


def decide(
    pose: Pose,
    v: float,
    omega: float,
    tracks: Iterable[Track],
    known: Sequence[BaseGeometry],
    constructions: Sequence[BaseGeometry],
    radius: float,
    settings: AvoidanceSettings,
) -> AvoidanceDecision:
    """Decide from one scan whether the robot stops, and which speed step applies.

    known are the elements in place and our constructions (known_footprints): one of them near
    the robot shortens the zone and reduces the speed. constructions mask the tracks on them.
    """
    visible = unmasked(tracks, constructions, settings.mask_margin)
    straight = translating(v, omega, radius)
    near = (
        lookahead_zone(pose, v, radius, settings)
        if straight
        else disc(pose.position, radius + settings.margin)
    )
    reduced = any(near.intersects(shape) for shape in known)
    margin = settings.reduced_margin if reduced else settings.margin
    stop = _touching(safety_zone(pose, v, omega, radius, margin, settings), visible)
    if not straight:
        return AvoidanceDecision(stop, None, translating=False)
    caps = [settings.reduced_speed] if reduced else []
    if _touching(near, visible):
        caps.append(settings.slowdown_speed)
    return AvoidanceDecision(stop, min(caps, default=None), translating=True)


def way_blocked(start: Vec2, goal: Vec2, opponents: Iterable[Track], clearance: float) -> bool:
    """Tell whether the straight line from start to goal touches an opponent inflated by clearance.

    With start == goal, whether the robot itself is within clearance of an opponent.
    """
    way = _point(start) if start == goal else LineString([(start.x, start.y), (goal.x, goal.y)])
    return dynamic_obstacles(clearance, opponents, ()).intersects(way)


def _ahead(pose: Pose, v: float, start: float, end: float, half_width: float) -> Polygon:
    """Return the rectangle from start to end ahead of the robot in the direction of v."""
    heading = pose.theta if v >= 0.0 else pose.theta + math.pi
    frame = Pose(pose.x, pose.y, heading)
    corners = (
        Vec2(start, -half_width),
        Vec2(end, -half_width),
        Vec2(end, half_width),
        Vec2(start, half_width),
    )
    return Polygon([(p.x, p.y) for p in map(frame.to_world, corners)])


def _touching(zone: BaseGeometry, tracks: Iterable[Track]) -> tuple[Track, ...]:
    """Return the tracks whose disc touches the zone."""
    return tuple(track for track in tracks if zone.distance(_point(track.center)) <= track.radius)


def _point(p: Vec2) -> Point:
    return Point(p.x, p.y)
