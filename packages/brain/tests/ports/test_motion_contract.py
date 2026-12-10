"""Contract of the motion port (ADR 0010, ADR 0003), the same for every adapter.

Two boards join the harness fixture: the fake motor board on a fake clock, and the Teensy adapter
on the virtual Teensy (TODO 15.1, ADR 0016), in real time, Linux and WSL only. The simulated base
(TODO 11.2) joins them later. The virtual Teensy runs the firmware on the fictitious wheels of
simulation/plant.h: its tolerances are those of a control loop, not of ideal trapezoids.
"""

import asyncio
import math
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, replace

import pytest
import pytest_asyncio

from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.adapters.fake.motion import FakeMotion
from dvb_brain.domain.geometry import Pose, angle_diff
from dvb_brain.domain.motion import (
    ControlSettings,
    MotionState,
    MotionStatus,
    MoveCommand,
    MoveKind,
    StopMode,
)
from dvb_brain.ports.motion import MotionPort
from dvb_sim.virtual_teensy import VirtualTeensy
from dvb_usb_com import messages as wire

# The tasks are checked after advance() instead of awaited: a broken port fails an assertion
# instead of hanging the test.
pytestmark = pytest.mark.asyncio

START = Pose(0.5, 0.5, 0.0)
MAX_ACCEL = 1.0  # m/s², board setting: also the deceleration of a smooth stop

# Only the four limits count for the fake board.
FAKE_SETTINGS = ControlSettings(
    left_speed_kp=1.0,
    left_speed_ki=1.0,
    right_speed_kp=1.0,
    right_speed_ki=1.0,
    distance_kp=1.0,
    heading_kp=1.0,
    max_speed=1.0,
    max_accel=MAX_ACCEL,
    max_angular_speed=math.pi,
    max_angular_accel=2 * math.pi,
    position_tolerance=0.001,
    angle_tolerance=0.001,
    block_voltage=8.0,
    block_speed=0.01,
    block_time=0.5,
    push_voltage=4.0,
    loop_period=0.005,
)
_STOPS = {wire.StopMode.SMOOTH: StopMode.SMOOTH, wire.StopMode.URGENT: StopMode.URGENT}


@dataclass(frozen=True, slots=True)
class MotionHarness:
    port: MotionPort
    advance: Callable[[float], Awaitable[None]]  # let the time go by, fake or real
    settle: Callable[[], Awaitable[None]]  # until the board has what was sent
    kill_link: Callable[[], None]  # the board stops answering
    received_stops: Callable[[], list[StopMode]]  # what the board received
    received_heartbeats: Callable[[], int]
    received_speeds: Callable[[], list[float]]  # max_speed of each GOTO sent again
    start: Pose
    settings: ControlSettings  # received by the board at start-up (ADR 0003)
    speed: float  # m/s, max_speed of the moves of the tests
    tolerance: float  # m and rad, of a pose at the end of a move
    speed_tolerance: float  # m/s, of a measured speed
    braking_tolerance: float  # m, of a braking distance, from the last status before the stop
    coast: float  # m, covered from the last status until a status says STOPPED


@pytest_asyncio.fixture(params=["fake", "teensy"])
async def harness(request: pytest.FixtureRequest) -> AsyncIterator[MotionHarness]:
    if request.param == "fake":
        async with fake_harness() as harness:
            yield harness
    else:
        # the virtual Teensy, configured, with its heartbeat (tests/conftest.py)
        async with request.getfixturevalue("open_virtual_board")(START) as board:
            yield teensy_harness(board.teensy, board.port, board.settings)


@asynccontextmanager
async def fake_harness() -> AsyncIterator[MotionHarness]:
    clock = FakeClock()
    fake = FakeMotion(
        clock,
        pose=START,
        max_speed=FAKE_SETTINGS.max_speed,
        max_accel=FAKE_SETTINGS.max_accel,
        max_angular_speed=FAKE_SETTINGS.max_angular_speed,
        max_angular_accel=FAKE_SETTINGS.max_angular_accel,
        vbat=16.0,
        status_period=0.05,
    )
    task = asyncio.create_task(fake.run())
    yield MotionHarness(
        port=fake,
        advance=clock.advance,
        settle=lambda: clock.advance(0),
        kill_link=fake.silence,
        received_stops=lambda: [mode for _, mode in fake.stops],
        received_heartbeats=lambda: len(fake.heartbeats),
        received_speeds=lambda: list(fake.speed_changes),
        start=START,
        settings=FAKE_SETTINGS,
        speed=0.5,
        tolerance=1e-3,
        speed_tolerance=0.02,
        braking_tolerance=0.02,
        coast=0.01,
    )
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


