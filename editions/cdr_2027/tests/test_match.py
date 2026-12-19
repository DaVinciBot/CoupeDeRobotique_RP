"""A whole match on the fake hardware, on both sides: launch, calibration, cord, homologation
strategy, final stop (TODO 8, milestone B, RG I.3.b).

run_brain runs the real services with the settings of config/robot.json, built here as TODO 9.2
will. No opponent: the avoidance is checked in the core (ADR 0015).
"""

import asyncio
from contextlib import suppress
from pathlib import Path

import pytest
from shapely import Point

from dvb_brain.adapters.fake.actuators import FakeActuators
from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.adapters.fake.lidar import FakeLidar
from dvb_brain.adapters.fake.motion import FakeMotion
from dvb_brain.adapters.fake.remote_vision import FakeRemoteVision
from dvb_brain.adapters.fake.start_switch import FakeStartSwitch
from dvb_brain.adapters.fake.telemetry import FakeTelemetry
from dvb_brain.app.config import RobotConfig
from dvb_brain.app.edition import Edition
from dvb_brain.app.files import load_file
from dvb_brain.app.main import run_brain
from dvb_brain.domain.arena import Side
from dvb_brain.domain.control import ControlSettings
from dvb_brain.domain.geometry import Vec2
from dvb_brain.domain.match_constants import parse_match_constants
from dvb_brain.domain.match_fsm import MatchEvent, MatchState
from dvb_brain.domain.motion import MotionState, StopMode
from dvb_brain.domain.readiness import Backend, Hardware, MatchSetup, Profile
from dvb_brain.domain.strategy_model import mirror_strategy, parse_strategy
from dvb_brain.domain.world import Velocity, WorldModel
from dvb_brain.ports import Ports
from dvb_brain.services.actions import ActionRegistry
from dvb_brain.services.avoidance import Avoidance
from dvb_brain.services.calibration import Calibration
from dvb_brain.services.endgame import Endgame
from dvb_brain.services.match_manager import MatchManager, MatchStatus
from dvb_brain.services.navigator import Navigator
from dvb_brain.services.safety import SafetyMonitor
from dvb_brain.services.strategy_executor import ExecutorStatus, StrategyExecutor

pytestmark = pytest.mark.asyncio

EDITION = Path(__file__).parents[1]
STRATEGY = load_file(EDITION / "strategies" / "homologation.strategy.json", parse_strategy)
DURATION = load_file(EDITION.parents[1] / "config" / "match.json", parse_match_constants).duration
STOW = {"gripper": "open", "lift": "low", "launcher": "armed"}  # provisional (TODO 9.1)
HARDWARE = Hardware(
    base=Backend.REAL,
    actuators=Backend.REAL,
    lidar=Backend.REAL,
    remote_vision=Backend.DISABLED,
    start_switch=Backend.REAL,
)
# Where the robot really stands, seen from the pose it should have: 20 mm closer to its side of
# the table, 15 mm closer to the public
MISPLACED = Vec2(0.02, 0.015)


def control_settings(robot: RobotConfig) -> ControlSettings:
    """MAX_ACCEL of the config; the others describe the fake board only (TODO 9.1)."""
    return ControlSettings(
        left_speed_kp=1.0,
        left_speed_ki=1.0,
        right_speed_kp=1.0,
        right_speed_ki=1.0,
        distance_kp=1.0,
        heading_kp=1.0,
        max_speed=1.0,
        max_accel=robot.avoidance.decel,
        max_angular_speed=3.0,
        max_angular_accel=6.0,
        position_tolerance=0.002,
        angle_tolerance=0.01,
        block_voltage=8.0,
        block_speed=0.01,
        block_time=0.5,
        push_voltage=4.0,
        loop_period=0.005,
    )


