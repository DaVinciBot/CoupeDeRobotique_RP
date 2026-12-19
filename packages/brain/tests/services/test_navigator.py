"""The navigator on the fake motor board, the fake lidar and the fake clock (TODO 5.4, 6.3).

The fake board starts at START_POSE of tests/conftest.py, on the empty table of the template
edition. The avoidance runs (tests/services/conftest.py), and the opponents of the world model
are the tracks the test scripts in the fake lidar (ADR 0014, ADR 0015).
"""

import asyncio
import math
from collections.abc import AsyncIterator, Coroutine
from contextlib import suppress
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

import pytest
import pytest_asyncio
from shapely import LineString, Point, box

from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.adapters.fake.lidar import FakeLidar, TrackScript
from dvb_brain.adapters.fake.motion import FakeMotion
from dvb_brain.domain.arena import Arena, Side
from dvb_brain.domain.geometry import Pose, Vec2
from dvb_brain.domain.motion import MotionState, MotionStatus, MoveCommand, MoveKind, StopMode
from dvb_brain.domain.motion_plan import Border
from dvb_brain.domain.navmap import NavigationSettings
from dvb_brain.domain.planner import Path
from dvb_brain.domain.robot import RobotGeometry
from dvb_brain.domain.safety_zone import AvoidanceSettings
from dvb_brain.domain.strategy_model import Move, MoveMode, Tolerance
from dvb_brain.domain.world import Construction, Track, TrackSet, WorldModel
from dvb_brain.ports.watch import Watch
from dvb_brain.services.avoidance import Avoidance, AvoidanceStatus, ObstacleStop, StopCause
from dvb_brain.services.navigator import Navigator, NavResult

pytestmark = pytest.mark.asyncio

SPEED = 0.5  # m/s, max speed of the steps
DEADLINE = 20.0  # s, far beyond every move of these tests
LIDAR_PERIOD = 0.1  # s, of the fake lidar in tests/conftest.py


def target(
    x: float, y: float, theta: float | None = None, mode: MoveMode = MoveMode.FORWARD
) -> Move:
    return Move(Vec2(x, y), theta, SPEED, mode, Tolerance(position=0.02, angle=math.radians(3)))


async def run[T](clock: FakeClock, coroutine: Coroutine[Any, Any, T], dt: float = DEADLINE) -> T:
    """Run coroutine while the clock moves dt seconds on; it must be over by then."""
    task = asyncio.create_task(coroutine)
    await clock.advance(dt)
    return task.result()


def last(motion: FakeMotion) -> MotionStatus:
    status = motion.status().get()
    assert status is not None
    return status


def assert_pose(pose: Pose, x: float, y: float, theta: float) -> None:
    assert (pose.x, pose.y, pose.theta) == pytest.approx((x, y, theta), abs=1e-6)


def lines(start: Pose, moves: list[MoveCommand]) -> list[LineString]:
    points = [(start.x, start.y), *((move.x, move.y) for move in moves)]
    return [LineString([a, b]) for a, b in pairwise(points)]


# go_to