def teensy_harness(
    teensy: VirtualTeensy, port: MotionPort, settings: ControlSettings
) -> MotionHarness:
    return MotionHarness(
        port=port,
        advance=asyncio.sleep,
        settle=lambda: asyncio.sleep(0.05),
        kill_link=teensy.unplug,
        received_stops=lambda: [
            _STOPS[m.mode] for m in teensy.received() if isinstance(m, wire.Stop)
        ],
        received_heartbeats=lambda: sum(isinstance(m, wire.Heartbeat) for m in teensy.received()),
        received_speeds=lambda: resent_speeds(teensy.received()),
        start=START,
        settings=settings,
        speed=0.4,
        tolerance=0.005,
        speed_tolerance=0.03,
        braking_tolerance=0.05,
        coast=0.05,
    )


def resent_speeds(received: list[wire.Message | wire.Print]) -> list[float]:
    """max_speed of each MOVE with the move_id of an earlier one: a GOTO sent again."""
    seen: set[int] = set()
    speeds: list[float] = []
    for message in received:
        if isinstance(message, wire.Move):
            if message.move_id in seen:
                speeds.append(message.max_speed)
            seen.add(message.move_id)
    return speeds


def last(harness: MotionHarness) -> MotionStatus:
    status = harness.port.status().get()
    assert status is not None
    return status


def assert_refused(call: Coroutine[object, object, object]) -> None:
    """Check that the call raises RuntimeError before its first await, so that nothing else
    runs in between; a call that waits fails instead of hanging."""
    task = asyncio.create_task(call, eager_start=True)
    if not task.done():
        task.cancel()
        pytest.fail("the call waits instead of being refused")
    assert isinstance(task.exception(), RuntimeError)


async def assert_returns(harness: MotionHarness, call: Coroutine[object, object, None]) -> None:
    """Check that the call returns without waiting for the board, and does not raise."""
    task = asyncio.create_task(call)
    await harness.advance(0)
    if not task.done():
        task.cancel()
        pytest.fail("the call waits for the board")
    task.result()


async def returned(harness: MotionHarness, call: Coroutine[object, object, bool]) -> bool:
    """Return what the call returns, checking that it does not wait for the board."""
    task = asyncio.create_task(call)
    await harness.advance(0)
    if not task.done():
        task.cancel()
        pytest.fail("the call waits for the board")
    return task.result()


async def wait_still(harness: MotionHarness) -> None:
    """Wait until the pose stops changing. A board says STOPPED once its setpoint stops; a real
    control loop may settle the robot a little longer (the virtual Teensy: 1.8 s after a cancelled
    move at 0.4 m/s), and a RESET_POSE sent meanwhile would never be confirmed (ADR 0020)."""
    pose, still = last(harness).pose, 0.0
    for _ in range(100):  # 5 s at most
        await harness.advance(0.05)
        if last(harness).pose != pose:
            pose, still = last(harness).pose, 0.0
        elif (still := still + 0.05) >= 0.3:
            return
    pytest.fail("the robot never got still")


def straight(harness: MotionHarness, distance: float, max_accel: float = 0.5) -> MoveCommand:
    return MoveCommand(
        MoveKind.STRAIGHT, distance=distance, max_speed=harness.speed, max_accel=max_accel
    )


def goto_ahead(harness: MotionHarness, distance: float) -> MoveCommand:
    """A GOTO to a point straight ahead: no turn before the line."""
    return MoveCommand(
        MoveKind.GOTO,
        x=harness.start.x + distance,
        y=harness.start.y,
        max_speed=harness.speed,
        max_accel=0.5,
    )


async def test_move_ends_arrived_at_the_target_with_a_new_move_id(harness: MotionHarness) -> None:
    first = asyncio.create_task(harness.port.move(straight(harness, 0.2)))
    await harness.advance(2.0)
    second = asyncio.create_task(harness.port.move(MoveCommand(MoveKind.ROTATE_BY, theta=0.5)))
    await harness.advance(2.0)

    assert (first.result().state, second.result().state) == (MotionState.ARRIVED,) * 2
    assert first.result().pose.x == pytest.approx(harness.start.x + 0.2, abs=harness.tolerance)
    expected_theta = harness.start.theta + 0.5
    assert second.result().pose.theta == pytest.approx(expected_theta, abs=harness.tolerance)
    assert second.result().move_id != first.result().move_id


