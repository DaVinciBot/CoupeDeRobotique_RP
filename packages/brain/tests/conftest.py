"""Fixtures of the brain tests: fake clock, fake hardware and the template edition (TODO 3.5),
and the Teensy adapter on the virtual Teensy (TODO 15.1, ADR 0016).

The values below describe the fakes, not the robot, which is described in config/robot.json.
The fakes that publish on their own run in a task, cancelled at the end of the test.
"""

import asyncio
import math
import os
import shutil
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import pytest
import pytest_asyncio

from dvb_brain.adapters.clock import SystemClock
from dvb_brain.adapters.fake.actuators import FakeActuators
from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.adapters.fake.lidar import FakeLidar
from dvb_brain.adapters.fake.motion import FakeMotion
from dvb_brain.adapters.fake.remote_vision import FakeRemoteVision
from dvb_brain.adapters.fake.start_switch import FakeStartSwitch
from dvb_brain.adapters.fake.telemetry import FakeTelemetry
from dvb_brain.adapters.teensy.motion import TeensyMotion
from dvb_brain.domain.arena import Arena, parse_arena
from dvb_brain.domain.geometry import Pose
from dvb_brain.domain.motion import ControlSettings
from dvb_brain.domain.strategy_model import Strategy, parse_strategy
from dvb_brain.ports import Ports
from dvb_sim.virtual_teensy import VirtualTeensy, build

TEMPLATE = Path(__file__).parents[3] / "editions" / "_template"

START_POSE = Pose(0.25, 0.25, 0.0)  # m, rad
MAX_SPEED = 1.0  # m/s, board settings of the fake motor board (ADR 0003)
MAX_ACCEL = 1.0  # m/s²
MAX_ANGULAR_SPEED = math.pi  # rad/s
MAX_ANGULAR_ACCEL = 2 * math.pi  # rad/s²
VBAT = 16.0  # V
MOTION_STATUS_PERIOD = 0.05  # s
LIDAR_PERIOD = 0.1  # s
ACTUATOR_DURATIONS = {"gripper": 0.5, "lift": 1.0}  # s
SENSORS = ("gripper_loaded",)


async def _cancel(task: asyncio.Task[None]) -> None:
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def arena() -> Arena:
    return parse_arena((TEMPLATE / "arena.json").read_bytes())


@pytest.fixture
def strategy() -> Strategy:
    return parse_strategy((TEMPLATE / "strategies" / "homologation.strategy.json").read_bytes())


@pytest_asyncio.fixture
async def fake_motion(clock: FakeClock) -> AsyncIterator[FakeMotion]:
    fake = FakeMotion(
        clock,
        pose=START_POSE,
        max_speed=MAX_SPEED,
        max_accel=MAX_ACCEL,
        max_angular_speed=MAX_ANGULAR_SPEED,
        max_angular_accel=MAX_ANGULAR_ACCEL,
        vbat=VBAT,
        status_period=MOTION_STATUS_PERIOD,
    )
    task = asyncio.create_task(fake.run())
    yield fake
    await _cancel(task)


@pytest_asyncio.fixture
async def fake_lidar(clock: FakeClock) -> AsyncIterator[FakeLidar]:
    fake = FakeLidar(clock, period=LIDAR_PERIOD, tracks_at=lambda _t: ())
    task = asyncio.create_task(fake.run())
    yield fake
    await _cancel(task)


@pytest.fixture
def fake_actuators(clock: FakeClock) -> FakeActuators:
    return FakeActuators(clock, durations=ACTUATOR_DURATIONS, sensors=SENSORS)


@pytest.fixture
def fake_start_switch(clock: FakeClock) -> FakeStartSwitch:
    return FakeStartSwitch(clock, inserted=True)


@pytest.fixture
def fake_remote_vision(clock: FakeClock) -> FakeRemoteVision:
    return FakeRemoteVision(clock)


@pytest.fixture
def fake_telemetry() -> FakeTelemetry:
    return FakeTelemetry()


