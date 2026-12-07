"""Guards of the 2027 rules, one test per rule, on worlds built by hand (TODO 7.2, ADR 0018).

Blue side unless a test says otherwise; points in mm on the plan of RJ G.1.
"""

import math
from pathlib import Path

import pytest
from editions.cdr_2027.actions import ActionType, parse_actions
from shapely import Point

from dvb_brain.app.edition import Edition, load_edition
from dvb_brain.app.files import load_file
from dvb_brain.domain.arena import Side
from dvb_brain.domain.geometry import Pose
from dvb_brain.domain.match_rules import MatchRules
from dvb_brain.domain.strategy_model import Action
from dvb_brain.domain.world import (
    ElementState,
    Source,
    Velocity,
    WorldLifetimes,
    WorldModel,
    WorldSnapshot,
)

LIFETIMES = WorldLifetimes(lidar_tracks=0.3, remote=0.3, element_seen=2.0, odometry_history=2.0)
ATTACK = 85.0  # s, RJ E.4.b, scoring.json
SETTINGS = load_file(Path(__file__).parents[1] / "actions.json", parse_actions)
REACH_MM = (SETTINGS.approach + SETTINGS.hold) * 1000  # ahead of the robot, where it puts down
EAST, NORTH, SOUTH = 0.0, math.pi / 2, -math.pi / 2  # headings of the robot

# A stone put at one of these points (320 x 110 mm along x) touches no other zone of the castle
COURTYARD = (2650, 600)  # in our courtyard, out of the throne room and of the ramparts
THRONE_ROOM = (2750, 1000)
OUR_WALL = (2750, 320)  # in blue_wall_front, out of the courtyard
MIDDLE = (1500, 1000)  # out of every castle and construction zone
THEIR_COURTYARD = (350, 600)
THEIR_WALL = (250, 320)  # in yellow_wall_front, out of their courtyard
BY_THE_THRONE_ROOM = (2300, 1000)  # in our courtyard: facing east, it puts down in the room


@pytest.fixture(scope="module")
def edition() -> Edition:
    return load_edition("cdr_2027")


@pytest.fixture(scope="module")
def rules(edition: Edition) -> MatchRules:
    return edition.rules()


def pose(point_mm: tuple[float, float], heading: float = EAST) -> Pose:
    return Pose(point_mm[0] / 1000, point_mm[1] / 1000, heading)


def facing(landing_mm: tuple[float, float], heading: float = NORTH) -> tuple[float, float]:
    """Where the robot heading this way puts its elements down at landing_mm.

    Facing north, a stone goes down across it: along x, as the points above assume.
    """
    x, y = landing_mm
    return (x - REACH_MM * math.cos(heading), y - REACH_MM * math.sin(heading))


def carried() -> ElementState:
    return ElementState(
        present=False, taken=True, placed_at=None, carried_by_us=True, confidence=1.0
    )


def placed(point_mm: tuple[float, float]) -> ElementState:
    return ElementState(
        present=False, taken=True, placed_at=pose(point_mm), carried_by_us=False, confidence=1.0
    )


def gone() -> ElementState:
    return ElementState(
        present=False, taken=True, placed_at=None, carried_by_us=False, confidence=1.0
    )


def world(
    edition: Edition,
    robot: tuple[float, float] | None = None,
    elements: dict[str, ElementState] | None = None,
    heading: float = EAST,
) -> WorldSnapshot:
    model = WorldModel(edition.arena.elements, LIFETIMES, now=0.0)
    if robot is not None:
        model.update_odometry(pose(robot, heading), Velocity(0.0, 0.0), 0.0)
    for element_id, state in (elements or {}).items():
        model.mark_element(element_id, state, 0.0, Source.STRATEGY)
    return model.snapshot(0.0)


def action(type_name: str, element_id: str | None = None) -> Action:
    return Action(type_name, 1.0, actuator_id=None, element_id=element_id, score_delta=0)


def stones(edition: Edition) -> list[str]:
    return [e.id for e in edition.arena.elements.values() if e.kind == "stone"]


# Grail (RJ E.2.b)


@pytest.mark.parametrize("side", [Side.BLUE, Side.YELLOW])
def test_no_forbidden_zone_while_our_grail_is_not_carried(
    edition: Edition, rules: MatchRules, side: Side
) -> None:
    assert rules.forbidden_zones(side, world(edition)) == ()


def test_the_robot_carrying_our_grail_must_stay_in_the_castle(
    edition: Edition, rules: MatchRules
) -> None:
    zones = rules.forbidden_zones(Side.BLUE, world(edition, elements={"blue_grail": carried()}))

    def forbidden(point_mm: tuple[float, float]) -> bool:
        point = Point(point_mm[0] / 1000, point_mm[1] / 1000)
        return any(zone.covers(point) for zone in zones)

    assert forbidden(MIDDLE) and forbidden(THEIR_COURTYARD)
    assert not forbidden(COURTYARD) and not forbidden(THRONE_ROOM) and not forbidden(OUR_WALL)


