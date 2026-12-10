"""Virtual motor Teensy (TODO 13.5): the firmware of main.cpp behind a pseudo-terminal.

The tests speak to it as the brain will, through the serial port. They run in real time, so the
bounds are loose: the exact timings are tested by `pio test -e native`. The settings are the
fictitious ones of simulation/plant.h.
"""

import os
import shutil
import sys
import time
from collections import deque
from collections.abc import Callable, Iterator
from itertools import pairwise
from pathlib import Path

import pytest
import serial

from dvb_sim.virtual_teensy import VirtualTeensy, build
from dvb_usb_com.framing import FrameDecoder, encode_frame
from dvb_usb_com.messages import (
    ControlParam,
    Heartbeat,
    Message,
    MotionState,
    MotionStatus,
    Move,
    MoveFlags,
    MoveKind,
    Nack,
    Print,
    ResetTeensy,
    SetControlParams,
    StartTrace,
    StatusFlags,
    TraceKind,
    TraceLoop,
    TraceSample,
    decode_message,
)

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="pseudo-terminal: Linux or WSL only"
)

HEARTBEAT_PERIOD = 0.05  # s, 20 Hz as the brain (ADR 0003)

# simulation/plant.h: the fictitious wheels and the gains of params()
TAU = 0.1  # s
K_LEFT = 0.05  # m/s per V
K_RIGHT = 0.045  # m/s per V
DEAD_ZONE = 1.0  # V
TAU_V = 0.05  # s, speed loop time constant
LEFT_KP = TAU / (K_LEFT * TAU_V)
RIGHT_KP = TAU / (K_RIGHT * TAU_V)
SETTINGS: dict[ControlParam, float] = {
    ControlParam.LEFT_SPEED_KP: LEFT_KP,
    ControlParam.LEFT_SPEED_KI: LEFT_KP / TAU,
    ControlParam.RIGHT_SPEED_KP: RIGHT_KP,
    ControlParam.RIGHT_SPEED_KI: RIGHT_KP / TAU,
    ControlParam.DISTANCE_KP: 0.5 / TAU_V,
    ControlParam.HEADING_KP: 0.5 / TAU_V,
    ControlParam.MAX_SPEED: 0.2,
    ControlParam.MAX_ACCEL: 0.15,
    ControlParam.MAX_ANGULAR_SPEED: 1.0,
    ControlParam.MAX_ANGULAR_ACCEL: 1.0,
    ControlParam.POSITION_TOLERANCE: 0.002,
    ControlParam.ANGLE_TOLERANCE: 0.01,
    ControlParam.BLOCK_VOLTAGE: 8.0,
    ControlParam.BLOCK_SPEED: 0.01,
    ControlParam.BLOCK_TIME: 0.5,
    ControlParam.PUSH_VOLTAGE: 4.0,
    ControlParam.LOOP_PERIOD: 0.005,
}


class Link:
    """Brain side of the serial link, in one thread: sends the heartbeat while it reads."""

    def __init__(self, port: serial.Serial) -> None:
        self._port = port
        self._decoder = FrameDecoder()
        self._received: deque[Message | Print] = deque()
        self._next_heartbeat = time.monotonic()
        self.heartbeat = True
        self.counter = 0  # last heartbeat counter sent

    def send(self, message: Message) -> None:
        self.send_bytes(encode_frame(message.pack()))

    def send_bytes(self, data: bytes) -> None:
        self._port.write(data)

    def collect(self, duration: float) -> list[Message | Print]:
        """Everything received, kept or new, until duration seconds from now."""
        end = time.monotonic() + duration
        while time.monotonic() < end:
            self._pump()
        messages = list(self._received)
        self._received.clear()
        return messages

    def wait_for[T: Message](
        self, kind: type[T], predicate: Callable[[T], bool] = lambda _: True, timeout: float = 5.0
    ) -> T:
        """First message of this kind that fulfils predicate; the ones before it are dropped."""
        end = time.monotonic() + timeout
        while True:
            while self._received:
                message = self._received.popleft()
                if isinstance(message, kind) and predicate(message):
                    return message
            if time.monotonic() >= end:
                pytest.fail(f"no expected {kind.__name__} within {timeout} s")
            self._pump()

    def _pump(self) -> None:
        now = time.monotonic()
        if self.heartbeat and now >= self._next_heartbeat:
            self.counter = (self.counter + 1) % 65536
            self.send(Heartbeat(self.counter))
            self._next_heartbeat = now + HEARTBEAT_PERIOD
        data = self._port.read(max(1, self._port.in_waiting))
        self._received.extend(decode_message(message) for message in self._decoder.feed(data))


