"""End of the match on the 2027 table: a strategy too long ends in our throne room (TODO 7.4).

Each seed draws a strategy too long for the match over legal poses of our side, an opponent
parked at a legal place that does not close our castle, and actuators that fail at times. On even
seeds, the robot carries our Grail all along, from the throne room: it plays and goes back in the
castle (RJ E.2.b). At the end of the match the robot must be still, its disc entirely in our
throne room, the actuators released (RJ E.1.b, E.2.b, E.3.c). The match manager (TODO 8.1) is
not there yet: the test plays its part.
"""

import asyncio
import logging
import math
import random
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

import pytest
from shapely import Point, Polygon
from shapely.geometry.base import BaseGeometry

from dvb_brain.adapters.fake.actuators import FakeActuators
from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.adapters.fake.motion import FakeMotion
from dvb_brain.app.config import RobotConfig
from dvb_brain.app.edition import Edition
from dvb_brain.app.files import load_file
from dvb_brain.domain.arena import Side
from dvb_brain.domain.endgame import end_poses
from dvb_brain.domain.geometry import Pose, Vec2
from dvb_brain.domain.match_clock import MatchClock
from dvb_brain.domain.match_constants import parse_match_constants
from dvb_brain.domain.navmap import NavMap
from dvb_brain.domain.planner import Path as PlannedPath
from dvb_brain.domain.planner import Planner
from dvb_brain.domain.strategy_model import Action, Move, MoveMode, Skip, Step, Strategy, Tolerance
from dvb_brain.domain.world import (
    ElementState,
    Source,
    Track,
    TrackSet,
    WorldLifetimes,
    WorldModel,
)
from dvb_brain.services.actions import ActionRegistry
from dvb_brain.services.endgame import Endgame
from dvb_brain.services.navigator import Navigator, NavResult
from dvb_brain.services.strategy_executor import StrategyExecutor

MATCH_CONFIG = Path(__file__).parents[3] / "config" / "match.json"
DURATION = load_file(MATCH_CONFIG, parse_match_constants).duration  # s, of the match
LIFETIMES = WorldLifetimes(lidar_tracks=0.3, remote=0.3, element_seen=2.0, odometry_history=2.0)
ACTUATOR_DURATIONS = {"gripper": 0.3, "lift": 0.5, "launcher": 0.2}  # s, as in conftest.py
# Provisional (TODO 9.1): stowed, the gripper takes nothing back of what it let go
STOW = {"gripper": "open", "lift": "low", "launcher": "armed"}
START = Vec2(1.5, 1.0)  # m, of the fake motor board, conftest.py
GRAIL = "blue_grail"
CARRIED = ElementState(
    present=False, taken=True, placed_at=None, carried_by_us=True, confidence=1.0
)
STEPS = 40  # of the strategy, each with a wait of 2 to 6 s: too long for the match
END_RESERVE = 3.0  # s, small, so that the estimate of the return itself is checked
OPPONENT_RADIUS = 0.2  # m
SPEED = 0.5  # m/s, of the steps
TOLERANCE = Tolerance(position=0.02, angle=0.05)


def draw(rng: random.Random, free: BaseGeometry, ok: Callable[[Vec2], bool]) -> Vec2:
    """Draw points of the table until one is in free and ok."""
    while True:
        point = Vec2(rng.uniform(0.0, 3.0), rng.uniform(0.0, 2.0))
        if free.covers(Point(point.x, point.y)) and ok(point):
            return point


def park_opponent(
    rng: random.Random,
    edition: Edition,
    world: WorldModel,
    planner: Planner,
    start: Vec2,
    home: Vec2,
    forbidden: tuple[Polygon, ...],
) -> Track:
    """An opponent where the opponent may go, our way home from the start left open."""
    theirs = NavMap.build(edition.arena, Side.YELLOW, OPPONENT_RADIUS, world.snapshot(0.0))

    def leaves_home_open(center: Vec2) -> bool:
        track = Track(1, center, OPPONENT_RADIUS, Vec2(0.0, 0.0), confirmed=False)
        return isinstance(planner.plan(start, home, [track], forbidden), PlannedPath)

    center = draw(rng, theirs.free, leaves_home_open)
    return Track(1, center, OPPONENT_RADIUS, Vec2(0.0, 0.0), confirmed=False)


def too_long_strategy(
    rng: random.Random,
    planner: Planner,
    opponent: Track,
    home: Vec2,
    forbidden: tuple[Polygon, ...],
) -> Strategy:
    """Steps to poses linked to home despite the opponent, so the robot can always go back.

    Every other step is drawn on the whole table: out of the castle, the robot carrying our
    Grail skips it (NO_PATH).
    """

    def step_point(i: int) -> Vec2:
        avoided = forbidden if i % 2 == 0 else ()

        def linked_to_home(point: Vec2) -> bool:
            return isinstance(planner.plan(home, point, [opponent], avoided), PlannedPath)

        return draw(rng, planner.navmap.free, linked_to_home)

    steps = tuple(
        Step(
            id=f"step_{i}",
            label=f"step {i}",
            move=Move(
                step_point(i),
                None,
                SPEED,
                MoveMode.FORWARD,
                TOLERANCE,
            ),
            actions=(Action("wait", rng.uniform(2.0, 6.0), None, None, score_delta=0),),
            not_before=None,
            timeout=20.0,
            on_timeout=Skip(),
        )
        for i in range(STEPS)
    )
    return Strategy("too_long", "cdr_2027", Side.BLUE, END_RESERVE, steps)


