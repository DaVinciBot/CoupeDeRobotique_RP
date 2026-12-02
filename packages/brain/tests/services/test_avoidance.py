"""The avoidance on the fake motor board, the fake lidar and the fake clock (TODO 6.2, ADR 0015).

The fake board starts at START_POSE of tests/conftest.py, on the empty table of the template
edition; the fake lidar publishes every 0.1 s.
"""

import asyncio

import pytest
from shapely import box

from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.adapters.fake.lidar import FakeLidar
from dvb_brain.adapters.fake.motion import FakeMotion
from dvb_brain.domain.geometry import Pose, Vec2
from dvb_brain.domain.motion import MotionState, MoveCommand, MoveKind, StopMode
from dvb_brain.domain.safety_zone import AvoidanceSettings
from dvb_brain.domain.world import Construction, Track, WorldModel
from dvb_brain.services.avoidance import Avoidance, AvoidanceStatus, StopCause

pytestmark = pytest.mark.asyncio

START = Pose(0.25, 0.25, 0.0)  # START_POSE of tests/conftest.py
Y = START.y
LIDAR_PERIOD = 0.1  # s, of the fake lidar in tests/conftest.py
STATUS_PERIOD = 0.05  # s, of the fake motor board in tests/conftest.py
LIDAR_TIMEOUT = 0.3  # s, the lidar tracks lifetime of tests/services/conftest.py


def opponent(x: float, y: float = Y, radius: float = 0.1) -> Track:
    return Track(id=7, center=Vec2(x, y), radius=radius, velocity=Vec2(0.0, 0.0), confirmed=True)


def robot(motion: FakeMotion) -> Pose:
    status = motion.status().get()
    return START if status is None else status.pose


def speed(motion: FakeMotion) -> float:
    status = motion.status().get()
    assert status is not None
    return status.v


def goto(x: float, y: float = Y, max_speed: float = 0.5, reverse: bool = False) -> MoveCommand:
    return MoveCommand(MoveKind.GOTO, x=x, y=y, max_speed=max_speed, reverse=reverse)


def status(avoidance: Avoidance) -> AvoidanceStatus:
    value = avoidance.status().get()
    assert value is not None
    return value


# Stop


async def test_an_opponent_entering_the_zone_stops_the_robot_within_one_scan(
    clock: FakeClock, fake_motion: FakeMotion, fake_lidar: FakeLidar, avoidance: Avoidance
) -> None:
    # At 2 s the robot runs at 0.5 m/s, its centre at x = 1.125 m: the zone reaches 1.66 m
    fake_lidar.tracks_at = lambda now: (opponent(1.6),) if now >= 1.95 else ()
    task = asyncio.create_task(fake_motion.move(goto(2.25)))
    await clock.advance(3.0)

    assert task.result().state is MotionState.STOPPED
    stop_time, mode = fake_motion.stops[0]
    assert mode is StopMode.SMOOTH
    assert 1.95 <= stop_time <= 2.0 + LIDAR_PERIOD
    stop = status(avoidance).last_stop
    assert stop is not None
    assert (stop.move_id, stop.cause, stop.tracks) == (
        task.result().move_id,
        StopCause.OBSTACLE,
        (opponent(1.6),),
    )
    assert robot(fake_motion).x + 0.15 < 1.6 - 0.1  # never touched


async def test_the_stop_is_sent_while_the_robot_brakes_and_published_once(
    clock: FakeClock, fake_motion: FakeMotion, fake_lidar: FakeLidar, avoidance: Avoidance
) -> None:
    fake_lidar.tracks_at = lambda now: (opponent(1.6),) if now >= 1.95 else ()
    seen: list[AvoidanceStatus] = []

    async def read() -> None:
        while True:
            value = await avoidance.status().wait_next(1.0)
            if value is not None:
                seen.append(value)

    reader = asyncio.create_task(read())
    task = asyncio.create_task(fake_motion.move(goto(2.25)))
    await clock.advance(3.0)
    reader.cancel()

    # 0.5 s of braking from 0.5 m/s: the stop goes again at each scan until STOPPED shows
    first = fake_motion.stops[0][0]
    assert task.result().state is MotionState.STOPPED
    assert len(fake_motion.stops) >= 3
    assert all(t <= first + 0.5 + LIDAR_PERIOD for t, _ in fake_motion.stops)
    assert len({value.last_stop for value in seen if value.last_stop is not None}) == 1


