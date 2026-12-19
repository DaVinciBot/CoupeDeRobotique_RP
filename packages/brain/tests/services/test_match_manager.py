"""The match manager and run_brain with the real services on the fake hardware (TODO 8, ADR 0021).

The match lasts 20 s on the empty table, with an end zone drawn here. The only action of the
strategy is a coroutine of the test, Rig.play.
"""

import asyncio
import math
import signal
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import suppress
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any

import pytest
import pytest_asyncio
from shapely import Point, box

from dvb_brain.adapters.fake.actuators import FakeActuators
from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.adapters.fake.lidar import FakeLidar
from dvb_brain.adapters.fake.motion import FakeMotion
from dvb_brain.adapters.fake.remote_vision import FakeRemoteVision
from dvb_brain.adapters.fake.start_switch import FakeStartSwitch
from dvb_brain.app.main import run_brain
from dvb_brain.domain.actions import ActionResult
from dvb_brain.domain.arena import Side, Zone, ZoneKind
from dvb_brain.domain.calibration import BorderContact, CalibrationSettings
from dvb_brain.domain.endgame import EndgameSettings
from dvb_brain.domain.geometry import Pose, Vec2
from dvb_brain.domain.match_fsm import MatchEvent, MatchState, Refused
from dvb_brain.domain.motion import ControlSettings, MotionState, MotionStatus, MoveKind, StopMode
from dvb_brain.domain.motion_plan import Border
from dvb_brain.domain.readiness import (
    Backend,
    Hardware,
    MatchSettings,
    MatchSetup,
    Profile,
)
from dvb_brain.domain.remote_vision import MatchStarted
from dvb_brain.domain.robot import RobotGeometry
from dvb_brain.domain.safety import SafetySettings
from dvb_brain.domain.strategy_model import Action, Move, MoveMode, Skip, Step, Strategy, Tolerance
from dvb_brain.domain.world import WorldModel
from dvb_brain.ports import Ports
from dvb_brain.services.actions import ActionContext, ActionRegistry
from dvb_brain.services.avoidance import Avoidance
from dvb_brain.services.calibration import Calibration
from dvb_brain.services.endgame import Endgame
from dvb_brain.services.match_manager import MatchManager, MatchStatus
from dvb_brain.services.navigator import Navigator
from dvb_brain.services.safety import SafetyMonitor
from dvb_brain.services.strategy_executor import StrategyExecutor

pytestmark = pytest.mark.asyncio

DURATION = 20.0  # s
SETTINGS = MatchSettings(hard_stop_margin=0.5, vbat_min=14.8)
STOP_AT = DURATION - SETTINGS.hard_stop_margin
TOLERANCE = Tolerance(position=0.02, angle=math.radians(3))
START = Move(Vec2(0.3, 0.25), 0.0, 0.5, MoveMode.FORWARD, TOLERANCE)
GOAL = Move(Vec2(1.2, 0.25), None, 0.5, MoveMode.FORWARD, TOLERANCE)
STRATEGY = Strategy(
    name="test",
    arena_id="_template",
    side=Side.BLUE,
    end_reserve=2.0,
    steps=(
        Step("start", "", START, (), None, None, Skip()),
        Step("play", "", GOAL, (Action("play", 1.0, None, None, 0),), None, None, Skip()),
    ),
)
END_ZONE = Zone(
    id="end",
    kinds=frozenset({ZoneKind.END}),
    owner=Side.BLUE,
    polygon=box(0.0, 0.0, 0.8, 0.8),
    height=0.0,
    tags=frozenset(),
    mirror_id="end",
    robot_poses=(Pose(0.4, 0.4, 0.0),),
)
CONTACTS = (
    BorderContact(Border.X_MIN, Vec2(0.3, 0.4)),
    BorderContact(Border.Y_MIN, Vec2(0.6, 0.3)),
)
REAL = Hardware(
    base=Backend.REAL,
    actuators=Backend.REAL,
    lidar=Backend.REAL,
    remote_vision=Backend.DISABLED,
    start_switch=Backend.REAL,
)


async def play_nothing(ctx: ActionContext) -> None:
    pass