async def keep_seen(clock: FakeClock, world: WorldModel, opponent: Track) -> None:
    """Feed the parked opponent to the world, as the lidar would each scan."""
    while True:
        world.update_tracks(TrackSet(clock.now(), (opponent,)))
        await clock.sleep(0.1)


async def record(motion: FakeMotion, poses: list[Pose]) -> None:
    """Keep each pose of the robot the motor board gives."""
    while True:
        status = await motion.status().wait_next(1.0)
        if status is not None:
            poses.append(status.pose)


async def start_at(clock: FakeClock, motion: FakeMotion, pose: Pose) -> None:
    """Put the robot at pose, as the calibration does before the match (TODO 8.1)."""
    reset = asyncio.create_task(motion.reset_pose(pose))
    await clock.advance(0.1)
    await reset


@pytest.mark.asyncio
@pytest.mark.parametrize("seed", range(20))
async def test_a_strategy_too_long_ends_still_in_our_throne_room_with_nothing_held(
    seed: int,
    clock: FakeClock,
    fake_motion: FakeMotion,
    world: WorldModel,
    navigator: Navigator,
    edition: Edition,
    robot: RobotConfig,
    registry: ActionRegistry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="strategy.endgame")
    rng = random.Random(seed)
    rules = edition.rules()
    (throne_room,) = rules.end_zones(Side.BLUE)
    home = throne_room.robot_poses[0].position
    start = START
    if seed % 2 == 0:
        world.mark_element(GRAIL, CARRIED, clock.now(), Source.STRATEGY)
        start = home
        await start_at(clock, fake_motion, Pose(home.x, home.y, math.pi))
    forbidden = rules.forbidden_zones(Side.BLUE, world.snapshot(clock.now()))
    planner = Planner(
        edition.arena, Side.BLUE, robot.geometry, robot.navigation, world.snapshot(clock.now())
    )
    opponent = park_opponent(rng, edition, world, planner, start, home, forbidden)
    # The navigator grows the opponent by the margin of the avoidance zone (ADR 0015)
    grown = Track(1, opponent.center, OPPONENT_RADIUS + robot.avoidance.margin, Vec2(0, 0), False)
    strategy = too_long_strategy(rng, planner, grown, home, forbidden)
    actuators = FakeActuators(
        clock, durations=ACTUATOR_DURATIONS, sensors=(), failure_rate=0.3, seed=seed
    )
    executor = StrategyExecutor(strategy, navigator, registry, rules, world, actuators, clock)
    endgame = Endgame(
        navigator,
        actuators,
        fake_motion.status(),
        clock,
        rules,
        Side.BLUE,
        robot.geometry,
        robot.endgame,
        STOW,
        strategy.end_reserve,
    )
    t0 = clock.now()
    match = MatchClock(t0=t0, duration=DURATION, phase_starts=edition.scoring.phase_starts)
    poses: list[Pose] = []
    feed = asyncio.create_task(keep_seen(clock, world, opponent))
    recorder = asyncio.create_task(record(fake_motion, poses))
    task = asyncio.create_task(endgame.run(executor.run(match), match))
    try:
        await clock.advance(DURATION)
    finally:
        for running in (task, feed, recorder):
            running.cancel()
            with suppress(asyncio.CancelledError):
                await running

    assert "return_start reason=time" in caplog.text  # cut by the time, not ended
    assert task.result() is NavResult.ARRIVED
    status = fake_motion.status().get()
    assert status is not None
    assert status.v == pytest.approx(0.0) and status.omega == pytest.approx(0.0)
    center = Point(status.pose.x, status.pose.y)
    assert throne_room.polygon.covers(center)
    assert throne_room.polygon.boundary.distance(center) >= robot.geometry.radius
    ((released_at, final),) = actuators.releases
    assert released_at < t0 + DURATION and not final
    # With our Grail, the robot never left the castle, on its way back included (RJ E.2.b)
    assert not any(zone.covers(Point(p.x, p.y)) for p in poses for zone in forbidden)


@pytest.mark.parametrize("side", list(Side))
def test_each_end_pose_fits_whole_and_is_free_with_the_grail_in_place(
    side: Side, edition: Edition, robot: RobotConfig
) -> None:
    zones = edition.rules().end_zones(side)
    poses = tuple(pose for zone in zones for pose in zone.robot_poses)
    world = WorldModel(edition.arena.elements, LIFETIMES, now=0.0)  # every element in place
    planner = Planner(edition.arena, side, robot.geometry, robot.navigation, world.snapshot(0.0))

    assert poses
    assert end_poses(zones, robot.geometry.radius + robot.endgame.tolerance) == poses
    assert all(planner.navmap.free.covers(Point(p.x, p.y)) for p in poses)