@pytest.mark.parametrize("side", [Side.BLUE, Side.YELLOW], ids=lambda side: side.value)
async def test_a_whole_match_ends_still_in_the_throne_room(
    clock: FakeClock,
    fake_motion: FakeMotion,
    actuators: FakeActuators,
    world: WorldModel,
    edition: Edition,
    robot: RobotConfig,
    registry: ActionRegistry,
    side: Side,
) -> None:
    strategy = STRATEGY if side is STRATEGY.side else mirror_strategy(STRATEGY, edition.arena)
    rules = edition.rules()
    lidar = FakeLidar(clock, period=1 / 15, tracks_at=lambda _t: ())
    cord = FakeStartSwitch(clock, inserted=True)
    remote = FakeRemoteVision(clock)
    ports = Ports(clock, fake_motion, actuators, lidar, remote, cord, FakeTelemetry())
    avoidance = Avoidance(
        fake_motion,
        lidar,
        clock,
        world,
        edition.arena,
        robot.geometry,
        robot.avoidance,
        lidar_timeout=robot.world.lidar_tracks,
    )
    navigator = Navigator(
        fake_motion,
        clock,
        world,
        edition.arena,
        side,
        rules,
        robot.geometry,
        robot.navigation,
        avoidance.status(),
        robot.avoidance,
    )
    contacts = edition.calibration(side)
    start = strategy.steps[0].move
    executor = StrategyExecutor(strategy, navigator, registry, rules, world, actuators, clock)
    endgame = Endgame(
        navigator,
        actuators,
        fake_motion.status(),
        clock,
        rules,
        side,
        robot.geometry,
        robot.endgame,
        STOW,
        strategy.end_reserve,
    )
    setup = MatchSetup(
        profile=Profile.MATCH,
        hardware=HARDWARE,
        side=side,
        strategy=strategy,
        control=control_settings(robot),
        duration=DURATION,
        phase_starts=edition.scoring.phase_starts,
    )
    match = MatchManager(
        ports,
        avoidance.status(),
        Calibration(navigator, clock, contacts, start, robot.calibration),
        executor,
        endgame,
        setup,
        robot.match,
    )
    safety = SafetyMonitor(fake_motion, actuators, clock, match, robot.safety)

    async def feed_odometry() -> None:
        while True:
            status = await fake_motion.status().wait_next(1.0)
            if status is not None:
                world.update_odometry(status.pose, Velocity(status.v, status.omega), clock.now())

    async def feed_tracks() -> None:
        while True:
            scan = await lidar.tracks().wait_next(1.0)
            if scan is not None:
                world.update_tracks(scan)

    fake_motion.restart()  # the board just started: no setting, pose unknown
    # From the pose the robot believes to the rear against each border, less the gap of its place
    to_side = min(start.position.x, edition.arena.width - start.position.x) - robot.geometry.rear
    to_public = contacts[1].approach.y - robot.geometry.rear
    fake_motion.block_pushes_after(to_side - MISPLACED.x, to_public - MISPLACED.y)
    services = (lidar.run, avoidance.run, feed_odometry, feed_tracks)
    brain = asyncio.create_task(run_brain(ports, safety, match, services))
    try:
        await clock.advance(1.0)
        assert match.status().get() == MatchStatus(MatchState.READY, (), None)

        # Calibrated in less than 30 s of the 3 min of preparation (RG H.1)
        assert match.request(MatchEvent.CALIBRATE) is None
        await clock.advance(30.0)
        assert match.status().get() == MatchStatus(MatchState.CALIBRATING, (), None)
        (throne_room,) = rules.end_zones(side)
        status = fake_motion.status().get()
        assert status is not None
        center = Point(status.pose.x, status.pose.y)
        assert throne_room.polygon.covers(center.buffer(robot.geometry.radius))  # RJ D.3.b

        assert match.request(MatchEvent.ARM) is None
        await clock.advance(10.0)
        cord.pull()
        t0 = clock.now()
        await clock.advance(DURATION - robot.match.hard_stop_margin)
        moves = len(fake_motion.moves)

        # Over before 100 s (RG H.3): still, whole in our throne room, nothing held (RJ E.3.c)
        assert match.status().get() == MatchStatus(MatchState.FINISHED, (), t0)
        end = pytest.approx(t0 + DURATION - robot.match.hard_stop_margin)
        assert fake_motion.stops[-1] == (end, StopMode.URGENT)
        assert actuators.releases[-1] == (end, True)
        assert executor.status().get() == ExecutorStatus(None, progress=4, score_estimate=6)
        assert world.snapshot(clock.now()).carrying == set()
        status = fake_motion.status().get()
        assert status is not None
        assert status.state is not MotionState.MOVING
        center = Point(status.pose.x, status.pose.y)
        assert throne_room.polygon.covers(center.buffer(robot.geometry.radius))
        await clock.advance(10.0)
        assert len(fake_motion.moves) == moves
        assert not brain.done()
    finally:
        brain.cancel()
        with suppress(asyncio.CancelledError):
            await brain