@dataclass
class Rig:
    clock: FakeClock
    motion: FakeMotion
    actuators: FakeActuators
    lidar: FakeLidar
    cord: FakeStartSwitch
    remote: FakeRemoteVision
    match: MatchManager
    brain: asyncio.Task[None]
    play: Callable[[ActionContext], Awaitable[None]] = field(default=play_nothing)

    @property
    def status(self) -> MatchStatus:
        status = self.match.status().get()
        assert status is not None
        assert status.state is self.match.state
        return status

    @property
    def board(self) -> MotionStatus:
        status = self.motion.status().get()
        assert status is not None
        return status

    async def arm(self) -> None:
        """INIT, calibration, arming: the robot waits for its cord."""
        await self.clock.advance(1.0)
        assert self.status == MatchStatus(MatchState.READY, (), None)
        assert self.match.request(MatchEvent.CALIBRATE) is None
        await self.clock.advance(10.0)
        assert self.status == MatchStatus(MatchState.CALIBRATING, (), None)
        assert self.match.request(MatchEvent.ARM) is None
        assert self.status == MatchStatus(MatchState.ARMED, (), None)

    async def start(self) -> float:
        await self.arm()
        await self.clock.advance(1.0)
        self.cord.pull()
        t0 = self.clock.now()
        await self.clock.advance(0)
        assert self.status == MatchStatus(MatchState.RUNNING, (), t0)
        return t0

    def assert_halted(self, t: float) -> None:
        """The final stop was given once, at t, and no command follows."""
        urgent = [stop for stop in self.motion.stops if stop[1] is StopMode.URGENT]
        assert urgent == [(pytest.approx(t), StopMode.URGENT)]
        assert [r for r in self.actuators.releases if r[1]] == [(pytest.approx(t), True)]


type MakeRig = Callable[..., Awaitable[Rig]]


@pytest_asyncio.fixture
async def make_rig(
    clock: FakeClock,
    fake_motion: FakeMotion,
    fake_actuators: FakeActuators,
    fake_lidar: FakeLidar,
    fake_start_switch: FakeStartSwitch,
    fake_remote_vision: FakeRemoteVision,
    ports: Ports,
    world: WorldModel,
    navigator: Navigator,
    avoidance: Avoidance,
    geometry: RobotGeometry,
    control_settings: ControlSettings,
    rules: Any,  # FakeRules of conftest.py
) -> AsyncIterator[MakeRig]:
    rules.ends = (END_ZONE,)
    brains: list[asyncio.Task[None]] = []

    async def make(
        contacts: tuple[BorderContact, ...] = (),
        strategy: Strategy = STRATEGY,
        services: tuple[Callable[[], Coroutine[Any, Any, None]], ...] = (),
        **setup: Any,
    ) -> Rig:
        async def play(ctx: ActionContext, action: Action) -> ActionResult:
            await rig.play(ctx)
            return ActionResult.done()

        registry = ActionRegistry()
        registry.register("play", play)
        calibration = CalibrationSettings(speed=0.5, max_error=0.05, timeout=30.0)
        endgame = EndgameSettings(
            speed=0.5, accel=1.0, angular_speed=math.pi, tolerance=0.02, period=0.5
        )
        manager = MatchManager(
            ports,
            avoidance.status(),
            Calibration(navigator, clock, contacts, START, calibration),
            StrategyExecutor(strategy, navigator, registry, rules, world, fake_actuators, clock),
            Endgame(
                navigator,
                fake_actuators,
                fake_motion.status(),
                clock,
                rules,
                Side.BLUE,
                geometry,
                endgame,
                {"gripper": "open"},
                strategy.end_reserve,
            ),
            replace(
                MatchSetup(
                    profile=Profile.MATCH,
                    hardware=REAL,
                    side=Side.BLUE,
                    strategy=strategy,
                    control=control_settings,
                    duration=DURATION,
                    phase_starts={},
                ),
                **setup,
            ),
            SETTINGS,
        )
        safety = SafetySettings(heartbeat_period=0.05, max_loop_lag=0.1, status_timeout=0.3)
        monitor = SafetyMonitor(fake_motion, fake_actuators, clock, manager, safety)

        rig = Rig(
            clock,
            fake_motion,
            fake_actuators,
            fake_lidar,
            fake_start_switch,
            fake_remote_vision,
            manager,
            asyncio.create_task(run_brain(ports, monitor, manager, services)),
        )
        brains.append(rig.brain)
        return rig

    yield make
    for brain in brains:
        brain.cancel()
        with suppress(asyncio.CancelledError, ExceptionGroup):
            await brain


