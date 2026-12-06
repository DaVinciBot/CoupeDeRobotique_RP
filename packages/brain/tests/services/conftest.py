"""Fixtures of the service tests: the world model, the avoidance on the fake lidar and the
navigator on the fake motor board (TODO 5.4, 6).

The tests script what the lidar sees by replacing fake_lidar.tracks_at, and the rules of the
edition by setting the fields of the rules fixture.
"""

import asyncio
import math
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import dataclass, field

import pytest
import pytest_asyncio
from shapely import Polygon

from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.adapters.fake.lidar import FakeLidar
from dvb_brain.adapters.fake.motion import FakeMotion
from dvb_brain.domain.arena import Arena, Side, Zone
from dvb_brain.domain.navmap import NavigationSettings
from dvb_brain.domain.robot import RobotGeometry
from dvb_brain.domain.safety_zone import AvoidanceSettings
from dvb_brain.domain.strategy_model import Action
from dvb_brain.domain.world import WorldLifetimes, WorldModel, WorldSnapshot
from dvb_brain.services.avoidance import Avoidance
from dvb_brain.services.navigator import Navigator

LIFETIMES = WorldLifetimes(lidar_tracks=0.3, remote=0.3, element_seen=2.0, odometry_history=2.0)


@pytest.fixture
def geometry() -> RobotGeometry:
    return RobotGeometry(radius=0.15, rear=0.1)


@pytest.fixture
def avoidance_settings() -> AvoidanceSettings:
    return AvoidanceSettings(
        reaction_time=0.18,
        decel=1.0,  # the MAX_ACCEL of the fake motor board, tests/conftest.py
        margin=0.03,
        reduced_margin=0.01,
        reduced_speed=0.2,
        lookahead=0.5,
        slowdown_speed=0.3,
        mask_margin=0.03,
        wait=1.5,
        max_stops=3,
    )


@pytest.fixture
def world(arena: Arena) -> WorldModel:
    return WorldModel(arena.elements, LIFETIMES, now=0.0)


@pytest_asyncio.fixture
async def avoidance(
    clock: FakeClock,
    fake_motion: FakeMotion,
    fake_lidar: FakeLidar,
    world: WorldModel,
    arena: Arena,
    geometry: RobotGeometry,
    avoidance_settings: AvoidanceSettings,
) -> AsyncIterator[Avoidance]:
    service = Avoidance(
        fake_motion,
        fake_lidar,
        clock,
        world,
        arena,
        geometry,
        avoidance_settings,
        lidar_timeout=LIFETIMES.lidar_tracks,
    )

    async def feed_world() -> None:
        """Copy each scan into the world model, as the task of TODO 9.2 will."""
        while True:
            scan = await fake_lidar.tracks().wait_next(1.0)
            if scan is not None:
                world.update_tracks(scan)

    tasks = [asyncio.create_task(feed_world()), asyncio.create_task(service.run())]
    yield service
    for task in tasks:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


@pytest.fixture
def navigation_settings() -> NavigationSettings:
    return NavigationSettings(
        margin=0.02,
        turn_penalty=0.1,
        reverse_max_distance=0.3,
        reverse_min_gain=math.radians(45),
        reverse_max_speed=0.2,
    )


@dataclass
class FakeRules:
    forbidden: tuple[Polygon, ...] = ()
    refused: dict[str, str] = field(default_factory=dict[str, str])  # rule, by action type
    ends: tuple[Zone, ...] = ()

    def end_zones(self, side: Side) -> tuple[Zone, ...]:
        return self.ends

    def forbidden_zones(self, side: Side, world: WorldSnapshot) -> tuple[Polygon, ...]:
        return self.forbidden

    def action_refusal(
        self, side: Side, action: Action, world: WorldSnapshot, t: float
    ) -> str | None:
        return self.refused.get(action.type)


@pytest.fixture
def rules() -> FakeRules:
    return FakeRules()


@pytest.fixture
def navigator(
    clock: FakeClock,
    fake_motion: FakeMotion,
    world: WorldModel,
    arena: Arena,
    rules: FakeRules,
    geometry: RobotGeometry,
    navigation_settings: NavigationSettings,
    avoidance: Avoidance,
    avoidance_settings: AvoidanceSettings,
) -> Navigator:
    return Navigator(
        fake_motion,
        clock,
        world,
        arena,
        Side.BLUE,
        rules,
        geometry,
        navigation_settings,
        avoidance.status(),
        avoidance_settings,
    )
