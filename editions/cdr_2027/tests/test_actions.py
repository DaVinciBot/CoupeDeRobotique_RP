"""2027 actions on the fake motor and actuator boards (TODO 7.1, ADR 0017).

The sequences are plausible ones until the mechanics are known (TODO 14): the tests check what
an action tells the world, and when it fails, more than the order of its commands.
"""

import asyncio
import json
import math
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

import pytest
from editions.cdr_2027.actions import ActionType, parse_actions, put_down_pose

from dvb_brain.adapters.fake.actuators import FakeActuators
from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.adapters.fake.motion import FakeMotion
from dvb_brain.app.config import RobotConfig
from dvb_brain.app.edition import Edition
from dvb_brain.app.files import load_file
from dvb_brain.domain.actions import ActionOutcome, ActionResult
from dvb_brain.domain.decoding import SchemaError
from dvb_brain.domain.geometry import Pose
from dvb_brain.domain.match_constants import parse_match_constants
from dvb_brain.domain.motion import MoveCommand, MoveKind
from dvb_brain.domain.strategy_model import Action
from dvb_brain.domain.world import ElementState, Source, WorldModel
from dvb_brain.services.actions import ActionContext, ActionRegistry

EDITION = Path(__file__).parents[1]
SETTINGS = load_file(EDITION / "actions.json", parse_actions)
MATCH_CONFIG = EDITION.parents[1] / "config" / "match.json"
QUARRY_STONE = "stone_front_4_1"
START_X = 1.5  # m, of the start pose of conftest.py
FRONT_X = START_X + SETTINGS.approach + SETTINGS.hold  # m, where a held element goes down


def action(type_name: str, element_id: str | None = None) -> Action:
    return Action(type_name, 1.0, actuator_id=None, element_id=element_id, score_delta=0)


def stack(edition: Edition, stone_id: str) -> set[str]:
    """The stones of the quarry of stone_id: they share its pose (ADR 0004)."""
    pose = edition.arena.elements[stone_id].pose
    return {i for i, e in edition.arena.elements.items() if e.kind == "stone" and e.pose == pose}


def mark(world: WorldModel, ids: set[str], *, carried: bool) -> None:
    state = ElementState(
        present=False, taken=True, placed_at=None, carried_by_us=carried, confidence=1.0
    )
    for element_id in ids:
        world.mark_element(element_id, state, 0.0, Source.STRATEGY)


async def run(clock: FakeClock, result: Awaitable[ActionResult]) -> ActionResult:
    task = asyncio.ensure_future(result)
    await clock.advance(20.0)
    return task.result()


async def advance_until(clock: FakeClock, condition: Callable[[], bool]) -> None:
    for _ in range(400):
        if condition():
            return
        await clock.advance(0.05)
    raise AssertionError("the condition never came true")


def straight(distance: float) -> MoveCommand:
    return MoveCommand(MoveKind.STRAIGHT, distance=distance, max_speed=SETTINGS.approach_speed)


def test_the_edition_registers_its_seven_types(registry: ActionRegistry) -> None:
    assert registry.types() == {"wait", "noop", *ActionType}


# pick_stones


@pytest.mark.asyncio
async def test_pick_stones_takes_the_stones_still_in_the_quarry(
    clock: FakeClock,
    fake_motion: FakeMotion,
    actuators: FakeActuators,
    world: WorldModel,
    ctx: ActionContext,
    registry: ActionRegistry,
    edition: Edition,
) -> None:
    stones = stack(edition, QUARRY_STONE)
    taken_by_the_opponent = {max(stones)}
    mark(world, taken_by_the_opponent, carried=False)

    result = await run(clock, registry.get("pick_stones")(ctx, action("pick_stones", QUARRY_STONE)))

    assert result == ActionResult.done()
    assert world.snapshot(clock.now()).carrying == stones - taken_by_the_opponent
    assert fake_motion.moves == [straight(SETTINGS.approach), straight(-SETTINGS.approach)]
    assert actuators.state("gripper").position_name == "closed"
    assert actuators.state("lift").position_name == "carry"