# INIT


async def test_init_sends_the_settings_then_is_ready(
    make_rig: MakeRig, fake_motion: FakeMotion, control_settings: ControlSettings
) -> None:
    fake_motion.restart()  # a board that just started has no setting
    rig = await make_rig()
    assert rig.match.state is MatchState.IDLE

    await rig.clock.advance(1.0)

    assert rig.status == MatchStatus(MatchState.READY, (), None)
    assert rig.motion.control_params[0] == control_settings


async def test_init_is_ready_again_on_a_board_the_last_brain_left(
    make_rig: MakeRig, clock: FakeClock, fake_motion: FakeMotion
) -> None:
    # The brain starts again, not the board: its settings are there and it lost the heartbeats
    fake_motion.lose_heartbeat()
    await clock.advance(1.0)

    rig = await make_rig()
    await rig.clock.advance(2.0)

    assert rig.status == MatchStatus(MatchState.READY, (), None)


async def test_init_sends_the_settings_again_once_the_link_is_open(
    make_rig: MakeRig, fake_motion: FakeMotion
) -> None:
    # The port opens just after the first sending, which is lost, and the board says configured:
    # it has the settings of the last brain
    fake_motion.break_link()
    rig = await make_rig()
    await rig.clock.advance(0.1)
    assert len(rig.motion.control_params) == 1
    fake_motion.restore_link()

    await rig.clock.advance(1.0)

    assert rig.status == MatchStatus(MatchState.READY, (), None)
    assert len(rig.motion.control_params) == 2


async def test_init_waits_for_what_is_missing_and_shows_it(
    make_rig: MakeRig, fake_lidar: FakeLidar
) -> None:
    seen = fake_lidar.tracks_at
    fake_lidar.tracks_at = lambda _t: None
    rig = await make_rig()
    rig.motion.press_emergency_stop()
    await rig.clock.advance(5.0)
    assert rig.status == MatchStatus(
        MatchState.INIT, ("emergency stop pressed", "lidar silent"), None
    )

    rig.motion.release_emergency_stop()
    fake_lidar.tracks_at = seen
    await rig.clock.advance(1.0)

    assert rig.status == MatchStatus(MatchState.READY, (), None)


async def test_init_waits_for_a_silent_motor_board(make_rig: MakeRig) -> None:
    rig = await make_rig()
    rig.motion.silence()

    await rig.clock.advance(5.0)

    assert rig.status == MatchStatus(MatchState.INIT, ("no status of the motor board",), None)


@pytest.mark.parametrize("backend", [Backend.SIMULATED, Backend.DISABLED])
async def test_a_match_without_its_real_lidar_never_starts(
    make_rig: MakeRig, backend: Backend
) -> None:
    rig = await make_rig(hardware=replace(REAL, lidar=backend))

    await rig.clock.advance(1.0)

    assert rig.status == MatchStatus(MatchState.FAULT, (f"lidar {backend} in a match",), None)
    rig.assert_halted(0.0)
    assert isinstance(rig.match.request(MatchEvent.CALIBRATE), Refused)


# Calibration


async def test_the_calibration_allows_to_arm(make_rig: MakeRig) -> None:
    rig = await make_rig(CONTACTS)
    rig.motion.block_pushes_after(0.2, 0.2)
    await rig.clock.advance(1.0)

    assert rig.match.request(MatchEvent.CALIBRATE) is None
    assert rig.status.reasons == ("calibration running",)
    await rig.clock.advance(2.0)
    assert rig.match.request(MatchEvent.ARM) == Refused("pose not calibrated")
    await rig.clock.advance(28.0)

    assert rig.status == MatchStatus(MatchState.CALIBRATING, (), None)
    assert rig.match.request(MatchEvent.ARM) is None


