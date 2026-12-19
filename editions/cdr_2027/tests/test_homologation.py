"""The homologation strategy played from end to end on the fake boards (milestone B, RG I.3.b).

The strategy executor plays it under the endgame, as the match manager does (test_match.py), and a
task copies the statuses of the motor board into the world model, as TODO 9.2 will. No opponent:
the avoidance is checked in the core (ADR 0015).
"""

import asyncio
import logging
from contextlib import suppress
from pathlib import Path

import pytest
from shapely import Point

from dvb_brain.adapters.fake.actuators import FakeActuators
from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.adapters.fake.motion import FakeMotion
from dvb_brain.app.config import RobotConfig
from dvb_brain.app.edition import Edition
from dvb_brain.app.files import load_file
from dvb_brain.domain.arena import Side
from dvb_brain.domain.geometry import Pose
from dvb_brain.domain.match_clock import MatchClock
from dvb_brain.domain.match_constants import parse_match_constants
from dvb_brain.domain.strategy_model import parse_strategy
from dvb_brain.domain.world import Velocity, WorldModel
from dvb_brain.services.actions import ActionRegistry
from dvb_brain.services.endgame import Endgame
from dvb_brain.services.navigator import Navigator, NavResult
from dvb_brain.services.strategy_executor import ExecutorStatus, StrategyExecutor

EDITION = Path(__file__).parents[1]
STRATEGY = load_file(EDITION / "strategies" / "homologation.strategy.json", parse_strategy)
DURATION = load_file(EDITION.parents[1] / "config" / "match.json", parse_match_constants).duration
STOW = {"gripper": "open", "lift": "low", "launcher": "armed"}  # provisional (TODO 9.1)
QUARRY = {"stone_front_4_1", "stone_front_4_2", "stone_front_4_3"}  # quarry_front_4


async def feed_odometry(clock: FakeClock, motion: FakeMotion, world: WorldModel) -> None:
    """Copy each status of the motor board into the world model, as TODO 9.2 will."""
    while True:
        status = await motion.status().wait_next(1.0)
        if status is not None:
            world.update_odometry(status.pose, Velocity(status.v, status.omega), clock.now())


async def start_at(clock: FakeClock, motion: FakeMotion, pose: Pose) -> None:
    """Put the robot at pose, as the calibration does before the match (TODO 8.1)."""
    reset = asyncio.create_task(motion.reset_pose(pose))
    await clock.advance(0.1)
    await reset


@pytest.mark.asyncio
async def test_the_homologation_strategy_plays_from_end_to_end(
    clock: FakeClock,
    fake_motion: FakeMotion,
    world: WorldModel,
    navigator: Navigator,
    edition: Edition,
    robot: RobotConfig,
    registry: ActionRegistry,
    actuators: FakeActuators,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="strategy")
    start = STRATEGY.steps[0].move
    assert start.theta is not None
    await start_at(clock, fake_motion, Pose(start.position.x, start.position.y, start.theta))
    rules = edition.rules()
    executor = StrategyExecutor(STRATEGY, navigator, registry, rules, world, actuators, clock)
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
        STRATEGY.end_reserve,
    )
    t0 = clock.now()
    match = MatchClock(t0=t0, duration=DURATION, phase_starts=edition.scoring.phase_starts)
    feed = asyncio.create_task(feed_odometry(clock, fake_motion, world))
    task = asyncio.create_task(endgame.run(executor.run(match), match))
    try:
        await clock.advance(DURATION)
    finally:
        for running in (task, feed):
            running.cancel()
            with suppress(asyncio.CancelledError):
                await running

    # Every step played, no gap: out of the throne room, a tower, back (RG I.3.b)
    gaps = [
        r.getMessage()
        for r in caplog.records
        if r.getMessage().startswith(("step_skipped", "step_timeout", "action_"))
    ]
    assert gaps == [], gaps
    assert executor.status().get() == ExecutorStatus(None, progress=4, score_estimate=6)
    snapshot = world.snapshot(clock.now())
    assert snapshot.carrying == set()
    assert all(snapshot.element(i).value.placed_at is not None for i in QUARRY)
    assert snapshot.our_constructions
    # Then the end of the match: still, entirely in our throne room, nothing held (RJ E.3.c)
    assert "return_start reason=strategy_end" in caplog.text
    assert task.result() is NavResult.ARRIVED
    status = fake_motion.status().get()
    assert status is not None and status.v == pytest.approx(0.0)
    (throne_room,) = rules.end_zones(Side.BLUE)
    center = Point(status.pose.x, status.pose.y)
    assert throne_room.polygon.boundary.distance(center) >= robot.geometry.radius
    assert throne_room.polygon.covers(center)
    ((released_at, final),) = actuators.releases
    assert released_at < t0 + DURATION and not final