@pytest.mark.asyncio
async def test_pick_stones_skips_an_empty_quarry(
    clock: FakeClock,
    fake_motion: FakeMotion,
    world: WorldModel,
    ctx: ActionContext,
    registry: ActionRegistry,
    edition: Edition,
) -> None:
    mark(world, stack(edition, QUARRY_STONE), carried=False)

    result = await run(clock, registry.get("pick_stones")(ctx, action("pick_stones", QUARRY_STONE)))

    assert result.outcome is ActionOutcome.SKIPPED
    assert fake_motion.moves == []


@pytest.mark.asyncio
async def test_pick_stones_skips_while_the_gripper_holds_something(
    clock: FakeClock,
    fake_motion: FakeMotion,
    world: WorldModel,
    ctx: ActionContext,
    registry: ActionRegistry,
) -> None:
    mark(world, {"blue_grail"}, carried=True)

    result = await run(clock, registry.get("pick_stones")(ctx, action("pick_stones", QUARRY_STONE)))

    assert result.outcome is ActionOutcome.SKIPPED
    assert fake_motion.moves == []


@pytest.mark.asyncio
async def test_a_blocked_actuator_fails_the_action(
    clock: FakeClock,
    fake_motion: FakeMotion,
    blocked_actuators: FakeActuators,
    world: WorldModel,
    ctx: ActionContext,
    registry: ActionRegistry,
) -> None:
    blocked = replace(ctx, actuators=blocked_actuators)

    result = await run(
        clock, registry.get("pick_stones")(blocked, action("pick_stones", QUARRY_STONE))
    )

    assert result.outcome is ActionOutcome.FAILED
    assert "blocked" in result.reason
    assert world.snapshot(clock.now()).carrying == frozenset()
    assert fake_motion.moves == []


@pytest.mark.asyncio
async def test_a_missed_approach_fails_the_action(
    clock: FakeClock,
    fake_motion: FakeMotion,
    world: WorldModel,
    ctx: ActionContext,
    registry: ActionRegistry,
) -> None:
    fake_motion.block_after(SETTINGS.approach / 2)

    result = await run(clock, registry.get("pick_stones")(ctx, action("pick_stones", QUARRY_STONE)))

    assert result.outcome is ActionOutcome.FAILED
    assert world.snapshot(clock.now()).carrying == frozenset()


# raise_grail


@pytest.mark.asyncio
async def test_the_grail_is_told_carried_before_the_gripper_closes(
    clock: FakeClock,
    actuators: FakeActuators,
    world: WorldModel,
    ctx: ActionContext,
    registry: ActionRegistry,
) -> None:
    # Held or not, the robot must keep it in the castle (RJ E.2.b): even if the step ends now
    task = asyncio.ensure_future(registry.get("raise_grail")(ctx, action("raise_grail")))
    await advance_until(clock, lambda: ("gripper", "closed") in actuators.commands)

    task.cancel()
    with suppress(asyncio.CancelledError):
        await task

    assert world.snapshot(clock.now()).carrying == {"blue_grail"}


@pytest.mark.asyncio
async def test_the_grail_is_told_put_down_when_cancelled_while_the_gripper_opens(
    clock: FakeClock,
    actuators: FakeActuators,
    world: WorldModel,
    ctx: ActionContext,
    registry: ActionRegistry,
) -> None:
    # Cancelled, the gripper goes on opening (ActuatorPort.command): even if the step ends now
    mark(world, {"blue_grail"}, carried=True)
    task = asyncio.ensure_future(registry.get("raise_grail")(ctx, action("raise_grail")))
    await advance_until(clock, lambda: ("gripper", "open") in actuators.commands)

    task.cancel()
    with suppress(asyncio.CancelledError):
        await task

    snapshot = world.snapshot(clock.now())
    assert snapshot.carrying == set() and len(snapshot.our_constructions) == 1