@pytest.fixture(scope="module")
def program(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if shutil.which("g++") is None:
        if os.environ.get("CI"):
            pytest.fail("g++ is required in CI for the virtual Teensy")
        pytest.skip("g++ not found: virtual Teensy tests skipped")
    return build(tmp_path_factory.mktemp("virtual_teensy"))


@pytest.fixture
def teensy(program: Path) -> Iterator[VirtualTeensy]:
    with VirtualTeensy(program) as teensy:
        yield teensy


@pytest.fixture
def link(teensy: VirtualTeensy) -> Iterator[Link]:
    with serial.Serial(teensy.port, timeout=0.01) as port:
        port.reset_input_buffer()  # statuses sent before the port was opened
        yield Link(port)


def straight(move_id: int, distance: float) -> Move:
    return Move(move_id, MoveKind.STRAIGHT, MoveFlags.NONE, 0.0, 0.0, 0.0, distance, 0.0, 0.0)


def configure(link: Link, settings: dict[ControlParam, float] = SETTINGS) -> None:
    for param, value in settings.items():
        link.send(SetControlParams(param, value))
    link.wait_for(
        MotionStatus,
        lambda s: StatusFlags.CONFIGURED in s.flags and StatusFlags.HEARTBEAT_LOST not in s.flags,
    )


def test_status_every_50_ms_before_any_setting(link: Link) -> None:
    link.heartbeat = False

    statuses = [m for m in link.collect(1.0) if isinstance(m, MotionStatus)]

    assert len(statuses) >= 10  # 20 in real time, fewer on a busy machine
    assert {b.time_ms - a.time_ms for a, b in pairwise(statuses)} == {50}
    assert len({s.boot_id for s in statuses}) == 1
    for status in statuses:
        assert status.move_id == 0
        assert status.state == MotionState.STOPPED
        # inert and without heartbeat; sensors not wired, as on the real board
        assert status.flags == (
            StatusFlags.HEARTBEAT_LOST | StatusFlags.VBAT_MISSING | StatusFlags.ESTOP_SENSOR_MISSING
        )


def test_a_move_waits_for_each_of_the_17_settings(link: Link) -> None:
    *first, last = SETTINGS.items()
    for param, value in first:
        link.send(SetControlParams(param, value))
    link.wait_for(MotionStatus, lambda s: StatusFlags.HEARTBEAT_LOST not in s.flags)
    link.send(straight(1, 0.05))

    statuses = [m for m in link.collect(0.3) if isinstance(m, MotionStatus)]
    assert statuses
    assert all(s.move_id == 0 and StatusFlags.CONFIGURED not in s.flags for s in statuses)

    link.send(SetControlParams(*last))
    link.wait_for(MotionStatus, lambda s: StatusFlags.CONFIGURED in s.flags)
    link.send(straight(1, 0.05))
    link.wait_for(MotionStatus, lambda s: s.move_id == 1)


def test_a_straight_line_arrives_at_its_pose(link: Link) -> None:
    configure(link)

    link.send(straight(1, 0.1))

    status = link.wait_for(
        MotionStatus, lambda s: s.move_id == 1 and s.state == MotionState.ARRIVED, timeout=10.0
    )
    assert status.x == pytest.approx(0.1, abs=0.003)
    assert status.y == pytest.approx(0.0, abs=0.003)
    assert status.theta == pytest.approx(0.0, abs=0.02)


def test_the_watchdog_stops_the_robot_without_heartbeat(link: Link) -> None:
    configure(link)
    link.send(straight(1, 1.0))
    link.wait_for(MotionStatus, lambda s: s.move_id == 1 and s.v > 0.1)

    link.heartbeat = False
    silent_since = time.monotonic()
    lost = link.wait_for(MotionStatus, lambda s: StatusFlags.HEARTBEAT_LOST in s.flags)

    # 200 ms after the last heartbeat, sent at most 50 ms before the silence
    assert 0.1 < time.monotonic() - silent_since < 1.0
    assert lost.heartbeat == link.counter
    link.send(straight(2, 0.5))  # ignored without heartbeat
    stopped = link.wait_for(
        MotionStatus, lambda s: s.state == MotionState.STOPPED and abs(s.v) < 0.005
    )
    assert stopped.move_id == 1


def test_the_simulated_wheels_follow_the_loop_period(link: Link) -> None:
    configure(link, {**SETTINGS, ControlParam.LOOP_PERIOD: 0.010})

    link.send(StartTrace(TraceKind.OPEN_LOOP_STEP, TraceLoop.LEFT_SPEED, 6.0, 6.0, 0.0, 1.0))

    samples = [m for m in link.collect(1.5) if isinstance(m, TraceSample)]
    assert {b.time_ms - a.time_ms for a, b in pairwise(samples)} == {10}
    # first order wheel: K * (u - dead zone) once settled, after 6 time constants
    settled = [s.measurement for s in samples if s.time_ms >= 600]
    assert sum(settled) / len(settled) == pytest.approx(K_LEFT * (6.0 - DEAD_ZONE), rel=0.05)


def test_a_damaged_frame_is_answered_by_a_nack(link: Link) -> None:
    frame = bytearray(encode_frame(Heartbeat(1).pack()))
    frame[-2] ^= 0x01 if frame[-2] != 0x01 else 0x02  # wrong CRC, never a 0x00

    link.send_bytes(bytes(frame))

    link.wait_for(Nack, timeout=1.0)


# A SerialException is an OSError; on a hung up port, in_waiting raises the OSError itself.


def test_unplug_makes_the_serial_port_fail(teensy: VirtualTeensy, link: Link) -> None:
    link.wait_for(MotionStatus)

    teensy.unplug()

    with pytest.raises(OSError):
        link.collect(1.0)
    teensy.unplug()  # still read, not a broken pipe: the firmware goes on


def test_replug_opens_the_same_port_path_on_the_running_firmware(
    teensy: VirtualTeensy, link: Link
) -> None:
    before = link.wait_for(MotionStatus)
    teensy.unplug()
    with pytest.raises(OSError):
        link.collect(1.0)

    teensy.replug()

    with serial.Serial(teensy.port, timeout=0.01) as port:
        port.reset_input_buffer()
        after = Link(port).wait_for(MotionStatus)
    assert after.boot_id == before.boot_id  # not restarted


def test_the_board_keeps_the_messages_it_received(teensy: VirtualTeensy, link: Link) -> None:
    link.heartbeat = False
    damaged = bytearray(encode_frame(Heartbeat(2).pack()))
    damaged[-2] ^= 0x01 if damaged[-2] != 0x01 else 0x02  # wrong CRC, never a 0x00

    # one write: the board reads the three frames before it answers the damaged one
    link.send_bytes(
        encode_frame(Heartbeat(1).pack()) + bytes(damaged) + encode_frame(straight(3, 0.5).pack())
    )
    link.wait_for(Nack, timeout=1.0)

    assert teensy.received() == [Heartbeat(1), straight(3, 0.5)]


def test_reset_teensy_stops_the_virtual_board(link: Link) -> None:
    link.wait_for(MotionStatus)

    link.send(ResetTeensy())  # its restart with a new boot_id is not simulated

    with pytest.raises(OSError):
        link.collect(1.0)