async def test_a_failed_calibration_is_shown_and_can_start_again(make_rig: MakeRig) -> None:
    rig = await make_rig(CONTACTS)
    await rig.clock.advance(1.0)

    rig.match.request(MatchEvent.CALIBRATE)
    await rig.clock.advance(30.0)
    assert rig.status == MatchStatus(
        MatchState.CALIBRATING, ("contact with x_min: motion_fault",), None
    )
    assert rig.match.request(MatchEvent.ARM) == Refused("pose not calibrated")

    rig.motion.block_pushes_after(0.2, 0.2)
    assert rig.match.request(MatchEvent.CALIBRATE) is None
    await rig.clock.advance(30.0)
    assert rig.match.request(MatchEvent.ARM) is None


async def test_a_calibration_asked_while_it_runs_only_stops_it(make_rig: MakeRig) -> None:
    # The robot left its start: calibrating again from there would give it a false pose
    rig = await make_rig(CONTACTS)
    await rig.clock.advance(1.0)
    rig.match.request(MatchEvent.CALIBRATE)
    await rig.clock.advance(2.0)
    assert rig.board.state is MotionState.MOVING
    moves = len(rig.motion.moves)

    for _ in range(2):  # the second one comes while the robot brakes
        assert rig.match.request(MatchEvent.CALIBRATE) is None
    await rig.clock.advance(5.0)

    stopped = ("calibration stopped: put the robot back at its start",)
    assert rig.status == MatchStatus(MatchState.CALIBRATING, stopped, None)
    assert rig.board.state is MotionState.STOPPED
    assert (rig.board.pose.x, rig.board.pose.y) != pytest.approx((0.3, 0.25), abs=0.01)
    assert len(rig.motion.moves) == moves
    assert rig.match.request(MatchEvent.ARM) == Refused("pose not calibrated")


async def test_a_stopped_calibration_can_start_again(make_rig: MakeRig) -> None:
    rig = await make_rig(CONTACTS)
    await rig.clock.advance(1.0)
    rig.match.request(MatchEvent.CALIBRATE)
    await rig.clock.advance(2.0)
    rig.match.request(MatchEvent.CALIBRATE)
    await rig.clock.advance(2.0)

    rig.motion.block_pushes_after(0.2, 0.2)
    assert rig.match.request(MatchEvent.CALIBRATE) is None
    await rig.clock.advance(30.0)

    assert rig.status == MatchStatus(MatchState.CALIBRATING, (), None)
    assert rig.match.request(MatchEvent.ARM) is None


async def test_a_calibration_forgets_the_last_one(make_rig: MakeRig) -> None:
    rig = await make_rig()
    await rig.clock.advance(1.0)
    rig.match.request(MatchEvent.CALIBRATE)
    await rig.clock.advance(5.0)

    rig.match.request(MatchEvent.CALIBRATE)

    assert rig.match.request(MatchEvent.ARM) == Refused("pose not calibrated")


# Arming and the start cord


async def test_arming_needs_the_cord_in_place(make_rig: MakeRig) -> None:
    rig = await make_rig()
    await rig.clock.advance(1.0)
    rig.match.request(MatchEvent.CALIBRATE)
    await rig.clock.advance(5.0)
    rig.cord.pull()

    assert rig.match.request(MatchEvent.ARM) == Refused("start cord not in place")
    assert rig.match.state is MatchState.CALIBRATING

    rig.cord.insert()
    assert rig.match.request(MatchEvent.ARM) is None


@pytest.mark.parametrize(
    "event",
    [MatchEvent.LAUNCH, MatchEvent.CHECKS_OK, MatchEvent.CORD_PULLED, MatchEvent.T_END],
)
async def test_the_operator_cannot_give_the_other_events(
    make_rig: MakeRig, event: MatchEvent
) -> None:
    # The start comes from the cord only (RG F.6)
    rig = await make_rig()
    await rig.arm()

    assert isinstance(rig.match.request(event), Refused)
    assert rig.match.state is MatchState.ARMED