@pytest.mark.asyncio
async def test_raise_grail_takes_our_grail_then_puts_it_up_in_front(
    clock: FakeClock,
    actuators: FakeActuators,
    world: WorldModel,
    ctx: ActionContext,
    registry: ActionRegistry,
) -> None:
    raise_grail = registry.get("raise_grail")

    taken = await run(clock, raise_grail(ctx, action("raise_grail")))
    assert taken == ActionResult.done()
    assert world.snapshot(clock.now()).carrying == {"blue_grail"}

    put_up = await run(clock, raise_grail(ctx, action("raise_grail")))

    assert put_up == ActionResult.done()
    snapshot = world.snapshot(clock.now())
    grail = snapshot.element("blue_grail").value
    assert not grail.carried_by_us and grail.placed_at is not None
    assert grail.placed_at.x == pytest.approx(FRONT_X, abs=1e-3)
    assert len(snapshot.our_constructions) == 1  # an obstacle now (ADR 0013)
    assert actuators.commands[-2:] == [("lift", "high"), ("gripper", "open")]


@pytest.mark.asyncio
async def test_raise_grail_skips_when_our_grail_is_not_in_its_place(
    clock: FakeClock, world: WorldModel, ctx: ActionContext, registry: ActionRegistry
) -> None:
    mark(world, {"blue_grail"}, carried=False)

    result = await run(clock, registry.get("raise_grail")(ctx, action("raise_grail")))

    assert result.outcome is ActionOutcome.SKIPPED


# Constructions and storage


@pytest.mark.parametrize(
    ("type_name", "placed", "footprints"),
    [
        ("build_wall", 3, [0.32 * 0.11]),  # 3 stones lying down (RJ E.1.b)
        # 1 stone standing up; the gripper opens on all 3, the 2 others lie in front (TODO 14)
        ("build_tower", 3, [0.11 * 0.11, 0.32 * 0.11]),
        ("build_gate", 3, [0.11 * 0.11, 0.11 * 0.11]),  # the 2 pillars: under the top, a way
        ("store_stones", 3, [0.32 * 0.11]),
    ],
)
@pytest.mark.asyncio
async def test_a_construction_puts_its_stones_down_in_front(
    clock: FakeClock,
    fake_motion: FakeMotion,
    world: WorldModel,
    ctx: ActionContext,
    registry: ActionRegistry,
    edition: Edition,
    type_name: str,
    placed: int,
    footprints: list[float],
) -> None:
    stones = stack(edition, QUARRY_STONE)
    mark(world, stones, carried=True)

    result = await run(clock, registry.get(type_name)(ctx, action(type_name)))

    assert result == ActionResult.done()
    snapshot = world.snapshot(clock.now())
    down = {i for i in stones if snapshot.element(i).value.placed_at is not None}
    assert len(down) == placed
    assert snapshot.carrying == stones - down
    for i in down:
        placed_at = snapshot.element(i).value.placed_at
        assert placed_at is not None and placed_at.x == pytest.approx(FRONT_X, abs=1e-3)
    areas = sorted(c.value.footprint.area for c in snapshot.our_constructions.values())
    assert areas == pytest.approx(sorted(footprints))
    assert fake_motion.moves == [straight(SETTINGS.approach), straight(-SETTINGS.approach)]


@pytest.mark.parametrize(
    ("type_name", "held", "position"),
    [
        ("pick_stones", False, "closed"),
        ("build_wall", True, "open"),
        ("store_stones", True, "open"),
    ],
)
@pytest.mark.asyncio
async def test_the_stones_are_told_when_cancelled_while_the_gripper_moves(
    clock: FakeClock,
    actuators: FakeActuators,
    world: WorldModel,
    ctx: ActionContext,
    registry: ActionRegistry,
    edition: Edition,
    type_name: str,
    held: bool,
    position: str,
) -> None:
    # Cancelled, the gripper goes on moving (ActuatorPort.command): even if the step ends now
    stones = stack(edition, QUARRY_STONE)
    if held:
        mark(world, stones, carried=True)
    task = asyncio.ensure_future(registry.get(type_name)(ctx, action(type_name, QUARRY_STONE)))
    await advance_until(clock, lambda: ("gripper", position) in actuators.commands)

    task.cancel()
    with suppress(asyncio.CancelledError):
        await task

    assert world.snapshot(clock.now()).carrying == (set() if held else stones)


