"""The end of the match on the navigator and the fake boards (TODO 7.4, ADR 0019).

The end zone is drawn here on the empty table of the template edition. The strategy is a
coroutine of the test that plays until it is cancelled, or ends when the test says.
"""

import asyncio
import math
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

import pytest
from shapely import box

from dvb_brain.adapters.fake.actuators import FakeActuators
from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.adapters.fake.lidar import FakeLidar
from dvb_brain.adapters.fake.motion import FakeMotion
from dvb_brain.domain.arena import Side, Zone, ZoneKind
from dvb_brain.domain.endgame import EndgameSettings, return_time
from dvb_brain.domain.geometry import Pose, Vec2
from dvb_brain.domain.match_clock import MatchClock
from dvb_brain.domain.motion import MotionStatus
from dvb_brain.domain.planner import Path
from dvb_brain.domain.robot import RobotGeometry
from dvb_brain.domain.world import Track
from dvb_brain.services.endgame import Endgame, EndgameStatus
from dvb_brain.services.navigator import Navigator, NavResult

pytestmark = pytest.mark.asyncio

SETTINGS = EndgameSettings(speed=0.5, accel=1.0, angular_speed=math.pi, tolerance=0.02, period=0.5)
FIRST, SECOND = Pose(2.7, 0.9, math.pi), Pose(1.8, 0.9, math.pi)  # candidates, in this order
END_ZONE = Zone(
    id="end",
    kinds=frozenset({ZoneKind.END}),
    owner=Side.BLUE,
    polygon=box(1.55, 0.45, 2.95, 1.35),
    height=0.0,
    tags=frozenset(),
    mirror_id="end",
    robot_poses=(FIRST, SECOND),
)
STOW = {"gripper": "open", "lift": "low"}  # actuators of tests/conftest.py
RESERVE = 2.0  # s, end_reserve_s of the strategy
START = Vec2(0.25, 0.25)  # m, of the fake motor board, tests/conftest.py


@dataclass
class FakeStrategy:
    """Plays until it is cancelled or ends_at; then raises error, if any."""

    clock: FakeClock
    ends_at: float = 1000.0
    error: Exception | None = None
    cancelled_at: float | None = None
    error_when_cancelled: Exception | None = None

    async def play(self) -> None:
        try:
            await self.clock.sleep_until(self.ends_at)
        except asyncio.CancelledError:
            self.cancelled_at = self.clock.now()
            if self.error_when_cancelled is not None:
                raise self.error_when_cancelled from None
            raise
        if self.error is not None:
            raise self.error


@pytest.fixture
def endgame(
    clock: FakeClock,
    navigator: Navigator,
    fake_actuators: FakeActuators,
    fake_motion: FakeMotion,
    rules: Any,  # FakeRules of conftest.py
    geometry: RobotGeometry,
) -> Endgame:
    rules.ends = (END_ZONE,)
    return Endgame(
        navigator,
        fake_actuators,
        fake_motion.status(),
        clock,
        rules,
        Side.BLUE,
        geometry,
        SETTINGS,
        STOW,
        RESERVE,
    )


def match_of(duration: float) -> MatchClock:
    return MatchClock(t0=0.0, duration=duration, phase_starts={})


def last(motion: FakeMotion) -> MotionStatus:
    status = motion.status().get()
    assert status is not None
    return status


def assert_at(motion: FakeMotion, pose: Pose) -> None:
    assert (last(motion).pose.position - pose.position).norm() <= SETTINGS.tolerance


async def cancel(task: asyncio.Task[Any]) -> None:
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


async def test_a_strategy_too_long_is_cut_in_time_to_end_in_the_zone(
    clock: FakeClock,
    endgame: Endgame,
    fake_motion: FakeMotion,
    fake_actuators: FakeActuators,
) -> None:
    strategy = FakeStrategy(clock)
    task = asyncio.create_task(endgame.run(strategy.play(), match_of(30.0)))
    await clock.advance(10.0)
    status = endgame.status().get()
    assert status is not None and status.return_time is not None and not status.returning
    estimate = status.return_time

    await clock.advance(20.0)

    assert task.result() is NavResult.ARRIVED
    assert strategy.cancelled_at is not None
    # Cut when the time left reaches the estimate, the reserve and one period, not before
    assert estimate + RESERVE < 30.0 - strategy.cancelled_at <= estimate + RESERVE + SETTINGS.period
    assert_at(fake_motion, FIRST)
    # On arrival, nothing held any more (RJ E.1.b, E.2.b), then the actuators stowed
    ((released_at, final),) = fake_actuators.releases
    assert released_at < 30.0 and not final
    assert sorted(fake_actuators.commands) == sorted(STOW.items())


async def test_the_status_gives_the_return_time_to_the_first_end_pose(
    clock: FakeClock, endgame: Endgame, navigator: Navigator
) -> None:
    task = asyncio.create_task(endgame.run(FakeStrategy(clock).play(), match_of(30.0)))
    await clock.advance(1.0)

    path = navigator.path_to(START, FIRST.position)
    assert isinstance(path, Path)
    status = endgame.status().get()
    assert status is not None and not status.returning
    assert status.return_time == pytest.approx(return_time(path, 0.0, SETTINGS))
    await cancel(task)