async def test_a_second_move_is_refused_while_one_runs(harness: MotionHarness) -> None:
    first = asyncio.create_task(harness.port.move(straight(harness, 0.5)))
    await harness.advance(0.1)

    assert_refused(harness.port.move(straight(harness, 0.1)))

    await harness.advance(3.0)
    assert first.result().state is MotionState.ARRIVED


async def test_cancelling_move_stops_the_robot_short_of_the_target(harness: MotionHarness) -> None:
    task = asyncio.create_task(harness.port.move(straight(harness, 1.0)))
    await harness.advance(1.0)

    task.cancel()
    await harness.advance(1.0)

    assert task.cancelled()
    status = last(harness)
    assert status.state is MotionState.STOPPED
    assert status.v == pytest.approx(0.0, abs=harness.speed_tolerance)
    assert status.pose.x < harness.start.x + 0.9


async def test_smooth_stop_brakes_with_the_max_accel_of_the_board(harness: MotionHarness) -> None:
    # The move would brake over 0.5 m with its own max_accel; the stop uses the MAX_ACCEL setting
    # of the board, the deceleration of the safety zone (ADR 0003, ADR 0010).
    task = asyncio.create_task(harness.port.move(straight(harness, 2.0, max_accel=0.25)))
    await harness.advance(3.0)
    at_stop = last(harness)
    assert at_stop.v == pytest.approx(harness.speed, abs=harness.speed_tolerance)

    await harness.port.stop(StopMode.SMOOTH)
    await harness.advance(1.0)

    assert task.result().state is MotionState.STOPPED
    braking = task.result().pose.x - at_stop.pose.x
    expected = at_stop.v**2 / (2 * harness.settings.max_accel)
    assert braking == pytest.approx(expected, abs=harness.braking_tolerance)


async def test_urgent_stop_is_immediate_and_final(harness: MotionHarness) -> None:
    task = asyncio.create_task(harness.port.move(straight(harness, 1.0)))
    await harness.advance(1.5)
    at_stop = last(harness)

    await assert_returns(harness, harness.port.stop(StopMode.URGENT))
    await harness.advance(0.5)

    # STOPPED at once; on a real board the robot still rolls a little, motors free (ADR 0010)
    assert task.result().state is MotionState.STOPPED
    assert task.result().pose.x == pytest.approx(at_stop.pose.x, abs=harness.coast)
    assert last(harness).v == pytest.approx(0.0, abs=harness.speed_tolerance)
    assert_refused(harness.port.move(straight(harness, 0.1)))
    assert_refused(harness.port.reset_pose(harness.start))
    heartbeats = harness.received_heartbeats()
    await assert_returns(harness, harness.port.stop(StopMode.SMOOTH))
    await assert_returns(harness, harness.port.heartbeat())
    await harness.settle()
    assert harness.received_stops() == [StopMode.URGENT]  # nothing softens the urgent stop
    assert harness.received_heartbeats() > heartbeats  # the heartbeat goes on


async def test_a_move_cancelled_after_an_urgent_stop_sends_no_smooth_stop(
    harness: MotionHarness,
) -> None:
    task = asyncio.create_task(harness.port.move(straight(harness, 1.0)))
    await harness.advance(0.5)

    await assert_returns(harness, harness.port.stop(StopMode.URGENT))
    task.cancel()
    await harness.advance(0.1)

    assert harness.received_stops() == [StopMode.URGENT]


async def test_urgent_stop_is_recorded_before_its_first_await(harness: MotionHarness) -> None:
    stop = asyncio.create_task(harness.port.stop(StopMode.URGENT))
    await asyncio.sleep(0)  # the stop starts, and may not be over

    assert_refused(harness.port.move(straight(harness, 0.1)))
    await harness.advance(0.1)
    assert stop.done()


async def test_stop_and_heartbeat_never_raise_with_a_dead_link(harness: MotionHarness) -> None:
    task = asyncio.create_task(harness.port.move(straight(harness, 1.0)))
    await harness.advance(0.5)

    harness.kill_link()
    await assert_returns(harness, harness.port.heartbeat())
    await assert_returns(harness, harness.port.set_control_params(harness.settings))
    await assert_returns(harness, harness.port.stop(StopMode.SMOOTH))
    await assert_returns(harness, harness.port.stop(StopMode.URGENT))
    await harness.advance(0.5)
    task.cancel()  # move() does not see the dead link: the caller bounds its wait
    await harness.advance(0)

    assert task.cancelled()