async def test_an_opponent_behind_does_not_stop_a_robot_going_forward(
    clock: FakeClock, fake_motion: FakeMotion, fake_lidar: FakeLidar, avoidance: Avoidance
) -> None:
    fake_lidar.tracks_at = lambda _now: (opponent(robot(fake_motion).x - 0.4),)
    task = asyncio.create_task(fake_motion.move(goto(1.25)))
    await clock.advance(4.0)

    assert task.result().state is MotionState.ARRIVED
    assert fake_motion.stops == []
    assert fake_motion.speed_changes == []


@pytest.mark.parametrize(("distance", "stopped"), [(0.25, True), (0.45, False)])
async def test_a_turn_on_the_spot_watches_the_zone_it_sweeps(
    clock: FakeClock,
    fake_motion: FakeMotion,
    fake_lidar: FakeLidar,
    avoidance: Avoidance,
    distance: float,
    stopped: bool,
) -> None:
    # The disc of 0.18 m, and the band where a straight line may start, 0.229 m long and 0.18 m
    # wide each way, which turns with the robot: its corners sweep 0.291 m. An edge 0.15 m from
    # the centre is in the zone; 0.35 m, out of it.
    fake_lidar.tracks_at = lambda _now: (opponent(START.x + distance),)
    await clock.advance(0.2)
    task = asyncio.create_task(fake_motion.move(MoveCommand(MoveKind.ROTATE_BY, theta=3.0)))
    await clock.advance(3.0)

    assert (task.result().state is MotionState.STOPPED) is stopped
    assert (fake_motion.stops != []) is stopped


async def test_a_track_on_our_construction_does_not_stop_the_robot(
    clock: FakeClock,
    fake_motion: FakeMotion,
    fake_lidar: FakeLidar,
    world: WorldModel,
    avoidance: Avoidance,
) -> None:
    # The lidar sees our wall beside the way: its track is in the safety zone, but masked
    world.add_construction(Construction("wall", box(1.5, Y + 0.15, 1.6, Y + 0.25)), 0.0)
    fake_lidar.tracks_at = lambda _now: (opponent(1.55, Y + 0.2, radius=0.05),)
    task = asyncio.create_task(fake_motion.move(goto(2.25)))
    await clock.advance(8.0)  # at the reduced speed along the wall

    assert task.result().state is MotionState.ARRIVED
    assert fake_motion.stops == []


# Speed steps


async def test_an_opponent_further_ahead_slows_the_robot_once_then_lets_it_go(
    clock: FakeClock,
    fake_motion: FakeMotion,
    fake_lidar: FakeLidar,
    avoidance: Avoidance,
    avoidance_settings: AvoidanceSettings,
) -> None:
    # 0.62 m ahead, radius 0.05: beyond the zone at 0.5 m/s, within the lookahead
    fake_lidar.tracks_at = lambda now: (
        (opponent(robot(fake_motion).x + 0.62, radius=0.05),) if 1.0 <= now < 2.0 else ()
    )
    task = asyncio.create_task(fake_motion.move(goto(2.25)))
    await clock.advance(1.9)
    assert speed(fake_motion) == pytest.approx(avoidance_settings.slowdown_speed)
    await clock.advance(5.0)

    assert task.result().state is MotionState.ARRIVED
    assert fake_motion.stops == []
    assert fake_motion.speed_changes == [avoidance_settings.slowdown_speed, 0.5]


