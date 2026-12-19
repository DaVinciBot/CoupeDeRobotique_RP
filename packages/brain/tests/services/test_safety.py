"""The SafetyMonitor on the fake boards and the fake clock (TODO 8.2, ADR 0020)."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import dataclass, field

import pytest
import pytest_asyncio

from dvb_brain.adapters.fake.actuators import FakeActuators
from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.adapters.fake.motion import FakeMotion
from dvb_brain.domain.control import ControlSettings
from dvb_brain.domain.match_fsm import MatchState
from dvb_brain.domain.motion import MoveCommand, MoveKind, StopMode
from dvb_brain.domain.safety import SafetySettings
from dvb_brain.services.safety import SafetyMonitor, halt

pytestmark = pytest.mark.asyncio

PERIOD = 0.05  # s
SETTINGS = SafetySettings(heartbeat_period=PERIOD, status_timeout=0.3, max_loop_lag=0.1)
WATCHED = [
    MatchState.READY,
    MatchState.CALIBRATING,
    MatchState.ARMED,
    MatchState.RUNNING,
    MatchState.ENDING,
]


@dataclass
class FakeMatch:
    """The MatchManager as the monitor sees it: the first fault is final."""

    state: MatchState = MatchState.RUNNING
    reasons: list[str] = field(default_factory=list[str])

    def fault(self, reason: str) -> bool:
        if self.state in (MatchState.FAULT, MatchState.FINISHED):
            return False
        self.state = MatchState.FAULT
        self.reasons.append(reason)
        return True


@pytest.fixture
def match() -> FakeMatch:
    return FakeMatch()


@pytest_asyncio.fixture
async def monitor(
    clock: FakeClock, fake_motion: FakeMotion, fake_actuators: FakeActuators, match: FakeMatch
) -> AsyncIterator[SafetyMonitor]:
    service = SafetyMonitor(fake_motion, fake_actuators, clock, match, SETTINGS)
    await clock.advance(PERIOD)  # the first status of the motor board
    task = asyncio.create_task(service.run())
    await clock.advance(PERIOD)
    yield service
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


def assert_halted(motion: FakeMotion, actuators: FakeActuators, t: float) -> None:
    assert motion.stops[-1] == (pytest.approx(t), StopMode.URGENT)
    assert actuators.releases == [(pytest.approx(t), True)]


@pytest.mark.usefixtures("monitor")
@pytest.mark.parametrize("state", MatchState)
async def test_both_boards_get_a_heartbeat_at_20_hz_in_every_state(
    clock: FakeClock,
    fake_motion: FakeMotion,
    fake_actuators: FakeActuators,
    match: FakeMatch,
    state: MatchState,
) -> None:
    match.state = state

    await clock.advance(0.1)

    assert fake_motion.heartbeats == pytest.approx([0.05, 0.1, 0.15, 0.2])
    assert fake_actuators.heartbeats == fake_motion.heartbeats
    assert match.reasons == []


@pytest.mark.usefixtures("monitor")
@pytest.mark.parametrize("state", WATCHED)
async def test_a_silent_motor_board_stops_the_match_after_300_ms(
    clock: FakeClock,
    fake_motion: FakeMotion,
    fake_actuators: FakeActuators,
    match: FakeMatch,
    state: MatchState,
) -> None:
    match.state = state
    fake_motion.silence()  # at 0.1 s, after a status

    await clock.advance(0.25)
    assert match.reasons == []
    await clock.advance(0.1)

    assert match.reasons == ["motor board silent"]
    assert_halted(fake_motion, fake_actuators, 0.4)


@pytest.mark.usefixtures("monitor")
async def test_a_board_silent_since_before_ready_stops_the_match_at_once(
    clock: FakeClock, fake_motion: FakeMotion, match: FakeMatch
) -> None:
    match.state = MatchState.INIT
    fake_motion.silence()
    await clock.advance(1.0)
    assert match.reasons == []  # INIT waits for the board itself

    match.state = MatchState.READY
    await clock.advance(PERIOD)

    assert match.reasons == ["motor board silent"]


@pytest.mark.usefixtures("monitor")
async def test_a_motor_port_in_error_stops_the_match_at_once(
    clock: FakeClock, fake_motion: FakeMotion, fake_actuators: FakeActuators, match: FakeMatch
) -> None:
    fake_motion.break_link()

    await clock.advance(PERIOD)

    assert match.reasons == ["motor board link lost"]
    assert_halted(fake_motion, fake_actuators, 0.15)


@pytest.mark.usefixtures("monitor")
async def test_a_board_that_restarts_stops_the_match(
    clock: FakeClock, fake_motion: FakeMotion, fake_actuators: FakeActuators, match: FakeMatch
) -> None:
    fake_motion.restart()

    await clock.advance(2 * PERIOD)

    assert match.reasons == ["motor board restarted"]
    assert fake_actuators.releases[0][1]


@pytest.mark.usefixtures("monitor")
async def test_a_board_that_restarted_during_init_is_the_new_reference(
    clock: FakeClock,
    fake_motion: FakeMotion,
    match: FakeMatch,
    control_settings: ControlSettings,
) -> None:
    match.state = MatchState.INIT
    before = fake_motion.status().get()
    fake_motion.restart()
    await fake_motion.configure(control_settings)
    await clock.advance(2 * PERIOD)
    after = fake_motion.status().get()
    assert before is not None and after is not None
    assert before.boot_id != after.boot_id

    match.state = MatchState.READY
    await clock.advance(1.0)

    assert match.reasons == []


@pytest.mark.usefixtures("monitor")
async def test_the_emergency_stop_stops_a_running_match_but_not_an_armed_robot(
    clock: FakeClock, fake_motion: FakeMotion, fake_actuators: FakeActuators, match: FakeMatch
) -> None:
    match.state = MatchState.ARMED
    fake_motion.press_emergency_stop()
    await clock.advance(1.0)
    assert (match.reasons, fake_motion.stops, fake_actuators.releases) == ([], [], [])

    match.state = MatchState.RUNNING
    await clock.advance(PERIOD)

    assert match.reasons == ["emergency stop pressed"]


async def test_a_failure_shown_by_a_single_status_is_not_missed(
    clock: FakeClock, fake_motion: FakeMotion, fake_actuators: FakeActuators, match: FakeMatch
) -> None:
    # Two statuses may come between two heartbeats: here five do
    slow = SafetySettings(heartbeat_period=0.25, status_timeout=0.3, max_loop_lag=0.1)
    task = asyncio.create_task(SafetyMonitor(fake_motion, fake_actuators, clock, match, slow).run())
    await clock.advance(0.1)

    fake_motion.press_emergency_stop()
    await clock.advance(0.05)
    fake_motion.release_emergency_stop()

    assert match.reasons == ["emergency stop pressed"]
    assert_halted(fake_motion, fake_actuators, 0.15)
    assert fake_motion.heartbeats == [0.0]
    task.cancel()


@pytest.mark.usefixtures("monitor")
async def test_a_blocked_loop_stops_the_match_before_the_next_heartbeat(
    clock: FakeClock,
    fake_motion: FakeMotion,
    match: FakeMatch,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A heartbeat first would let the board, braking since 200 ms without one, take a MOVE again
    heartbeats_before: list[int] = []
    stop = fake_motion.stop

    async def recording_stop(mode: StopMode) -> None:
        heartbeats_before.append(len(fake_motion.heartbeats))
        await stop(mode)

    monkeypatch.setattr(fake_motion, "stop", recording_stop)
    sent = len(fake_motion.heartbeats)

    clock.block(0.25)
    await clock.advance(0)

    assert match.reasons == ["event loop blocked for 0.20 s"]
    assert heartbeats_before == [sent]
    assert len(fake_motion.heartbeats) > sent  # they go on after the stop (ADR 0010)


@pytest.mark.usefixtures("monitor")
async def test_a_loop_a_little_late_goes_on(clock: FakeClock, match: FakeMatch) -> None:
    for _ in range(5):
        clock.block(0.11)
        await clock.advance(0.06)  # the last heartbeat 10 ms ago: the next one is 70 ms late

    assert match.reasons == []


@pytest.mark.usefixtures("monitor")
@pytest.mark.parametrize("state", [MatchState.IDLE, MatchState.INIT, MatchState.FINISHED])
async def test_nothing_is_watched_before_ready_nor_after_the_end(
    clock: FakeClock, fake_motion: FakeMotion, match: FakeMatch, state: MatchState
) -> None:
    match.state = state
    fake_motion.break_link()
    clock.block(0.5)

    await clock.advance(1.0)

    assert (match.reasons, fake_motion.stops) == ([], [])


@pytest.mark.usefixtures("monitor")
async def test_a_lost_actuator_board_does_not_stop_the_match(
    clock: FakeClock, fake_actuators: FakeActuators, match: FakeMatch
) -> None:
    fake_actuators.break_link()

    await clock.advance(1.0)

    assert match.reasons == []  # its actions fail, the robot goes on (architecture 6.1)


async def test_halt_stops_at_once_and_releases_for_good(
    clock: FakeClock, fake_motion: FakeMotion, fake_actuators: FakeActuators
) -> None:
    move = MoveCommand(MoveKind.STRAIGHT, distance=1.0, max_speed=0.5, max_accel=0.5)
    moving = asyncio.create_task(fake_motion.move(move))
    await clock.advance(0.5)

    await halt(fake_motion, fake_actuators)
    await clock.advance(PERIOD)

    assert moving.result().v == 0.0
    with pytest.raises(RuntimeError):
        await fake_motion.move(move)
    with pytest.raises(RuntimeError):
        await fake_actuators.command("gripper", "open", timeout=1.0)


async def test_halt_releases_the_actuators_even_if_the_stop_fails(
    fake_motion: FakeMotion, fake_actuators: FakeActuators, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken_stop(mode: StopMode) -> None:
        raise OSError("broken adapter")

    monkeypatch.setattr(fake_motion, "stop", broken_stop)

    with pytest.raises(OSError, match="broken adapter"):
        await halt(fake_motion, fake_actuators)

    assert fake_actuators.releases == [(0.0, True)]