async def test_goes_straight_to_the_target_and_turns_to_its_heading(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    result = await run(clock, navigator.go_to(target(1.25, 0.25, math.pi / 2), DEADLINE))

    assert result is NavResult.ARRIVED
    assert fake_motion.moves == [
        MoveCommand(
            MoveKind.GOTO, x=1.25, y=0.25, theta=math.pi / 2, max_speed=SPEED, has_heading=True
        )
    ]
    assert_pose(last(fake_motion).pose, 1.25, 0.25, math.pi / 2)


async def test_goes_around_an_opponent_of_the_world(
    clock: FakeClock,
    fake_motion: FakeMotion,
    fake_lidar: FakeLidar,
    navigator: Navigator,
    geometry: RobotGeometry,
) -> None:
    start = Pose(0.25, 0.25, 0.0)
    opponent = Track(id=1, center=Vec2(0.75, 0.25), radius=0.1, velocity=Vec2(0, 0), confirmed=True)
    fake_lidar.tracks_at = lambda _now: (opponent,)

    result = await run(clock, navigator.go_to(target(1.25, 0.25), DEADLINE))

    assert result is NavResult.ARRIVED
    assert len(fake_motion.moves) >= 2
    for line in lines(start, fake_motion.moves):
        assert line.distance(Point(0.75, 0.25)) >= opponent.radius + geometry.radius
    end = last(fake_motion).pose
    assert (end.x, end.y) == pytest.approx((1.25, 0.25))


async def test_goes_around_a_forbidden_zone_of_the_rules(
    clock: FakeClock,
    fake_motion: FakeMotion,
    navigator: Navigator,
    rules: Any,
    geometry: RobotGeometry,
) -> None:
    zone = box(0.6, 0.0, 0.9, 0.6)
    rules.forbidden = (zone,)

    result = await run(clock, navigator.go_to(target(1.25, 0.25), DEADLINE))

    assert result is NavResult.ARRIVED
    for line in lines(Pose(0.25, 0.25, 0.0), fake_motion.moves):
        assert line.distance(zone) >= geometry.radius


async def test_plans_around_a_construction_added_after_its_start(
    clock: FakeClock,
    fake_motion: FakeMotion,
    navigator: Navigator,
    world: WorldModel,
    geometry: RobotGeometry,
) -> None:
    wall = box(0.6, 0.0, 0.9, 0.6)
    world.add_construction(Construction("wall", wall), stamp=0.0)

    result = await run(clock, navigator.go_to(target(1.25, 0.25), DEADLINE))

    assert result is NavResult.ARRIVED
    for line in lines(Pose(0.25, 0.25, 0.0), fake_motion.moves):
        assert line.distance(wall) >= geometry.radius


async def test_a_track_on_our_construction_is_not_an_opponent_to_plan_around(
    clock: FakeClock,
    fake_motion: FakeMotion,
    fake_lidar: FakeLidar,
    navigator: Navigator,
    world: WorldModel,
) -> None:
    # The lidar sees our block next to the target: the avoidance masks its track, so does the
    # navigator (ADR 0015); as an opponent, it would cover the target
    world.add_construction(Construction("block", box(1.45, 0.2, 1.55, 0.3)), stamp=0.0)
    on_it = Track(id=1, center=Vec2(1.5, 0.25), radius=0.05, velocity=Vec2(0, 0), confirmed=True)
    fake_lidar.tracks_at = lambda _now: (on_it,)

    result = await run(clock, navigator.go_to(target(1.25, 0.25), DEADLINE))

    assert result is NavResult.ARRIVED


async def test_a_target_in_an_opponent_has_no_path_and_nothing_moves(
    clock: FakeClock, fake_motion: FakeMotion, fake_lidar: FakeLidar, navigator: Navigator
) -> None:
    # Before any stop by the avoidance: no path, not blocked by an opponent (TODO 6.3)
    opponent = Track(id=1, center=Vec2(1.25, 0.25), radius=0.1, velocity=Vec2(0, 0), confirmed=True)
    fake_lidar.tracks_at = lambda _now: (opponent,)

    result = await run(clock, navigator.go_to(target(1.25, 0.25), DEADLINE))

    assert result is NavResult.NO_PATH
    assert fake_motion.moves == []


async def test_times_out_at_the_deadline_and_stops_the_robot(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    result = await run(clock, navigator.go_to(target(2.5, 0.25), deadline=1.0), dt=1.0)

    assert result is NavResult.TIMEOUT
    assert fake_motion.stops == [(1.0, StopMode.SMOOTH)]
    await clock.advance(1.0)
    assert last(fake_motion).state is MotionState.STOPPED


async def test_a_deadline_already_over_sends_nothing(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    await clock.advance(1.0)

    result = await run(clock, navigator.go_to(target(1.25, 0.25), deadline=clock.now()))

    assert result is NavResult.TIMEOUT
    assert fake_motion.moves == []


async def test_a_blocked_move_is_a_motion_fault(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    fake_motion.block_after(0.2)

    result = await run(clock, navigator.go_to(target(1.25, 0.25), DEADLINE))

    assert result is NavResult.MOTION_FAULT
    assert len(fake_motion.moves) == 1


async def test_a_missed_arrival_is_corrected_towards_the_absolute_target(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    fake_motion.miss_next_gotos(1, Vec2(0.03, 0.0))

    result = await run(clock, navigator.go_to(target(1.25, 0.25, math.pi / 2), DEADLINE))

    assert result is NavResult.ARRIVED
    assert [(move.x, move.y) for move in fake_motion.moves] == [(1.25, 0.25), (1.25, 0.25)]
    assert_pose(last(fake_motion).pose, 1.25, 0.25, math.pi / 2)


async def test_a_second_miss_is_a_motion_fault_after_one_correction_only(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    fake_motion.miss_next_gotos(3, Vec2(0.03, 0.0))

    result = await run(clock, navigator.go_to(target(1.25, 0.25), DEADLINE))

    assert result is NavResult.MOTION_FAULT
    assert len(fake_motion.moves) == 2


async def test_a_robot_already_there_does_not_move(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    result = await run(clock, navigator.go_to(target(0.26, 0.25, 0.01), DEADLINE))

    assert result is NavResult.ARRIVED
    assert fake_motion.moves == []


async def test_only_the_heading_is_corrected_on_the_spot(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    result = await run(clock, navigator.go_to(target(0.26, 0.25, math.pi / 2), DEADLINE))

    assert result is NavResult.ARRIVED
    assert fake_motion.moves == [MoveCommand(MoveKind.ROTATE_TO, theta=math.pi / 2)]


async def test_reverse_backs_up_the_end_of_a_long_line_only(
    clock: FakeClock,
    fake_motion: FakeMotion,
    navigator: Navigator,
    navigation_settings: NavigationSettings,
) -> None:
    result = await run(clock, navigator.go_to(target(1.25, 0.25, mode=MoveMode.REVERSE), DEADLINE))

    assert result is NavResult.ARRIVED
    forward, backward = fake_motion.moves
    assert (forward.x, forward.y, forward.reverse) == pytest.approx((0.95, 0.25, False))
    assert (backward.x, backward.y, backward.reverse) == (1.25, 0.25, True)
    assert backward.max_speed == navigation_settings.reverse_max_speed
    assert_pose(last(fake_motion).pose, 1.25, 0.25, math.pi)


async def test_a_cancelled_go_to_lets_the_next_one_start_once_the_robot_is_still(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    # The end of the match cancels the step, then sends the robot home at once (TODO 7.4).
    step = asyncio.create_task(navigator.go_to(target(2.5, 0.25), DEADLINE))
    await clock.advance(1.0)
    step.cancel()
    await clock.advance(0)
    assert step.cancelled()

    result = await run(clock, navigator.go_to(target(0.5, 1.0), DEADLINE))

    assert result is NavResult.ARRIVED
    assert fake_motion.stops == [(1.0, StopMode.SMOOTH)]
    assert (last(fake_motion).pose.x, last(fake_motion).pose.y) == pytest.approx((0.5, 1.0))


async def test_a_go_to_after_a_cancelled_one_reads_the_pose_once_the_robot_is_still(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    # Cancelled 1 s after its start, at 0.5 m/s and x = 0.625 m: the robot brakes to x = 0.75 m
    # (1 m/s²). It starts once the avoidance has seen the lidar, at its next scan.
    await clock.advance(0.1)
    step = asyncio.create_task(navigator.go_to(target(2.5, 0.25), DEADLINE))
    await clock.advance(1.0)
    step.cancel()

    result = await run(clock, navigator.go_to(target(0.75, 0.25), DEADLINE))

    assert result is NavResult.ARRIVED
    assert len(fake_motion.moves) == 1  # already there once still: no second move


# Path to a goal, for the estimate of the return (TODO 7.4)


async def test_path_to_leaves_the_opponents_out(world: WorldModel, navigator: Navigator) -> None:
    # An opponent moves: the return time is estimated on the map alone (ADR 0019)
    opponent = Track(1, Vec2(0.75, 0.25), 0.1, Vec2(0.0, 0.0), confirmed=False)
    world.update_tracks(TrackSet(0.0, (opponent,)))

    path = navigator.path_to(Vec2(0.25, 0.25), Vec2(1.25, 0.25))

    assert path == Path((Vec2(0.25, 0.25), Vec2(1.25, 0.25)))


async def test_path_to_goes_round_the_forbidden_zones(navigator: Navigator, rules: Any) -> None:
    rules.forbidden = (box(0.6, 0.0, 0.9, 0.5),)

    path = navigator.path_to(Vec2(0.25, 0.25), Vec2(1.25, 0.25))

    assert isinstance(path, Path) and len(path.points) > 2


# Push and recalibration


async def test_push_until_blocked_ends_on_contact_slowly_when_backwards(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    fake_motion.block_after(0.05)

    status = await run(clock, navigator.push_until_blocked(-0.2, DEADLINE))

    assert status is not None
    assert status.state is MotionState.BLOCKED
    assert fake_motion.moves == [
        MoveCommand(MoveKind.PUSH_UNTIL_BLOCKED, distance=-0.2, max_speed=0.2)
    ]


async def test_push_until_blocked_ends_arrived_without_contact(
    clock: FakeClock, navigator: Navigator
) -> None:
    status = await run(clock, navigator.push_until_blocked(0.1, DEADLINE))

    assert status is not None
    assert status.state is MotionState.ARRIVED


@pytest.mark.parametrize("distance", [0.0, math.nan, -0.31])
async def test_push_until_blocked_refuses_a_push_the_board_ignores_or_too_long_backwards(
    navigator: Navigator, distance: float
) -> None:
    with pytest.raises(ValueError, match="distance"):
        await navigator.push_until_blocked(distance, DEADLINE)


async def test_straight_moves_in_a_line_at_the_speed_of_the_action(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    status = await run(clock, navigator.straight(0.1, 0.1, DEADLINE))

    assert status is not None
    assert status.state is MotionState.ARRIVED
    assert fake_motion.moves == [MoveCommand(MoveKind.STRAIGHT, distance=0.1, max_speed=0.1)]
    assert_pose(status.pose, 0.35, 0.25, 0.0)


async def test_straight_backs_up_within_the_reverse_limits(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    status = await run(clock, navigator.straight(-0.2, 0.2, DEADLINE))

    assert status is not None
    assert status.state is MotionState.ARRIVED
    assert_pose(status.pose, 0.05, 0.25, 0.0)


@pytest.mark.parametrize(
    ("distance", "max_speed", "match"),
    [
        (0.0, 0.1, "distance"),
        (math.nan, 0.1, "distance"),
        (-0.31, 0.1, "distance"),  # backwards, the lidar sees nothing (ADR 0014)
        (0.1, 0.0, "max_speed"),  # 0 would be the board limit: the action chooses a low speed
        (0.1, math.nan, "max_speed"),
        (-0.1, 0.21, "max_speed"),
    ],
)
async def test_straight_refuses_a_move_out_of_its_limits(
    fake_motion: FakeMotion, navigator: Navigator, distance: float, max_speed: float, match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        await navigator.straight(distance, max_speed, DEADLINE)
    assert fake_motion.moves == []


@pytest.mark.parametrize(
    ("border", "start", "contact", "expected"),
    [
        # The odometry says x = 0.13 m at contact: the border says x = rear
        (Border.X_MIN, Pose(0.25, 0.25, 0.0), 0.12, Pose(0.1, 0.25, 0.0)),
        # The odometry says y = 1.92 m at contact: the border says y = depth - rear
        (Border.Y_MAX, Pose(0.25, 1.8, 0.0), 0.12, Pose(0.25, 1.9, -math.pi / 2)),
    ],
)
async def test_recalibrate_sets_the_pose_given_by_the_border(
    clock: FakeClock,
    fake_motion: FakeMotion,
    navigator: Navigator,
    border: Border,
    start: Pose,
    contact: float,
    expected: Pose,
) -> None:
    await run(clock, fake_motion.reset_pose(start), 0.1)
    fake_motion.block_pushes_after(contact)

    result = await run(clock, navigator.recalibrate(border, 0.05, DEADLINE))

    assert result is NavResult.ARRIVED
    assert_pose(last(fake_motion).pose, expected.x, expected.y, expected.theta)


async def test_recalibrate_refuses_a_contact_far_from_the_border(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    # The rear is 0.15 m from the border: something else stops it after 0.09 m (TODO 8.1)
    fake_motion.block_pushes_after(0.09)

    result = await run(clock, navigator.recalibrate(Border.X_MIN, 0.05, DEADLINE))

    assert result is NavResult.MOTION_FAULT
    assert_pose(last(fake_motion).pose, 0.16, 0.25, 0.0)  # the odometry is kept


async def test_recalibrate_without_contact_keeps_the_odometry(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    result = await run(clock, navigator.recalibrate(Border.X_MIN, 0.05, DEADLINE))

    assert result is NavResult.MOTION_FAULT
    # It pushed to the border, 0.15 m away, and max_error beyond: no further
    assert_pose(last(fake_motion).pose, 0.05, 0.25, 0.0)


async def test_recalibrate_does_not_move_when_the_border_is_out_of_reach(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    # 1.65 m to push: far over reverse_max_distance, the lidar sees nothing behind (ADR 0014)
    result = await run(clock, navigator.recalibrate(Border.Y_MAX, 0.05, DEADLINE))

    assert result is NavResult.MOTION_FAULT
    assert fake_motion.moves == []


async def test_set_pose_sets_the_pose_of_a_robot_that_does_not_move(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    result = await run(clock, navigator.set_pose(Pose(1.0, 0.5, 0.3), DEADLINE), 0.2)

    assert result is NavResult.ARRIVED
    assert_pose(last(fake_motion).pose, 1.0, 0.5, 0.3)


async def test_set_pose_waits_for_the_end_of_the_braking_of_a_cancelled_move(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    move = asyncio.create_task(navigator.go_to(target(1.25, 0.25), DEADLINE))
    await clock.advance(0.52)  # between two statuses
    move.cancel()
    await clock.advance(0)

    result = await run(clock, navigator.set_pose(Pose(1.0, 0.5, 0.3), DEADLINE), 2.0)

    assert result is NavResult.ARRIVED
    assert_pose(last(fake_motion).pose, 1.0, 0.5, 0.3)


async def test_set_pose_does_not_trust_the_status_from_before_a_cancelled_move(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    await clock.advance(0.11)  # the last status, at 0.10 s, says STOPPED
    move = asyncio.create_task(navigator.go_to(target(1.25, 0.25), DEADLINE))
    await clock.advance(0.03)  # it moves, and no status has shown it
    move.cancel()
    await clock.advance(0)
    assert last(fake_motion).state is MotionState.STOPPED

    result = await run(clock, navigator.set_pose(Pose(1.0, 0.5, 0.3), DEADLINE), 2.0)

    assert result is NavResult.ARRIVED


async def test_set_pose_gives_up_at_the_deadline_on_a_silent_board(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    fake_motion.silence()

    result = await run(clock, navigator.set_pose(Pose(1.0, 0.5, 0.3), 1.0), 1.0)

    assert result is NavResult.TIMEOUT


@pytest.mark.parametrize("deadline", [math.inf, math.nan])
@pytest.mark.parametrize(
    "call", ["go_to", "push_until_blocked", "straight", "recalibrate", "set_pose"]
)
async def test_a_deadline_that_is_not_finite_is_refused(
    fake_motion: FakeMotion, navigator: Navigator, call: str, deadline: float
) -> None:
    # On the robot, the clock would wait for ever (ADR 0010: no wait without a bound).
    with pytest.raises(ValueError, match="deadline"):
        match call:
            case "go_to":
                await navigator.go_to(target(1.25, 0.25), deadline)
            case "push_until_blocked":
                await navigator.push_until_blocked(-0.1, deadline)
            case "straight":
                await navigator.straight(0.1, 0.1, deadline)
            case "set_pose":
                await navigator.set_pose(Pose(1.0, 0.5, 0.3), deadline)
            case _:
                await navigator.recalibrate(Border.X_MIN, 0.05, deadline)
    assert fake_motion.moves == []


# Avoidance (TODO 6.3): the robot starts at (0.25, 1.1), facing +x, and goes to (2.25, 1.1)

ROW = Pose(0.25, 1.1, 0.0)


@dataclass
class Recorder:
    """The statuses of the motor board and of the avoidance, and the gaps to the opponents."""

    motion: list[MotionStatus] = field(default_factory=list[MotionStatus])
    avoidance: list[AvoidanceStatus] = field(default_factory=list[AvoidanceStatus])
    gaps: list[float] = field(default_factory=list[float])  # m, between robot and opponent discs

    def stops(self) -> list[ObstacleStop]:
        """The stops of the avoidance, each once, in order."""
        stops: list[ObstacleStop] = []
        for status in self.avoidance:
            if status.last_stop is not None and status.last_stop not in stops:
                stops.append(status.last_stop)
        return stops

    def first_moving(self, move_id: int) -> float:
        """Time when the board first showed the move move_id, or a later one, MOVING."""
        return next(
            s.teensy_time
            for s in self.motion
            if s.move_id >= move_id and s.state is MotionState.MOVING
        )


@pytest_asyncio.fixture
async def recorder(
    clock: FakeClock, fake_motion: FakeMotion, avoidance: Avoidance
) -> AsyncIterator[Recorder]:
    recorder = Recorder()

    async def record[T](watch: Watch[T], values: list[T]) -> None:
        while True:
            value = await watch.wait_next(1.0)
            if value is not None:
                values.append(value)

    tasks = [
        asyncio.create_task(record(fake_motion.status(), recorder.motion)),
        asyncio.create_task(record(avoidance.status(), recorder.avoidance)),
    ]
    yield recorder
    for task in tasks:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


async def place(clock: FakeClock, motion: FakeMotion, pose: Pose) -> None:
    reset = asyncio.create_task(motion.reset_pose(pose))
    await clock.advance(0.1)
    assert reset.done()


def robot(motion: FakeMotion) -> Pose:
    status = motion.status().get()
    assert status is not None
    return status.pose


def opponent_at(x: float, y: float) -> Track:
    return Track(id=7, center=Vec2(x, y), radius=0.1, velocity=Vec2(0.0, 0.0), confirmed=True)


def watched(
    motion: FakeMotion, recorder: Recorder, geometry: RobotGeometry, script: TrackScript
) -> TrackScript:
    """The script, recording at each scan the gap between the robot and each opponent."""

    def tracks_at(now: float) -> tuple[Track, ...] | None:
        tracks = script(now)
        here = robot(motion).position
        for track in tracks or ():
            recorder.gaps.append((track.center - here).norm() - track.radius - geometry.radius)
        return tracks

    return tracks_at


async def test_waits_for_an_opponent_that_crosses_then_goes_on(
    clock: FakeClock,
    fake_motion: FakeMotion,
    fake_lidar: FakeLidar,
    navigator: Navigator,
    recorder: Recorder,
    geometry: RobotGeometry,
    avoidance_settings: AvoidanceSettings,
) -> None:
    await place(clock, fake_motion, ROW)
    # It crosses the way at x = 1.3 m from y = 0.3 m at 1 m/s, from 1 s on
    fake_lidar.tracks_at = watched(
        fake_motion,
        recorder,
        geometry,
        lambda now: (opponent_at(1.3, 0.3 + now - 1.0),) if 1.0 <= now < 2.6 else (),
    )

    result = await run(clock, navigator.go_to(target(2.25, 1.1), clock.now() + DEADLINE))

    assert result is NavResult.ARRIVED
    [stop] = recorder.stops()
    assert stop.cause is StopCause.OBSTACLE
    # Back on its way once the opponent has left, before the end of the wait
    assert recorder.first_moving(stop.move_id + 1) - stop.stamp < avoidance_settings.wait
    assert min(recorder.gaps) > 0.0


async def test_an_opponent_still_on_the_target_blocks_the_robot_after_the_wait(
    clock: FakeClock,
    fake_motion: FakeMotion,
    fake_lidar: FakeLidar,
    navigator: Navigator,
    recorder: Recorder,
    geometry: RobotGeometry,
    avoidance_settings: AvoidanceSettings,
) -> None:
    await place(clock, fake_motion, ROW)
    fake_lidar.tracks_at = watched(
        fake_motion,
        recorder,
        geometry,
        lambda now: (opponent_at(2.25, 1.1),) if now >= 1.0 else (),
    )
    task = asyncio.create_task(navigator.go_to(target(2.25, 1.1), clock.now() + DEADLINE))
    await clock.advance(DEADLINE)

    assert task.result() is NavResult.BLOCKED_BY_OPPONENT
    [stop] = recorder.stops()
    assert len(fake_motion.moves) == 1  # no path once the wait is over
    assert recorder.avoidance[-1].stamp >= stop.stamp + avoidance_settings.wait
    assert min(recorder.gaps) > 0.0


async def test_goes_around_an_opponent_that_stays_on_the_way(
    clock: FakeClock,
    fake_motion: FakeMotion,
    fake_lidar: FakeLidar,
    navigator: Navigator,
    recorder: Recorder,
    geometry: RobotGeometry,
) -> None:
    await place(clock, fake_motion, ROW)
    fake_lidar.tracks_at = watched(
        fake_motion,
        recorder,
        geometry,
        lambda now: (opponent_at(1.3, 1.1),) if now >= 1.0 else (),
    )

    result = await run(clock, navigator.go_to(target(2.25, 1.1), clock.now() + DEADLINE))

    assert result is NavResult.ARRIVED
    assert len(recorder.stops()) == 1  # the way around keeps it out of the safety zone
    assert len(fake_motion.moves) >= 3
    assert min(recorder.gaps) > 0.0


async def test_an_opponent_that_follows_the_robot_does_not_stop_it(
    clock: FakeClock,
    fake_motion: FakeMotion,
    fake_lidar: FakeLidar,
    navigator: Navigator,
    recorder: Recorder,
    geometry: RobotGeometry,
) -> None:
    await place(clock, fake_motion, ROW)
    fake_lidar.tracks_at = watched(
        fake_motion,
        recorder,
        geometry,
        lambda _now: (opponent_at(robot(fake_motion).x - 0.45, 1.1),),
    )

    result = await run(clock, navigator.go_to(target(2.25, 1.1), clock.now() + DEADLINE))

    assert result is NavResult.ARRIVED
    assert recorder.stops() == []
    assert fake_motion.stops == []


async def test_gives_up_at_the_third_stop_by_an_opponent(
    clock: FakeClock,
    fake_motion: FakeMotion,
    fake_lidar: FakeLidar,
    navigator: Navigator,
    recorder: Recorder,
    avoidance_settings: AvoidanceSettings,
) -> None:
    await place(clock, fake_motion, ROW)

    def cuts_in(_now: float) -> tuple[Track, ...]:
        """An opponent that cuts in front of the robot whenever it drives, and leaves."""
        status = fake_motion.status().get()
        if status is None or status.v == 0.0:
            return ()
        ahead = status.pose.position + status.pose.heading_vector * 0.4
        return (opponent_at(ahead.x, ahead.y),)

    fake_lidar.tracks_at = cuts_in

    result = await run(clock, navigator.go_to(target(2.25, 1.1), clock.now() + DEADLINE))

    assert result is NavResult.BLOCKED_BY_OPPONENT
    assert len(recorder.stops()) == avoidance_settings.max_stops
    assert len(fake_motion.moves) == avoidance_settings.max_stops


async def test_a_stop_from_elsewhere_after_a_stop_by_the_avoidance_is_a_motion_fault(
    clock: FakeClock,
    fake_motion: FakeMotion,
    fake_lidar: FakeLidar,
    navigator: Navigator,
    recorder: Recorder,
) -> None:
    await place(clock, fake_motion, ROW)
    fake_lidar.tracks_at = lambda now: (
        (opponent_at(1.3, 0.3 + now - 1.0),) if 1.0 <= now < 2.6 else ()
    )
    task = asyncio.create_task(navigator.go_to(target(2.25, 1.1), clock.now() + DEADLINE))
    # The robot goes on after the stop by the avoidance; then something else stops it
    while not any(s.move_id > stop.move_id for stop in recorder.stops() for s in recorder.motion):
        await clock.advance(LIDAR_PERIOD)
    await fake_motion.stop(StopMode.SMOOTH)
    await clock.advance(DEADLINE)

    assert task.result() is NavResult.MOTION_FAULT
    assert len(recorder.stops()) == 1


async def test_a_blocked_move_is_a_motion_fault_even_if_the_avoidance_stopped_it(
    clock: FakeClock,
    fake_motion: FakeMotion,
    world: WorldModel,
    arena: Arena,
    rules: Any,
    geometry: RobotGeometry,
    navigation_settings: NavigationSettings,
    avoidance_settings: AvoidanceSettings,
) -> None:
    # The avoidance stops the first move, which ends BLOCKED all the same: the wheels hit
    # something, it is not a stop by the avoidance
    avoidance = Watch[AvoidanceStatus](clock)
    stop = ObstacleStop(move_id=1, stamp=0.0, cause=StopCause.OBSTACLE, tracks=())
    avoidance.set(AvoidanceStatus(stamp=0.0, lidar_alive=True, last_stop=stop))
    navigator = Navigator(
        fake_motion,
        clock,
        world,
        arena,
        Side.BLUE,
        rules,
        geometry,
        navigation_settings,
        avoidance,
        avoidance_settings,
    )
    fake_motion.block_after(0.2)

    result = await run(clock, navigator.go_to(target(1.25, 0.25), DEADLINE))

    assert result is NavResult.MOTION_FAULT
    assert last(fake_motion).state is MotionState.BLOCKED
    assert last(fake_motion).move_id == stop.move_id


async def test_stops_while_the_lidar_is_mute_and_goes_on_when_it_comes_back(
    clock: FakeClock,
    fake_motion: FakeMotion,
    fake_lidar: FakeLidar,
    navigator: Navigator,
    recorder: Recorder,
) -> None:
    await place(clock, fake_motion, ROW)
    fake_lidar.tracks_at = lambda now: None if 1.0 <= now < 2.5 else ()

    result = await run(clock, navigator.go_to(target(2.25, 1.1), clock.now() + DEADLINE))

    assert result is NavResult.ARRIVED
    [stop] = recorder.stops()
    assert stop.cause is StopCause.LIDAR_MUTE
    assert recorder.first_moving(stop.move_id + 1) >= 2.5  # not before the lidar is back


async def test_does_not_start_while_the_lidar_is_mute(
    clock: FakeClock, fake_motion: FakeMotion, fake_lidar: FakeLidar, navigator: Navigator
) -> None:
    fake_lidar.tracks_at = lambda _now: None
    await clock.advance(0.5)

    result = await run(clock, navigator.go_to(target(1.25, 0.25), deadline=2.0), dt=2.0)

    assert result is NavResult.TIMEOUT
    assert fake_motion.moves == []


async def test_does_not_push_while_the_lidar_is_mute(
    clock: FakeClock, fake_motion: FakeMotion, fake_lidar: FakeLidar, navigator: Navigator
) -> None:
    fake_lidar.tracks_at = lambda _now: None
    await clock.advance(0.5)

    status = await run(clock, navigator.push_until_blocked(0.2, deadline=2.0), dt=2.0)

    assert status is None
    assert fake_motion.moves == []


async def test_does_not_move_straight_while_the_lidar_is_mute(
    clock: FakeClock, fake_motion: FakeMotion, fake_lidar: FakeLidar, navigator: Navigator
) -> None:
    # An action approaches through the navigator, never blind (ADR 0015)
    fake_lidar.tracks_at = lambda _now: None
    await clock.advance(0.5)

    status = await run(clock, navigator.straight(0.1, 0.1, deadline=2.0), dt=2.0)

    assert status is None
    assert fake_motion.moves == []