async def test_a_construction_at_the_edge_of_the_lookahead_slows_once_per_goto(
    clock: FakeClock,
    fake_motion: FakeMotion,
    world: WorldModel,
    avoidance: Avoidance,
    avoidance_settings: AvoidanceSettings,
) -> None:
    # The speed step does not depend on the speed: slowing down never lifts it
    world.add_construction(Construction("wall", box(1.5, Y + 0.145, 1.6, Y + 0.3)), 0.0)
    task = asyncio.create_task(fake_motion.move(goto(2.25)))
    await clock.advance(8.0)

    assert task.result().state is MotionState.ARRIVED
    assert fake_motion.speed_changes == [avoidance_settings.reduced_speed, 0.5]


async def test_the_speed_never_goes_above_a_goto_backwards(
    clock: FakeClock, fake_motion: FakeMotion, fake_lidar: FakeLidar, avoidance: Avoidance
) -> None:
    reset = asyncio.create_task(fake_motion.reset_pose(Pose(1.25, Y, 0.0)))
    await clock.advance(0.1)
    assert reset.done()
    # Behind the robot, which backs up: in its lookahead, beyond its zone
    fake_lidar.tracks_at = lambda _now: (opponent(robot(fake_motion).x - 0.6, radius=0.05),)
    task = asyncio.create_task(fake_motion.move(goto(0.95, max_speed=0.2, reverse=True)))
    await clock.advance(3.0)

    assert task.result().state is MotionState.ARRIVED
    assert fake_motion.stops == []
    assert fake_motion.speed_changes == []  # the step of 0.3 m/s is bounded to the GOTO's 0.2


# Mute lidar


async def test_a_mute_lidar_stops_the_robot_after_its_timeout(
    clock: FakeClock, fake_motion: FakeMotion, fake_lidar: FakeLidar, avoidance: Avoidance
) -> None:
    fake_lidar.tracks_at = lambda now: None if now >= 0.95 else ()  # last scan at 0.9 s
    task = asyncio.create_task(fake_motion.move(goto(2.25)))
    await clock.advance(2.0)

    assert task.result().state is MotionState.STOPPED
    stop_time, mode = fake_motion.stops[0]
    assert mode is StopMode.SMOOTH
    assert 0.9 + LIDAR_TIMEOUT - 1e-9 <= stop_time <= 0.9 + LIDAR_TIMEOUT + 1e-9
    stop = status(avoidance).last_stop
    assert stop is not None
    assert (stop.cause, stop.tracks) == (StopCause.LIDAR_MUTE, ())
    assert not status(avoidance).lidar_alive

    fake_lidar.tracks_at = lambda _now: ()
    await clock.advance(0.2)
    assert status(avoidance).lidar_alive


async def test_a_move_started_while_the_lidar_is_mute_is_stopped_at_its_first_status(
    clock: FakeClock, fake_motion: FakeMotion, fake_lidar: FakeLidar, avoidance: Avoidance
) -> None:
    fake_lidar.tracks_at = lambda _now: None
    await clock.advance(1.0)
    assert not status(avoidance).lidar_alive

    task = asyncio.create_task(fake_motion.move(goto(2.25)))
    await clock.advance(2.0)

    assert task.result().state is MotionState.STOPPED
    assert 1.0 <= fake_motion.stops[0][0] <= 1.0 + STATUS_PERIOD


async def test_a_move_sent_just_before_the_lidar_is_found_mute_does_not_run_blind(
    clock: FakeClock, fake_motion: FakeMotion, fake_lidar: FakeLidar, avoidance: Avoidance
) -> None:
    # Sent while the lidar still counts as alive, it shows MOVING after the lidar timeout
    fake_lidar.tracks_at = lambda now: None if now >= 0.95 else ()  # last scan at 0.9 s
    await clock.advance(1.17)
    assert status(avoidance).lidar_alive

    task = asyncio.create_task(fake_motion.move(goto(2.25)))
    await clock.advance(1.0)

    assert task.result().state is MotionState.STOPPED
    assert fake_motion.stops[0][0] <= 0.9 + LIDAR_TIMEOUT + STATUS_PERIOD