@pytest.mark.parametrize("type_name", ["build_wall", "build_tower", "build_gate"])
@pytest.mark.asyncio
async def test_a_construction_needs_its_stones(
    clock: FakeClock,
    fake_motion: FakeMotion,
    world: WorldModel,
    ctx: ActionContext,
    registry: ActionRegistry,
    type_name: str,
) -> None:
    mark(world, {"blue_grail"}, carried=True)

    result = await run(clock, registry.get(type_name)(ctx, action(type_name)))

    assert result.outcome is ActionOutcome.FAILED
    assert fake_motion.moves == []


@pytest.mark.asyncio
async def test_store_stones_skips_without_stones(
    clock: FakeClock, fake_motion: FakeMotion, ctx: ActionContext, registry: ActionRegistry
) -> None:
    result = await run(clock, registry.get("store_stones")(ctx, action("store_stones")))

    assert result.outcome is ActionOutcome.SKIPPED
    assert fake_motion.moves == []


# shoot_balls


@pytest.mark.asyncio
async def test_shoot_balls_arms_and_fires_each_ball(
    clock: FakeClock,
    fake_motion: FakeMotion,
    actuators: FakeActuators,
    ctx: ActionContext,
    registry: ActionRegistry,
) -> None:
    result = await run(clock, registry.get("shoot_balls")(ctx, action("shoot_balls")))

    assert result == ActionResult.done()
    assert actuators.commands == [("launcher", "armed"), ("launcher", "fire")] * SETTINGS.shots
    assert fake_motion.moves == []


# Settings


def test_backing_off_stays_within_the_reverse_limits(robot: RobotConfig) -> None:
    # Backwards, the lidar sees nothing (ADR 0014): straight() would refuse the move
    assert SETTINGS.approach <= robot.navigation.reverse_max_distance
    assert SETTINGS.approach_speed <= robot.navigation.reverse_max_speed


@pytest.mark.parametrize("element_id", [QUARRY_STONE, "blue_grail"])
def test_a_held_element_stays_within_the_radius_of_the_robot(
    edition: Edition, robot: RobotConfig, element_id: str
) -> None:
    # The radius counts the carried elements (RobotGeometry): the planner keeps them off the
    # obstacles, and the carried Grail in the castle (ADR 0018)
    held = put_down_pose(Pose(0.0, 0.0, 0.0), SETTINGS.hold)
    footprint = replace(edition.arena.elements[element_id], pose=held).footprint()
    assert max(math.hypot(x, y) for x, y in footprint.exterior.coords) <= robot.geometry.radius


@pytest.mark.parametrize("element_id", [QUARRY_STONE, "blue_grail"])
def test_the_approach_reaches_an_element_from_out_of_its_grown_obstacle(
    edition: Edition, robot: RobotConfig, element_id: str
) -> None:
    # A step goes to a pose out of the grown obstacle, facing the long side of the element;
    # the action ends with the approach (ADR 0013)
    size = edition.arena.elements[element_id].size
    clearance = robot.geometry.radius + robot.navigation.margin
    assert SETTINGS.approach + SETTINGS.hold >= clearance + min(size.length, size.width) / 2


def test_the_carried_stones_stay_under_the_height_limit(edition: Edition) -> None:
    # RG F.3 counts the manipulated elements: a quarry of 3 stones, out of the castle
    max_height = load_file(MATCH_CONFIG, parse_match_constants).max_height
    stone = edition.arena.elements[QUARRY_STONE]
    assert SETTINGS.carry_lift + 3 * stone.size.height <= max_height


def test_a_provisional_value_must_be_a_setting() -> None:
    content = json.loads((EDITION / "actions.json").read_bytes())
    content["provisional"] = ["shot"]

    with pytest.raises(SchemaError, match=r"provisional\[0\].*'shot'"):
        parse_actions(json.dumps(content).encode())