async def test_a_cord_pulled_before_arming_starts_nothing(make_rig: MakeRig) -> None:
    # False start (RG H.4)
    rig = await make_rig()
    await rig.clock.advance(1.0)
    rig.match.request(MatchEvent.CALIBRATE)
    await rig.clock.advance(5.0)
    rig.cord.pull()
    rig.cord.insert()

    assert rig.match.request(MatchEvent.ARM) is None
    await rig.clock.advance(5.0)

    assert rig.match.state is MatchState.ARMED


async def test_a_cord_pulled_just_after_arming_is_not_missed(make_rig: MakeRig) -> None:
    rig = await make_rig()
    await rig.clock.advance(1.0)
    rig.match.request(MatchEvent.CALIBRATE)
    await rig.clock.advance(5.0)

    assert rig.match.request(MatchEvent.ARM) is None
    rig.cord.pull()  # before any other task runs
    await rig.clock.advance(0)

    assert rig.match.state is MatchState.RUNNING


async def test_a_cord_pulled_after_disarming_starts_nothing(make_rig: MakeRig) -> None:
    rig = await make_rig()
    await rig.arm()
    assert rig.match.request(MatchEvent.DISARM) is None
    moves = len(rig.motion.moves)

    rig.cord.pull()
    await rig.clock.advance(5.0)

    assert rig.status == MatchStatus(MatchState.READY, (), None)
    assert len(rig.motion.moves) == moves


async def test_an_emergency_stop_while_armed_is_shown_and_forgiven(make_rig: MakeRig) -> None:
    rig = await make_rig()
    await rig.arm()

    rig.motion.press_emergency_stop()
    await rig.clock.advance(1.0)
    assert rig.status == MatchStatus(MatchState.ARMED, ("emergency stop pressed",), None)
    # READY would give a FAULT at once
    assert isinstance(rig.match.request(MatchEvent.DISARM), Refused)

    rig.motion.release_emergency_stop()
    await rig.clock.advance(1.0)
    assert rig.status == MatchStatus(MatchState.ARMED, (), None)
    rig.cord.pull()
    await rig.clock.advance(1.0)

    assert rig.match.state is MatchState.RUNNING
    assert rig.board.v > 0.0


async def test_a_start_with_the_emergency_stop_pressed_is_a_fault(make_rig: MakeRig) -> None:
    rig = await make_rig()
    await rig.arm()
    rig.motion.press_emergency_stop()
    await rig.clock.advance(1.0)
    moves = len(rig.motion.moves)

    rig.cord.pull()
    t0 = rig.clock.now()
    await rig.clock.advance(1.0)

    assert rig.status == MatchStatus(MatchState.FAULT, ("emergency stop pressed",), None)
    rig.assert_halted(t0)
    assert len(rig.motion.moves) == moves


# The match


async def test_a_match_runs_from_the_cord_to_the_final_stop(make_rig: MakeRig) -> None:
    rig = await make_rig()
    played_at: list[float] = []

    async def play(ctx: ActionContext) -> None:
        played_at.append(ctx.clock.now())

    rig.play = play
    t0 = await rig.start()
    await rig.clock.advance(1.0)
    # UDP may lose one (architecture 5.2)
    assert rig.remote.sent == [MatchStarted(t0)] * 3

    await rig.clock.advance(STOP_AT - 1.5)
    assert len(played_at) == 1
    assert rig.status == MatchStatus(MatchState.ENDING, (), t0)
    await rig.clock.advance(5.0)

    assert rig.status == MatchStatus(MatchState.FINISHED, (), t0)
    rig.assert_halted(t0 + STOP_AT)
    assert END_ZONE.polygon.buffer(-0.15).covers(Point(rig.board.pose.x, rig.board.pose.y))
    assert not rig.brain.done()  # it stays to show the result, and sends the heartbeats
    assert rig.motion.heartbeats[-1] == pytest.approx(rig.clock.now(), abs=0.051)