async def test_set_control_params_returns_at_once_and_the_board_applies_them(
    harness: MotionHarness,
) -> None:
    slower = replace(harness.settings, max_speed=0.3)
    await assert_returns(harness, harness.port.set_control_params(slower))
    await harness.settle()

    # max_speed 0: the MAX_SPEED setting of the board (ADR 0003)
    task = asyncio.create_task(harness.port.move(replace(straight(harness, 1.5), max_speed=0.0)))
    await harness.advance(2.0)

    assert last(harness).configured
    assert last(harness).v == pytest.approx(0.3, abs=harness.speed_tolerance)
    task.cancel()
    await harness.advance(0)


async def test_reset_pose_waits_for_a_still_robot(harness: MotionHarness) -> None:
    new_pose = Pose(1.0, 1.0, math.pi / 2)
    task = asyncio.create_task(harness.port.move(straight(harness, 1.0)))
    await harness.advance(0)
    assert_refused(harness.port.reset_pose(new_pose))  # before any MOVING status
    await harness.advance(1.0)
    assert_refused(harness.port.reset_pose(new_pose))

    task.cancel()
    await harness.advance(0.1)
    assert last(harness).state is MotionState.MOVING  # still braking
    assert_refused(harness.port.reset_pose(new_pose))

    await wait_still(harness)
    reset = asyncio.create_task(harness.port.reset_pose(new_pose))
    await harness.advance(0)
    assert not reset.done()  # until a status shows the new pose

    await harness.advance(0.1)
    assert reset.done()
    reset.result()
    # reset_pose returned on a status that shows the new pose, within the float32 of the wire and
    # theta wrapped by the board (ADR 0003). A board that holds the robot still may move it by a
    # count of its encoders afterwards.
    pose = last(harness).pose
    assert (pose.x, pose.y) == pytest.approx((new_pose.x, new_pose.y), abs=harness.tolerance)
    assert angle_diff(pose.theta, new_pose.theta) == pytest.approx(0.0, abs=harness.tolerance)


async def test_reset_pose_is_refused_while_a_cancelled_move_brakes_unseen(
    harness: MotionHarness,
) -> None:
    # The fake board publishes no status between 0 and 0.04 s: the last one says STOPPED.
    task = asyncio.create_task(harness.port.move(straight(harness, 1.0, max_accel=5.0)))
    await harness.advance(0.04)

    task.cancel()
    await harness.advance(0)

    assert_refused(harness.port.reset_pose(harness.start))  # it brakes from 0.2 m/s for 0.2 s


async def test_set_max_speed_slows_the_running_goto_without_stopping(
    harness: MotionHarness,
) -> None:
    task = asyncio.create_task(harness.port.move(goto_ahead(harness, 2.0)))
    await harness.advance(2.0)
    assert last(harness).v == pytest.approx(harness.speed, abs=harness.speed_tolerance)

    assert await returned(harness, harness.port.set_max_speed(0.2))
    for _ in range(20):  # down to 0.2 m/s in less than 0.6 s at 0.5 m/s², never stopped
        await harness.advance(0.05)
        assert last(harness).state is MotionState.MOVING
        assert last(harness).v >= 0.2 - harness.speed_tolerance
    assert last(harness).v == pytest.approx(0.2, abs=harness.speed_tolerance)

    await harness.advance(7.0)
    result = task.result()
    assert result.state is MotionState.ARRIVED
    assert result.pose.x == pytest.approx(harness.start.x + 2.0, abs=harness.tolerance)


async def test_set_max_speed_needs_a_running_goto(harness: MotionHarness) -> None:
    assert not await returned(harness, harness.port.set_max_speed(0.2))

    # STRAIGHT is relative: sent again, it would start over from the measured pose (ADR 0003)
    task = asyncio.create_task(harness.port.move(straight(harness, 0.5)))
    await harness.advance(0.5)
    assert not await returned(harness, harness.port.set_max_speed(0.2))

    await harness.advance(2.0)
    assert task.result().state is MotionState.ARRIVED
    assert task.result().pose.x == pytest.approx(harness.start.x + 0.5, abs=harness.tolerance)


async def test_set_max_speed_never_starts_a_stopped_goto_again(harness: MotionHarness) -> None:
    task = asyncio.create_task(harness.port.move(goto_ahead(harness, 2.0)))
    await harness.advance(1.0)
    await harness.port.stop(StopMode.SMOOTH)

    assert not await returned(harness, harness.port.set_max_speed(0.2))
    await harness.advance(1.0)
    assert task.result().state is MotionState.STOPPED
    stopped = task.result().pose

    await harness.advance(1.0)
    # never on towards the target; a real board may pull the robot back onto its stopped setpoint
    assert last(harness).pose.x < stopped.x + harness.tolerance

    await assert_returns(harness, harness.port.stop(StopMode.URGENT))
    assert not await returned(harness, harness.port.set_max_speed(0.2))