def test_the_forbidden_zones_follow_our_own_grail(edition: Edition, rules: MatchRules) -> None:
    assert rules.forbidden_zones(Side.YELLOW, world(edition, elements={"yellow_grail": carried()}))
    assert not rules.forbidden_zones(
        Side.YELLOW, world(edition, elements={"blue_grail": carried()})
    )


@pytest.mark.parametrize(
    ("side", "grail"), [(Side.BLUE, "yellow_grail"), (Side.YELLOW, "blue_grail")]
)
def test_the_opponent_grail_is_never_moved(
    edition: Edition, rules: MatchRules, side: Side, grail: str
) -> None:
    refusal = rules.action_refusal(
        side, action(ActionType.RAISE_GRAIL, grail), world(edition, robot=COURTYARD), 10.0
    )

    assert refusal is not None and "RJ E.2.b" in refusal


def test_our_grail_is_raised_in_our_castle(edition: Edition, rules: MatchRules) -> None:
    refusal = rules.action_refusal(
        Side.BLUE,
        action(ActionType.RAISE_GRAIL, "blue_grail"),
        world(edition, robot=THRONE_ROOM),
        10.0,
    )

    assert refusal is None


# Stones of the opponent castle (RJ E.1.b)


def test_a_stone_in_a_quarry_is_taken(edition: Edition, rules: MatchRules) -> None:
    refusal = rules.action_refusal(
        Side.BLUE, action(ActionType.PICK_STONES, "stone_front_4_1"), world(edition), 10.0
    )

    assert refusal is None


def test_a_stone_of_the_opponent_courtyard_is_left_while_a_quarry_is_not_empty(
    edition: Edition, rules: MatchRules
) -> None:
    elements = {"stone_front_1_1": placed(THEIR_COURTYARD)}

    refusal = rules.action_refusal(
        Side.BLUE,
        action(ActionType.PICK_STONES, "stone_front_1_1"),
        world(edition, elements=elements),
        10.0,
    )

    assert refusal is not None and "RJ E.1.b" in refusal


def test_a_stone_of_the_opponent_courtyard_is_taken_once_every_quarry_is_empty(
    edition: Edition, rules: MatchRules
) -> None:
    elements = dict.fromkeys(stones(edition), gone()) | {"stone_front_1_1": placed(THEIR_COURTYARD)}

    refusal = rules.action_refusal(
        Side.BLUE,
        action(ActionType.PICK_STONES, "stone_front_1_1"),
        world(edition, elements=elements),
        10.0,
    )

    assert refusal is None


def test_a_stone_of_an_opponent_construction_is_never_taken(
    edition: Edition, rules: MatchRules
) -> None:
    elements = dict.fromkeys(stones(edition), gone()) | {"stone_front_1_1": placed(THEIR_WALL)}

    refusal = rules.action_refusal(
        Side.BLUE,
        action(ActionType.PICK_STONES, "stone_front_1_1"),
        world(edition, elements=elements),
        10.0,
    )

    assert refusal is not None and "RJ E.1.b" in refusal


# Storage in our courtyard (RJ E.1.b)


def stored(edition: Edition, count: int, carrying: int = 0) -> dict[str, ElementState]:
    ids = stones(edition)
    return {i: placed(COURTYARD) for i in ids[:count]} | {
        i: carried() for i in ids[count : count + carrying]
    }


@pytest.mark.parametrize(("count", "carrying"), [(0, 3), (2, 1)])
def test_stones_are_stored_in_our_courtyard_up_to_three(
    edition: Edition, rules: MatchRules, count: int, carrying: int
) -> None:
    snapshot = world(
        edition, robot=facing(COURTYARD), elements=stored(edition, count, carrying), heading=NORTH
    )

    assert rules.action_refusal(Side.BLUE, action(ActionType.STORE_STONES), snapshot, 10.0) is None


@pytest.mark.parametrize(("count", "carrying"), [(3, 1), (2, 2)])
def test_a_fourth_stone_is_not_stored(
    edition: Edition, rules: MatchRules, count: int, carrying: int
) -> None:
    snapshot = world(
        edition, robot=facing(COURTYARD), elements=stored(edition, count, carrying), heading=NORTH
    )

    refusal = rules.action_refusal(Side.BLUE, action(ActionType.STORE_STONES), snapshot, 10.0)

    assert refusal is not None and "RJ E.1.b" in refusal