async def test_the_return_starts_when_the_strategy_ends(
    clock: FakeClock, endgame: Endgame, fake_motion: FakeMotion
) -> None:
    strategy = FakeStrategy(clock, ends_at=1.0)
    task = asyncio.create_task(endgame.run(strategy.play(), match_of(30.0)))

    await clock.advance(1.2)
    status = endgame.status().get()
    assert status is not None and status.returning
    await clock.advance(15.0)

    assert task.result() is NavResult.ARRIVED
    assert strategy.cancelled_at is None
    assert_at(fake_motion, FIRST)


async def test_an_exception_of_the_strategy_goes_through(
    clock: FakeClock, endgame: Endgame, fake_motion: FakeMotion
) -> None:
    # The safety monitor makes it a FAULT (TODO 8.2): no return
    strategy = FakeStrategy(clock, ends_at=1.0, error=RuntimeError("bug in the strategy"))
    task = asyncio.create_task(endgame.run(strategy.play(), match_of(30.0)))

    await clock.advance(2.0)

    with pytest.raises(RuntimeError, match="bug in the strategy"):
        task.result()
    assert fake_motion.moves == []


async def test_an_exception_of_the_strategy_while_cancelled_goes_through(
    clock: FakeClock, endgame: Endgame, fake_motion: FakeMotion
) -> None:
    # E.g. a dead link when the cancelled move stops: no return either (TODO 8.2)
    strategy = FakeStrategy(clock, error_when_cancelled=RuntimeError("dead link"))
    task = asyncio.create_task(endgame.run(strategy.play(), match_of(10.0)))

    await clock.advance(10.0)

    assert strategy.cancelled_at is not None
    with pytest.raises(RuntimeError, match="dead link"):
        task.result()
    assert fake_motion.moves == []


async def test_an_occupied_end_pose_gives_way_to_the_next(
    clock: FakeClock, endgame: Endgame, fake_motion: FakeMotion, fake_lidar: FakeLidar
) -> None:
    parked = Track(1, FIRST.position, 0.1, Vec2(0.0, 0.0), confirmed=False)
    fake_lidar.tracks_at = lambda _now: (parked,)
    task = asyncio.create_task(endgame.run(FakeStrategy(clock, ends_at=0.5).play(), match_of(30.0)))

    await clock.advance(25.0)

    assert task.result() is NavResult.ARRIVED
    assert_at(fake_motion, SECOND)


async def test_without_a_path_to_an_end_pose_the_robot_goes_back_at_once(
    clock: FakeClock, endgame: Endgame, rules: Any
) -> None:
    # Without an estimate, the strategy cannot be given more time
    rules.forbidden = (box(1.4, 0.4, 3.0, 1.6),)
    task = asyncio.create_task(endgame.run(FakeStrategy(clock).play(), match_of(10.0)))

    await clock.advance(0.1)
    assert endgame.status().get() == EndgameStatus(return_time=None, returning=True)
    await clock.advance(10.4)

    assert task.result() is NavResult.TIMEOUT


async def test_an_edition_without_an_end_pose_where_the_robot_fits_is_refused(
    clock: FakeClock,
    navigator: Navigator,
    fake_actuators: FakeActuators,
    fake_motion: FakeMotion,
    rules: Any,
) -> None:
    # Without it, the strategy would be cut at once, and the robot stay still all the match
    rules.ends = (END_ZONE,)

    with pytest.raises(ValueError, match="no end pose"):
        Endgame(
            navigator,
            fake_actuators,
            fake_motion.status(),
            clock,
            rules,
            Side.BLUE,
            RobotGeometry(radius=0.8, rear=0.1),
            SETTINGS,
            STOW,
            RESERVE,
        )


async def test_cancelling_the_endgame_cancels_the_strategy(
    clock: FakeClock, endgame: Endgame
) -> None:
    strategy = FakeStrategy(clock)
    task = asyncio.create_task(endgame.run(strategy.play(), match_of(30.0)))
    await clock.advance(1.0)

    await cancel(task)

    assert strategy.cancelled_at == pytest.approx(1.0)


async def test_cancelling_the_endgame_stops_the_return(
    clock: FakeClock, endgame: Endgame, fake_motion: FakeMotion
) -> None:
    # What the match manager needs before stop(URGENT) at the end of the match (ADR 0014)
    task = asyncio.create_task(endgame.run(FakeStrategy(clock, ends_at=0.5).play(), match_of(30.0)))
    await clock.advance(2.0)
    assert fake_motion.moves  # on its way back

    await cancel(task)
    moves = len(fake_motion.moves)
    await clock.advance(5.0)

    assert len(fake_motion.moves) == moves
    assert last(fake_motion).v == pytest.approx(0.0)
