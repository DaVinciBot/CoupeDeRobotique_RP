"""Safety zone of the avoidance (TODO 6.1, architecture 8.4, ADR 0015)."""

import math

import pytest
from shapely import Point, box

from dvb_brain.domain.geometry import Pose, Vec2
from dvb_brain.domain.safety_zone import (
    AvoidanceDecision,
    AvoidanceSettings,
    decide,
    lookahead_zone,
    safety_zone,
    stopping_distance,
    way_blocked,
)
from dvb_brain.domain.world import Track

RADIUS = 0.15
SETTINGS = AvoidanceSettings(
    reaction_time=0.18,
    decel=1.0,
    margin=0.03,
    reduced_margin=0.01,
    reduced_speed=0.2,
    lookahead=0.5,
    slowdown_speed=0.3,
    mask_margin=0.03,
    wait=1.5,
    max_stops=3,
)
POSE = Pose(1.0, 1.0, 0.0)
MM = 0.001


def track(x: float, y: float, radius: float = 0.1) -> Track:
    return Track(id=1, center=Vec2(x, y), radius=radius, velocity=Vec2(0.0, 0.0), confirmed=True)


def zone_length(v: float, margin: float = SETTINGS.margin) -> float:
    """From the robot axis to the end of the zone, in the worst case of ADR 0015."""
    worst = abs(v) + SETTINGS.decel * SETTINGS.reaction_time
    return RADIUS + stopping_distance(worst, SETTINGS.decel, SETTINGS.reaction_time) + margin


# stopping_distance


@pytest.mark.parametrize(("v", "expected"), [(0.3, 0.085), (0.5, 0.19), (-0.5, 0.19)])
def test_stopping_distance_matches_the_architecture(v: float, expected: float) -> None:
    # 8.4: about 85 mm at 0.3 m/s and 190 mm at 0.5 m/s, before the margin, with 1 m/s²
    assert stopping_distance(v, 1.0, 0.13) == pytest.approx(expected, abs=2 * MM)


# safety_zone


def test_the_zone_goes_ahead_to_the_worst_case_stopping_distance() -> None:
    zone = safety_zone(POSE, 0.5, 0.0, RADIUS, SETTINGS.margin, SETTINGS)

    min_x, min_y, max_x, max_y = zone.bounds
    assert (min_x, max_x) == pytest.approx((1.0, 1.0 + zone_length(0.5)))
    assert (min_y, max_y) == pytest.approx((1.0 - RADIUS - 0.03, 1.0 + RADIUS + 0.03))


def test_the_zone_is_behind_a_robot_that_backs_up() -> None:
    zone = safety_zone(POSE, -0.2, 0.0, RADIUS, SETTINGS.margin, SETTINGS)

    min_x, _, max_x, _ = zone.bounds
    assert (min_x, max_x) == pytest.approx((1.0 - zone_length(-0.2), 1.0))


def test_the_zone_follows_the_heading() -> None:
    zone = safety_zone(Pose(1.0, 1.0, math.pi / 2), 0.5, 0.0, RADIUS, SETTINGS.margin, SETTINGS)

    _, min_y, _, max_y = zone.bounds
    assert (min_y, max_y) == pytest.approx((1.0, 1.0 + zone_length(0.5)))


def test_the_zone_is_a_disc_around_a_robot_that_turns_on_the_spot() -> None:
    zone = safety_zone(POSE, 0.0, 2.0, RADIUS, SETTINGS.margin, SETTINGS)

    for angle in (0.0, math.pi / 3, math.pi, -2.0):
        edge = POSE.position + Vec2(math.cos(angle), math.sin(angle)) * (RADIUS + 0.03 - MM)
        assert zone.covers(Point(edge.x, edge.y))


@pytest.mark.parametrize("omega", [0.0, 2.0])
def test_a_robot_still_or_turning_may_start_a_straight_line_either_way(omega: float) -> None:
    # The status shows v = 0 when a straight line starts: the worst case of ADR 0015 still holds
    zone = safety_zone(Pose(1.0, 1.0, math.pi / 2), 0.0, omega, RADIUS, SETTINGS.margin, SETTINGS)

    _, min_y, _, max_y = zone.bounds
    assert (min_y, max_y) == pytest.approx((1.0 - zone_length(0.0), 1.0 + zone_length(0.0)))
    assert not zone.covers(Point(1.0 + RADIUS + 0.03 + 0.02, 1.0))  # sideways, the disc only


# decide: stop


def test_an_opponent_just_in_the_zone_stops_the_robot_and_one_just_out_does_not() -> None:
    end = 1.0 + zone_length(0.5)
    just_in = track(end + 0.1 - MM, 1.0)
    just_out = track(end + 0.1 + MM, 1.0)

    assert decide(POSE, 0.5, 0.0, (just_in,), (), (), RADIUS, SETTINGS).stop == (just_in,)
    assert decide(POSE, 0.5, 0.0, (just_out,), (), (), RADIUS, SETTINGS).stop == ()


def test_an_opponent_just_ahead_stops_a_robot_about_to_start() -> None:
    end = 1.0 + zone_length(0.0)
    just_in = track(end + 0.1 - MM, 1.0)
    just_out = track(end + 0.1 + MM, 1.0)

    assert decide(POSE, 0.0, 0.0, (just_in,), (), (), RADIUS, SETTINGS).stop == (just_in,)
    assert decide(POSE, 0.0, 0.0, (just_out,), (), (), RADIUS, SETTINGS).stop == ()


def test_an_opponent_behind_does_not_stop_a_robot_that_goes_forward() -> None:
    behind = track(1.0 - RADIUS - 0.1 - 0.05, 1.0)

    assert decide(POSE, 0.5, 0.0, (behind,), (), (), RADIUS, SETTINGS).stop == ()
    assert decide(POSE, -0.2, 0.0, (behind,), (), (), RADIUS, SETTINGS).stop == (behind,)