@pytest.mark.parametrize("landing", [MIDDLE, OUR_WALL, THRONE_ROOM, None])
def test_stones_are_stored_only_in_our_courtyard_out_of_the_throne_room(
    edition: Edition, rules: MatchRules, landing: tuple[float, float] | None
) -> None:
    # In the throne room, the stones would take the end pose (RJ E.3)
    robot = facing(landing) if landing is not None else None
    snapshot = world(edition, robot=robot, elements=stored(edition, 0, 1), heading=NORTH)

    assert rules.action_refusal(Side.BLUE, action(ActionType.STORE_STONES), snapshot, 10.0)


def test_stones_are_not_stored_where_they_reach_the_throne_room(
    edition: Edition, rules: MatchRules
) -> None:
    # The robot is in our courtyard, but the stones go down ahead of it, in the throne room
    snapshot = world(
        edition, robot=BY_THE_THRONE_ROOM, elements=stored(edition, 0, 1), heading=EAST
    )

    refusal = rules.action_refusal(Side.BLUE, action(ActionType.STORE_STONES), snapshot, 10.0)

    assert refusal is not None and "RJ E.1.b" in refusal


@pytest.mark.parametrize("type_name", [ActionType.STORE_STONES, ActionType.BUILD_WALL])
def test_nothing_is_put_down_a_hair_off_the_throne_room(
    edition: Edition, rules: MatchRules, type_name: str
) -> None:
    # The planner bevels the corners of the grown obstacles (ADR 0013): this stone, out of the
    # room by less than a millimetre, takes the end pose all the same
    snapshot = world(
        edition,
        robot=facing((2330.6, 1005.1), math.radians(-112)),
        elements=stored(edition, 0, 1),
        heading=math.radians(-112),
    )

    assert rules.action_refusal(Side.BLUE, action(type_name), snapshot, 10.0)


# Shots (RJ E.4.b)


def test_no_shot_before_the_attack_phase(edition: Edition, rules: MatchRules) -> None:
    refusal = rules.action_refusal(
        Side.BLUE, action(ActionType.SHOOT_BALLS), world(edition), ATTACK - 0.01
    )

    assert refusal is not None and "RJ E.4.b" in refusal


def test_shots_once_the_attack_phase_is_on(edition: Edition, rules: MatchRules) -> None:
    assert (
        rules.action_refusal(Side.BLUE, action(ActionType.SHOOT_BALLS), world(edition), ATTACK)
        is None
    )


# Elements above 350 mm (RG F.3, RJ E.1.b, E.2.b)


@pytest.mark.parametrize(
    "type_name",
    [ActionType.BUILD_WALL, ActionType.BUILD_TOWER, ActionType.BUILD_GATE, ActionType.RAISE_GRAIL],
)
def test_nothing_is_raised_out_of_the_castle_and_the_construction_zones(
    edition: Edition, rules: MatchRules, type_name: str
) -> None:
    refusal = rules.action_refusal(Side.BLUE, action(type_name), world(edition, robot=MIDDLE), 10.0)

    assert refusal is not None and "RG F.3" in refusal


@pytest.mark.parametrize("robot", [OUR_WALL, COURTYARD])
def test_elements_are_raised_in_a_construction_zone_or_our_castle(
    edition: Edition, rules: MatchRules, robot: tuple[float, float]
) -> None:
    snapshot = world(edition, robot=robot, heading=SOUTH)  # away from the throne room

    assert rules.action_refusal(Side.BLUE, action(ActionType.BUILD_GATE), snapshot, 10.0) is None


@pytest.mark.parametrize(
    "type_name",
    [ActionType.BUILD_WALL, ActionType.BUILD_TOWER, ActionType.BUILD_GATE, ActionType.RAISE_GRAIL],
)
def test_nothing_is_put_down_in_the_throne_room(
    edition: Edition, rules: MatchRules, type_name: str
) -> None:
    # It would take the end pose: the robot could not end entirely in the zone (RJ E.3.c)
    snapshot = world(
        edition, robot=BY_THE_THRONE_ROOM, elements={"blue_grail": carried()}, heading=EAST
    )

    refusal = rules.action_refusal(Side.BLUE, action(type_name), snapshot, 10.0)

    assert refusal is not None and "RJ E.3.c" in refusal


def test_our_grail_is_taken_facing_the_throne_room(edition: Edition, rules: MatchRules) -> None:
    # Taking it puts nothing down
    snapshot = world(edition, robot=BY_THE_THRONE_ROOM, heading=EAST)

    assert rules.action_refusal(Side.BLUE, action(ActionType.RAISE_GRAIL), snapshot, 10.0) is None


def test_raising_needs_the_pose_of_the_robot(edition: Edition, rules: MatchRules) -> None:
    assert rules.action_refusal(Side.BLUE, action(ActionType.BUILD_WALL), world(edition), 10.0)