async def test_a_strategy_that_drives_on_is_stopped_on_time(make_rig: MakeRig) -> None:
    rig = await make_rig()
    far = replace(GOAL, position=Vec2(2.6, 1.6))
    near = replace(GOAL, position=Vec2(0.4, 1.6))

    async def play(ctx: ActionContext) -> None:
        """Swallow every cancellation and drive on."""
        while True:
            for target in (far, near):
                with suppress(asyncio.CancelledError):
                    await ctx.navigator.go_to(target, 1000.0)

    rig.play = play
    t0 = await rig.start()
    await rig.clock.advance(STOP_AT - 0.01)
    assert rig.board.v > 0.0  # still moving: the strategy does not let go
    moves = len(rig.motion.moves)

    await rig.clock.advance(0.06)

    assert rig.board.v == 0.0  # 450 ms before the end (RG H.3)
    rig.assert_halted(t0 + STOP_AT)
    await rig.clock.advance(10.0)
    assert len(rig.motion.moves) == moves
    assert rig.status == MatchStatus(MatchState.FINISHED, (), t0)


async def test_an_action_that_swallows_its_cancellation_does_not_delay_the_stop(
    make_rig: MakeRig,
) -> None:
    rig = await make_rig()

    async def play(ctx: ActionContext) -> None:
        with suppress(asyncio.CancelledError):
            await ctx.clock.sleep(1000.0)
        await ctx.clock.sleep(30.0)
        await ctx.actuators.command("gripper", "closed", timeout=1.0)

    rig.play = play
    t0 = await rig.start()
    await rig.clock.advance(DURATION)
    rig.assert_halted(t0 + STOP_AT)
    commands = len(rig.actuators.commands)

    await rig.clock.advance(40.0)

    assert len(rig.actuators.commands) == commands  # the port refuses it (ADR 0011)
    assert rig.status == MatchStatus(MatchState.FINISHED, (), t0)
    assert not rig.brain.done()


# Faults


async def test_an_exception_in_an_action_is_a_fault_and_ends_the_brain(make_rig: MakeRig) -> None:
    rig = await make_rig()

    async def play(ctx: ActionContext) -> None:
        raise ValueError("no such shelf")

    rig.play = play
    t0 = await rig.start()
    await rig.clock.advance(10.0)

    assert rig.status == MatchStatus(MatchState.FAULT, ("ValueError: no such shelf",), t0)
    assert rig.brain.done()
    error = rig.brain.exception()
    assert isinstance(error, ExceptionGroup)
    assert error.subgroup(ValueError) is not None
    assert rig.motion.stops[-1][1] is StopMode.URGENT
    assert rig.actuators.releases[-1][1]


async def test_a_silent_board_stops_the_match_and_the_first_reason_stays(
    make_rig: MakeRig,
) -> None:
    rig = await make_rig()
    t0 = await rig.start()
    await rig.clock.advance(1.0)

    rig.motion.silence()
    await rig.clock.advance(0.5)
    assert rig.status == MatchStatus(MatchState.FAULT, ("motor board silent",), t0)
    assert not rig.match.fault("another failure")
    await rig.clock.advance(DURATION)

    assert rig.status == MatchStatus(MatchState.FAULT, ("motor board silent",), t0)
    assert not rig.brain.done()  # it stays to show the reason
    assert rig.remote.sent == [MatchStarted(t0)] * 3
    for event in (MatchEvent.CALIBRATE, MatchEvent.ARM, MatchEvent.DISARM):
        assert isinstance(rig.match.request(event), Refused)


async def test_the_emergency_stop_ends_a_running_match(make_rig: MakeRig) -> None:
    rig = await make_rig()
    t0 = await rig.start()
    await rig.clock.advance(1.0)

    rig.motion.press_emergency_stop()
    await rig.clock.advance(0.2)
    stopped_at = rig.board.pose
    rig.motion.release_emergency_stop()
    await rig.clock.advance(5.0)

    assert rig.status == MatchStatus(MatchState.FAULT, ("emergency stop pressed",), t0)
    assert rig.board.pose == stopped_at  # released, the robot stays still