# The virtual Teensy runs the firmware on the fictitious wheels of simulation/plant.h (tau 0.1 s,
# 0.05 and 0.045 m/s per V), here with the gains of a speed loop in 0.05 s, as in packages/sim
# tests. Its right wheel tops at about 0.495 m/s (ADR 0016).
_TAU = 0.1  # s
_TAU_V = 0.05  # s
_LEFT_KP = _TAU / (0.05 * _TAU_V)
_RIGHT_KP = _TAU / (0.045 * _TAU_V)
VIRTUAL_SETTINGS = ControlSettings(
    left_speed_kp=_LEFT_KP,
    left_speed_ki=_LEFT_KP / _TAU,
    right_speed_kp=_RIGHT_KP,
    right_speed_ki=_RIGHT_KP / _TAU,
    distance_kp=0.5 / _TAU_V,
    heading_kp=0.5 / _TAU_V,
    max_speed=0.45,
    max_accel=MAX_ACCEL,
    max_angular_speed=1.0,
    max_angular_accel=1.0,
    position_tolerance=0.001,
    angle_tolerance=0.002,
    block_voltage=8.0,
    block_speed=0.01,
    block_time=0.5,
    push_voltage=4.0,
    loop_period=0.005,
)
HEARTBEAT_PERIOD = 0.05  # s, 20 Hz as the SafetyMonitor (ADR 0003)


@dataclass(frozen=True, slots=True)
class VirtualBoard:
    teensy: VirtualTeensy
    port: TeensyMotion
    clock: SystemClock
    settings: ControlSettings  # sent to the board at start-up
    heartbeat: asyncio.Task[None]  # the one of the SafetyMonitor (TODO 8.2): cancel it to stop it


@pytest.fixture(scope="session")
def virtual_teensy(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if not sys.platform.startswith("linux"):
        pytest.skip("virtual Teensy: Linux or WSL only")
    if shutil.which("g++") is None:
        if os.environ.get("CI"):
            pytest.fail("g++ is required in CI for the virtual Teensy")
        pytest.skip("g++ not found: virtual Teensy skipped")
    return build(tmp_path_factory.mktemp("virtual_teensy"))


@pytest.fixture
def open_virtual_board(
    virtual_teensy: Path,
) -> Callable[[Pose], AbstractAsyncContextManager[VirtualBoard]]:
    """Open the Teensy adapter on a new virtual Teensy, configured, the robot at a pose."""
    return partial(_virtual_board, virtual_teensy)


@asynccontextmanager
async def _virtual_board(program: Path, pose: Pose) -> AsyncIterator[VirtualBoard]:
    with VirtualTeensy(program) as teensy:
        clock = SystemClock()
        port = TeensyMotion(clock, path=teensy.port)
        reading = asyncio.create_task(port.run())
        heartbeat = asyncio.create_task(_heartbeats(port))
        try:
            await _start(clock, port, pose)
            yield VirtualBoard(teensy, port, clock, VIRTUAL_SETTINGS, heartbeat)
        finally:
            await _cancel(heartbeat)
            await _cancel(reading)
            port.close()


async def _heartbeats(port: TeensyMotion) -> None:
    while True:
        await port.heartbeat()
        await asyncio.sleep(HEARTBEAT_PERIOD)


async def _start(clock: SystemClock, port: TeensyMotion, pose: Pose) -> None:
    """Configure the board and set the pose of the robot, as the INIT will (TODO 8.1)."""
    deadline = clock.now() + 5.0
    while not port.link_ok():
        if clock.now() > deadline:
            pytest.fail("the port of the virtual Teensy never opened")
        await asyncio.sleep(0.01)
    await port.set_control_params(VIRTUAL_SETTINGS)
    ready = await port.status().wait_for(lambda s: s.configured and not s.heartbeat_lost, 5.0)
    assert ready is not None, "the virtual Teensy never got configured"
    async with asyncio.timeout(2.0):
        await port.reset_pose(pose)


@pytest.fixture
def ports(
    clock: FakeClock,
    fake_motion: FakeMotion,
    fake_actuators: FakeActuators,
    fake_lidar: FakeLidar,
    fake_remote_vision: FakeRemoteVision,
    fake_start_switch: FakeStartSwitch,
    fake_telemetry: FakeTelemetry,
) -> Ports:
    return Ports(
        clock=clock,
        motion=fake_motion,
        actuators=fake_actuators,
        lidar=fake_lidar,
        remote_vision=fake_remote_vision,
        start_switch=fake_start_switch,
        telemetry=fake_telemetry,
    )
