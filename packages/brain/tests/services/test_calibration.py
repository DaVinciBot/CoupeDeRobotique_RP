"""The calibration on the fake motor board, on the empty table (TODO 8.1, ADR 0020).

The robot starts at START_POSE of tests/conftest.py, (0.25, 0.25) facing +x; its rear is 0.1 m
from its centre. block_pushes_after gives where the borders really are: the fake has no table.
"""

import asyncio
import math
from dataclasses import replace

import pytest

from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.adapters.fake.motion import FakeMotion
from dvb_brain.domain.calibration import BorderContact, CalibrationSettings
from dvb_brain.domain.geometry import Pose, Vec2
from dvb_brain.domain.motion import MoveKind
from dvb_brain.domain.motion_plan import Border
from dvb_brain.domain.strategy_model import Move, MoveMode, Tolerance
from dvb_brain.services.calibration import Calibration
from dvb_brain.services.navigator import Navigator

pytestmark = pytest.mark.asyncio

SETTINGS = CalibrationSettings(speed=0.3, max_error=0.05, timeout=30.0)
START = Move(Vec2(0.3, 0.25), math.pi / 2, 0.8, MoveMode.REVERSE, Tolerance(0.02, math.radians(3)))
CONTACTS = (
    BorderContact(Border.X_MIN, Vec2(0.3, 0.4)),
    BorderContact(Border.Y_MIN, Vec2(0.6, 0.3)),
)


@pytest.fixture
def calibration(clock: FakeClock, navigator: Navigator) -> Calibration:
    return Calibration(navigator, clock, CONTACTS, START, SETTINGS)


async def run(clock: FakeClock, calibration: Calibration) -> str | None:
    task = asyncio.create_task(calibration.run())
    await clock.advance(SETTINGS.timeout)
    return task.result()


def pose(motion: FakeMotion) -> Pose:
    status = motion.status().get()
    assert status is not None
    return status.pose


async def test_it_touches_each_border_then_comes_back_to_the_start(
    clock: FakeClock, fake_motion: FakeMotion, calibration: Calibration
) -> None:
    # The borders are 2 cm further and 3 cm closer than the hand-placed robot believes
    fake_motion.block_pushes_after(0.22, 0.17)

    assert await run(clock, calibration) is None

    pushes = [cmd for cmd in fake_motion.moves if cmd.kind is MoveKind.PUSH_UNTIL_BLOCKED]
    assert [cmd.distance for cmd in pushes] == pytest.approx([-0.25, -0.25])
    end = pose(fake_motion)
    assert (end.x, end.y, end.theta) == pytest.approx((0.3, 0.25, math.pi / 2), abs=1e-6)
    gotos = [cmd for cmd in fake_motion.moves if cmd.kind is MoveKind.GOTO]
    assert all(cmd.max_speed <= SETTINGS.speed and not cmd.reverse for cmd in gotos)


async def test_a_missed_contact_stops_it_there_with_the_reason(
    clock: FakeClock, fake_motion: FakeMotion, calibration: Calibration
) -> None:
    assert await run(clock, calibration) == "contact with x_min: motion_fault"

    assert fake_motion.moves[-1].kind is MoveKind.PUSH_UNTIL_BLOCKED


async def test_it_can_run_again_after_a_missed_contact(
    clock: FakeClock, fake_motion: FakeMotion, calibration: Calibration
) -> None:
    await run(clock, calibration)
    fake_motion.block_pushes_after(0.2, 0.2)

    assert await run(clock, calibration) is None


async def test_it_gives_up_at_its_timeout(
    clock: FakeClock, fake_motion: FakeMotion, calibration: Calibration
) -> None:
    fake_motion.silence()

    assert await run(clock, calibration) == "start pose: timeout"


async def test_the_whole_calibration_shares_one_timeout(
    clock: FakeClock, fake_motion: FakeMotion, navigator: Navigator
) -> None:
    fake_motion.block_pushes_after(0.2, 0.2)
    short = replace(SETTINGS, timeout=4.0)  # enough for the first contact only
    task = asyncio.create_task(Calibration(navigator, clock, CONTACTS, START, short).run())

    await clock.advance(short.timeout)

    assert task.done()
    assert task.result() is not None
    assert "timeout" in str(task.result())


async def test_a_start_without_a_heading_is_refused_at_launch(
    clock: FakeClock, navigator: Navigator
) -> None:
    # The robot is placed by hand at this pose: without its heading, it is not known
    with pytest.raises(ValueError, match="theta"):
        Calibration(navigator, clock, CONTACTS, replace(START, theta=None), SETTINGS)