async def test_a_fault_during_the_calibration_stops_it(make_rig: MakeRig) -> None:
    rig = await make_rig(CONTACTS)
    await rig.clock.advance(1.0)
    rig.match.request(MatchEvent.CALIBRATE)
    await rig.clock.advance(0.6)

    rig.motion.press_emergency_stop()
    await rig.clock.advance(5.0)

    assert rig.status == MatchStatus(MatchState.FAULT, ("emergency stop pressed",), None)
    assert all(cmd.kind is not MoveKind.PUSH_UNTIL_BLOCKED for cmd in rig.motion.moves)


async def test_a_fault_after_the_end_changes_nothing(make_rig: MakeRig) -> None:
    rig = await make_rig()
    t0 = await rig.start()
    await rig.clock.advance(DURATION)

    rig.motion.silence()
    await rig.clock.advance(5.0)

    assert not rig.match.fault("too late")
    assert rig.status == MatchStatus(MatchState.FINISHED, (), t0)


# run_brain (app/main.py)


async def stubborn(clock: FakeClock) -> None:
    """Swallow the cancellation and go on for 5 s."""
    with suppress(asyncio.CancelledError):
        await clock.sleep(1000.0)
    await clock.sleep(5.0)


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
async def test_a_signal_stops_the_robot_and_ends_the_brain_cleanly(
    make_rig: MakeRig, signum: signal.Signals
) -> None:
    rig = await make_rig()
    await rig.start()
    await rig.clock.advance(1.0)
    assert rig.board.state is MotionState.MOVING

    signal.raise_signal(signum)
    async with asyncio.timeout(5.0):  # on the real clock: the event loop reads the signal
        await rig.brain

    rig.assert_halted(rig.clock.now())
    assert signal.getsignal(signum) in (signal.SIG_DFL, signal.default_int_handler)


async def test_a_service_that_fails_stops_the_robot_before_the_others_are_over(
    make_rig: MakeRig, clock: FakeClock
) -> None:
    async def failing() -> None:
        await clock.sleep(15.0)
        raise OSError("broken socket")

    rig = await make_rig(services=(partial(stubborn, clock), failing))
    t0 = await rig.start()
    assert t0 < 15.0

    await rig.clock.advance(15.0 - t0)
    assert rig.status == MatchStatus(MatchState.FAULT, ("OSError: broken socket",), t0)
    assert rig.motion.stops[-1] == (15.0, StopMode.URGENT)
    assert rig.actuators.releases[-1] == (15.0, True)
    assert not rig.brain.done()

    await rig.clock.advance(5.0)
    error = rig.brain.exception()
    assert isinstance(error, ExceptionGroup)
    assert error.subgroup(OSError) is not None


async def test_a_service_that_fails_after_the_end_is_only_logged(
    make_rig: MakeRig, clock: FakeClock
) -> None:
    async def failing() -> None:
        await clock.sleep(60.0)
        raise OSError("broken socket")

    rig = await make_rig(services=(failing,))
    t0 = await rig.start()

    await rig.clock.advance(60.0)

    assert rig.status == MatchStatus(MatchState.FINISHED, (), t0)
    assert not rig.brain.done()  # it still shows the result


async def test_the_end_of_the_brain_releases_the_actuators_even_if_the_stop_fails(
    make_rig: MakeRig, fake_motion: FakeMotion, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken_stop(mode: StopMode) -> None:
        raise OSError("broken adapter")

    rig = await make_rig()
    await rig.clock.advance(1.0)
    monkeypatch.setattr(fake_motion, "stop", broken_stop)

    rig.brain.cancel()
    await rig.clock.advance(0)

    assert rig.brain.done()
    assert rig.actuators.releases == [(1.0, True)]


async def test_the_end_of_the_brain_stops_the_robot_without_waiting_for_anyone(
    make_rig: MakeRig, clock: FakeClock
) -> None:
    rig = await make_rig(services=(partial(stubborn, clock),))
    await rig.start()
    await rig.clock.advance(1.0)
    now = rig.clock.now()

    rig.brain.cancel()
    await rig.clock.advance(0.1)
    rig.assert_halted(now)
    assert not rig.brain.done()

    await rig.clock.advance(5.0)
    assert rig.brain.cancelled()
