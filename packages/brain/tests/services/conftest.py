"""Fixtures of the service tests: the world model and the avoidance on the fake lidar (TODO 6).

The tests script what the lidar sees by replacing fake_lidar.tracks_at.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress

import pytest
import pytest_asyncio

from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.adapters.fake.lidar import FakeLidar
from dvb_brain.adapters.fake.motion import FakeMotion
from dvb_brain.domain.arena import Arena
from dvb_brain.domain.robot import RobotGeometry
from dvb_brain.domain.safety_zone import AvoidanceSettings
from dvb_brain.domain.world import WorldLifetimes, WorldModel
from dvb_brain.services.avoidance import Avoidance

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