def test_a_track_on_our_construction_is_masked_but_not_an_opponent_beside_it() -> None:
    wall = box(1.3, 0.9, 1.4, 1.1)
    on_wall = track(1.4 + 0.03 - MM, 1.0, radius=0.03)  # centre within the mask margin
    beside = track(1.4 + 0.03 + MM, 1.0, radius=0.03)

    decision = decide(POSE, 0.5, 0.0, (on_wall, beside), (wall,), (wall,), RADIUS, SETTINGS)

    assert decision.stop == (beside,)


# decide: speed cap


def test_an_opponent_in_the_lookahead_caps_the_speed_whatever_the_speed() -> None:
    # Beyond the zone even at 0.5 m/s, within the lookahead in front of the robot
    ahead = track(1.0 + RADIUS + 0.45, 1.0, radius=0.05)

    for v in (0.2, 0.5):
        decision = decide(POSE, v, 0.0, (ahead,), (), (), RADIUS, SETTINGS)
        assert decision.stop == ()
        assert decision.speed_cap == SETTINGS.slowdown_speed


def test_an_opponent_beyond_the_lookahead_or_beside_it_leaves_the_speed() -> None:
    beyond = track(1.0 + RADIUS + 0.5 + 0.1 + MM, 1.0)
    beside = track(1.6, 1.0 + RADIUS + 0.05 + MM, radius=0.05)  # beyond the zone at 0.5 m/s

    decision = decide(POSE, 0.5, 0.0, (beyond, beside), (), (), RADIUS, SETTINGS)

    assert decision == AvoidanceDecision(stop=(), speed_cap=None, translating=True)


def test_a_known_element_ahead_shortens_the_zone_and_caps_the_speed() -> None:
    element = box(1.0 + RADIUS + 0.4, 0.95, 1.0 + RADIUS + 0.45, 1.05)
    # In the zone with the margin, out of it with the reduced margin
    between = track(1.0 + zone_length(0.5) + 0.1 - 0.01, 1.0)

    normal = decide(POSE, 0.5, 0.0, (between,), (), (), RADIUS, SETTINGS)
    reduced = decide(POSE, 0.5, 0.0, (between,), (element,), (), RADIUS, SETTINGS)

    assert normal.stop == (between,)
    assert reduced.stop == ()
    assert reduced.speed_cap == SETTINGS.reduced_speed


def test_the_zone_near_a_known_element_keeps_the_stopping_distance() -> None:
    element = box(1.0 + RADIUS + 0.1, 0.95, 1.0 + RADIUS + 0.15, 1.05)
    in_reduced = track(1.0 + zone_length(0.5, SETTINGS.reduced_margin) + 0.1 - MM, 1.0)

    decision = decide(POSE, 0.5, 0.0, (in_reduced,), (element,), (), RADIUS, SETTINGS)

    assert decision.stop == (in_reduced,)


def test_the_lowest_cap_wins() -> None:
    element = box(1.0 + RADIUS + 0.4, 1.1, 1.0 + RADIUS + 0.45, 1.2)
    ahead = track(1.0 + RADIUS + 0.45, 1.0, radius=0.05)

    decision = decide(POSE, 0.5, 0.0, (ahead,), (element,), (), RADIUS, SETTINGS)

    assert decision.speed_cap == min(SETTINGS.reduced_speed, SETTINGS.slowdown_speed)


def test_a_rotation_has_no_speed_cap() -> None:
    ahead = track(1.0 + RADIUS + 0.45, 1.0, radius=0.05)

    decision = decide(POSE, 0.0, 2.0, (ahead,), (), (), RADIUS, SETTINGS)

    assert decision == AvoidanceDecision(stop=(), speed_cap=None, translating=False)


def test_the_lookahead_starts_at_the_front_and_has_a_fixed_length() -> None:
    for v in (0.1, 0.5):
        min_x, min_y, max_x, max_y = lookahead_zone(POSE, v, RADIUS, SETTINGS).bounds
        assert (min_x, max_x) == pytest.approx((1.0 + RADIUS, 1.0 + RADIUS + 0.5))
        assert (min_y, max_y) == pytest.approx((1.0 - RADIUS, 1.0 + RADIUS))


# way_blocked


def test_the_way_is_blocked_while_an_inflated_opponent_touches_it() -> None:
    opponent = track(1.5, 1.0)

    assert way_blocked(Vec2(1.0, 1.0), Vec2(2.0, 1.0), (opponent,), 0.17)
    assert not way_blocked(Vec2(1.0, 1.4), Vec2(2.0, 1.4), (opponent,), 0.17)
    assert way_blocked(Vec2(1.5, 1.2), Vec2(1.5, 1.2), (opponent,), 0.17)  # on the spot
    assert not way_blocked(Vec2(1.0, 1.0), Vec2(2.0, 1.0), (), 0.17)


def test_a_known_element_next_to_a_robot_that_turns_shrinks_its_disc() -> None:
    element = box(1.0 + RADIUS + 0.02, 0.95, 1.0 + RADIUS + 0.05, 1.05)
    # Its edge 27 mm from the robot: within the margin (30 mm), beyond the reduced one (10 mm,
    # 23 mm at a vertex of the polygon that covers the disc)
    beside = track(1.0, 1.0 - RADIUS - 0.027 - 0.1, radius=0.1)

    normal = decide(POSE, 0.0, 2.0, (beside,), (), (), RADIUS, SETTINGS)
    reduced = decide(POSE, 0.0, 2.0, (beside,), (element,), (), RADIUS, SETTINGS)

    assert normal.stop == (beside,)
    assert reduced.stop == ()
