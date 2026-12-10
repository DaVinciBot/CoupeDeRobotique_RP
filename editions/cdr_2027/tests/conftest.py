"""Fixtures of the 2027 action tests: the edition on the fake motor and actuator boards.

The robot settings come from config/robot.json, so that the actions are checked against the
real reverse limits. The lidar is alive: the mute lidar is checked in the core (ADR 0015).
"""

import asyncio
import math
from collections.abc import AsyncIterator
from contextlib import suppress
from pathlib import Path

import pytest
import pytest_asyncio

from dvb_brain.adapters.fake.actuators import FakeActuators
from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.adapters.fake.motion import FakeMotion
from dvb_brain.app.config import RobotConfig, parse_robot_config
from dvb_brain.app.edition import Edition, load_edition
from dvb_brain.app.files import load_file
from dvb_brain.domain.actions import ElementChange
from dvb_brain.domain.arena import Side
from dvb_brain.domain.geometry import Pose
from dvb_brain.domain.world import (
    Construction,
    Source,
    WorldLifetimes,
    WorldModel,
)
from dvb_brain.ports.watch import Watch
from dvb_brain.services.actions import ActionContext, ActionRegistry
from dvb_brain.services.avoidance import AvoidanceStatus
from dvb_brain.services.navigator import Navigator

ROBOT_CONFIG = Path(__file__).parents[3] / "config" / "robot.json"
LIFETIMES = WorldLifetimes(lidar_tracks=0.3, remote=0.3, element_seen=2.0, odometry_history=2.0)
START_POSE = Pose(1.5, 1.0, 0.0)  # m, rad: in the middle, far from every zone of a castle
ACTUATOR_DURATIONS = {"gripper": 0.3, "lift": 0.5, "launcher": 0.2}  # s
DEADLINE = 100.0  # s, end of the step


@pytest.fixture(scope="module")
def edition() -> Edition:
    return load_edition("cdr_2027")


@pytest.fixture(scope="module")
def robot() -> RobotConfig:
    return load_file(ROBOT_CONFIG, parse_robot_config)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest_asyncio.fixture
async def fake_motion(clock: FakeClock) -> AsyncIterator[FakeMotion]:
    fake = FakeMotion(
        clock,
        pose=START_POSE,
        max_speed=1.0,
        max_accel=1.0,
        max_angular_speed=math.pi,
        max_angular_accel=2 * math.pi,
        vbat=16.0,
        status_period=0.05,
    )
    task = asyncio.create_task(fake.run())
    yield fake
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


@pytest.fixture
def actuators(clock: FakeClock) -> FakeActuators:
    return FakeActuators(clock, durations=ACTUATOR_DURATIONS, sensors=())


@pytest.fixture
def blocked_actuators(clock: FakeClock) -> FakeActuators:
    return FakeActuators(clock, durations=ACTUATOR_DURATIONS, sensors=(), failure_rate=1.0)


@pytest.fixture
def world(edition: Edition) -> WorldModel:
    return WorldModel(edition.arena.elements, LIFETIMES, now=0.0)


@pytest.fixture
def navigator(
    clock: FakeClock,
    fake_motion: FakeMotion,
    world: WorldModel,
    edition: Edition,
    robot: RobotConfig,
) -> Navigator:
    avoidance = Watch[AvoidanceStatus](clock)
    avoidance.set(AvoidanceStatus(stamp=0.0, lidar_alive=True, last_stop=None))
    return Navigator(
        fake_motion,
        clock,
        world,
        edition.arena,
        Side.BLUE,
        edition.rules(),
        robot.geometry,
        robot.navigation,
        avoidance,
        robot.avoidance,
    )


@pytest.fixture
def registry(edition: Edition) -> ActionRegistry:
    registry = ActionRegistry()
    edition.register_actions(registry)
    return registry


@pytest.fixture
def ctx(
    clock: FakeClock, actuators: FakeActuators, navigator: Navigator, world: WorldModel
) -> ActionContext:
    def report(change: ElementChange | Construction) -> None:
        # As the executor does (ADR 0017)
        if isinstance(change, ElementChange):
            world.mark_element(change.element_id, change.state, clock.now(), Source.STRATEGY)
        else:
            world.add_construction(change, clock.now())

    return ActionContext(
        actuators=actuators,
        navigator=navigator,
        clock=clock,
        side=Side.BLUE,
        deadline=DEADLINE,
        snapshot=lambda: world.snapshot(clock.now()),
        report=report,
    )