async def test_set_max_speed_is_false_once_the_goto_has_ended(harness: MotionHarness) -> None:
    task = asyncio.create_task(harness.port.move(goto_ahead(harness, 0.5)))
    await harness.advance(3.0)
    assert task.result().state is MotionState.ARRIVED

    assert not await returned(harness, harness.port.set_max_speed(0.2))


async def test_set_max_speed_never_goes_above_the_speed_of_the_goto(
    harness: MotionHarness,
) -> None:
    # Sent again faster, a GOTO backwards would go over reverse_max_speed (ADR 0014, ADR 0015)
    task = asyncio.create_task(harness.port.move(goto_ahead(harness, 2.0)))
    await harness.advance(2.0)

    assert await returned(harness, harness.port.set_max_speed(0.8))
    await harness.advance(0.5)

    assert harness.received_speeds() == []  # already at its own speed: nothing to send
    assert last(harness).v == pytest.approx(harness.speed, abs=harness.speed_tolerance)
    task.cancel()
    await harness.advance(0)


async def test_set_max_speed_none_gives_the_goto_its_speed_back(harness: MotionHarness) -> None:
    task = asyncio.create_task(harness.port.move(goto_ahead(harness, 3.0)))
    await harness.advance(2.0)
    assert await returned(harness, harness.port.set_max_speed(0.2))
    await harness.advance(1.0)
    assert last(harness).v == pytest.approx(0.2, abs=harness.speed_tolerance)

    assert await returned(harness, harness.port.set_max_speed(None))
    await harness.advance(1.0)

    assert last(harness).v == pytest.approx(harness.speed, abs=harness.speed_tolerance)
    assert harness.received_speeds() == pytest.approx([0.2, harness.speed])  # float32 on a wire
    task.cancel()
    await harness.advance(0)


async def test_set_max_speed_sends_nothing_when_the_speed_does_not_change(
    harness: MotionHarness,
) -> None:
    # Each MOVE resets the block detection of the board (ADR 0010)
    task = asyncio.create_task(harness.port.move(goto_ahead(harness, 2.0)))
    await harness.advance(1.0)

    assert await returned(harness, harness.port.set_max_speed(None))
    assert await returned(harness, harness.port.set_max_speed(0.3))
    assert await returned(harness, harness.port.set_max_speed(0.3))
    await harness.settle()

    assert harness.received_speeds() == pytest.approx([0.3])
    task.cancel()
    await harness.advance(0)


async def test_set_max_speed_bounds_nothing_on_a_goto_at_the_board_limit(
    harness: MotionHarness,
) -> None:
    # max_speed 0 is the board limit: a step goes through, None gives the board limit back
    cmd = replace(goto_ahead(harness, 3.0), max_speed=0.0)
    task = asyncio.create_task(harness.port.move(cmd))
    await harness.advance(1.0)

    assert await returned(harness, harness.port.set_max_speed(0.3))
    assert await returned(harness, harness.port.set_max_speed(None))
    await harness.settle()

    assert harness.received_speeds() == pytest.approx([0.3, 0.0])
    task.cancel()
    await harness.advance(0)


@pytest.mark.parametrize("max_speed", [0.0, -0.1, math.nan, math.inf])
async def test_set_max_speed_refuses_a_speed_the_board_would_not_apply(
    harness: MotionHarness, max_speed: float
) -> None:
    # 0 or less: the board limit; not finite: the board ignores the MOVE (ADR 0003)
    task = asyncio.create_task(harness.port.move(goto_ahead(harness, 1.0)))
    await harness.advance(0.5)

    with pytest.raises(ValueError, match="max_speed"):
        await harness.port.set_max_speed(max_speed)
    task.cancel()
    await harness.advance(0)


async def test_current_move_is_the_command_of_the_running_move(harness: MotionHarness) -> None:
    # The avoidance points the zone of a straight line that starts from rest with it (TODO 6.1)
    assert harness.port.current_move() is None
    cmd = goto_ahead(harness, 2.0)
    task = asyncio.create_task(harness.port.move(cmd))
    await harness.advance(0.5)
    assert harness.port.current_move() == cmd

    assert await returned(harness, harness.port.set_max_speed(0.2))
    assert harness.port.current_move() == replace(cmd, max_speed=0.2)

    task.cancel()
    await harness.advance(0)
    assert harness.port.current_move() is None
