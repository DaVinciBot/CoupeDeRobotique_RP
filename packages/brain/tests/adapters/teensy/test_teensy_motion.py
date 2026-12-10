"""Teensy adapter of the motion port (TODO 15.1), on a fake byte stream: no board, any system.

The tests play the board: they feed the frames it would send and read the ones the adapter
wrote. The contract of the port is tested on the virtual Teensy by tests/ports.
"""

import asyncio
import logging
import math
from collections.abc import AsyncIterator, Coroutine
from contextlib import suppress
from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest
import pytest_asyncio

from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.adapters.teensy import motion
from dvb_brain.adapters.teensy.motion import RECONNECT_PERIOD, TeensyMotion
from dvb_brain.domain.geometry import Pose
from dvb_brain.domain.motion import (
    ControlSettings,
    MotionState,
    MotionStatus,
    MoveCommand,
    MoveKind,
    StopMode,
)
from dvb_usb_com import messages as wire
from dvb_usb_com.framing import FrameDecoder, encode_frame

SETTINGS = ControlSettings(*(float(i + 1) for i in range(17)))


class FakeWriter:
    """What the adapter wrote to the board."""

    def __init__(self) -> None:
        self.data = bytearray()
        self.closed = False

    def write(self, data: bytes) -> None:
        self.data += data

    def close(self) -> None:
        self.closed = True

    def is_closing(self) -> bool:
        return self.closed


@dataclass
class Board:
    """One opening of the port: the board side of the link."""

    url: str
    reader: asyncio.StreamReader = field(default_factory=asyncio.StreamReader)
    writer: FakeWriter = field(default_factory=FakeWriter)

    def received(self) -> list[wire.Message | wire.Print]:
        return [wire.decode_message(m) for m in FrameDecoder().feed(bytes(self.writer.data))]

    def send(self, message: wire.Message | wire.Print) -> None:
        self.reader.feed_data(encode_frame(message.pack()))

    def status(
        self,
        move_id: int = 0,
        state: wire.MotionState = wire.MotionState.STOPPED,
        pose: tuple[float, float, float] = (0.0, 0.0, 0.0),
        flags: wire.StatusFlags = wire.StatusFlags.CONFIGURED,
    ) -> None:
        x, y, theta = pose
        self.send(wire.MotionStatus(move_id, state, flags, x, y, theta, 0.0, 0.0, 14.8, 0, 7, 0))


@dataclass
class Link:
    port: TeensyMotion
    clock: FakeClock
    boards: list[Board]

    @property
    def board(self) -> Board:
        return self.boards[-1]

    async def settle(self) -> None:
        await self.clock.advance(0)


@pytest_asyncio.fixture
async def link(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Link]:
    boards: list[Board] = []

    async def open_serial_connection(*, url: str) -> tuple[asyncio.StreamReader, FakeWriter]:
        boards.append(Board(url))
        return boards[-1].reader, boards[-1].writer

    monkeypatch.setattr(motion, "open_serial_connection", open_serial_connection)
    clock = FakeClock()
    port = TeensyMotion(clock, path="/dev/dvb-motor")
    task = asyncio.create_task(port.run())
    link = Link(port, clock, boards)
    await link.settle()
    yield link
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


def sent(message: wire.Message) -> wire.Message:
    """The message as the board decodes it: float32 on the wire."""
    return type(message).unpack(message.pack())


def assert_refused(call: Coroutine[object, object, object]) -> None:
    task = asyncio.create_task(call, eager_start=True)
    if not task.done():
        task.cancel()
        pytest.fail("the call waits instead of being refused")
    assert isinstance(task.exception(), RuntimeError)


async def start_move(link: Link, cmd: MoveCommand) -> asyncio.Task[MotionStatus]:
    task = asyncio.create_task(link.port.move(cmd))
    await link.settle()
    return task


GOTO = MoveCommand(MoveKind.GOTO, x=1.2, y=0.8, theta=1.0, max_speed=0.4, max_accel=0.6)


def test_the_board_is_found_by_its_serial_number_or_its_path() -> None:
    with pytest.raises(ValueError, match="serial number"):
        TeensyMotion(FakeClock())
    with pytest.raises(ValueError, match="serial number"):
        TeensyMotion(FakeClock(), serial_number="123", path="/dev/dvb-motor")


@pytest.mark.asyncio
async def test_the_port_of_the_serial_number_is_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    ports = [SimpleNamespace(serial_number=None, device="/dev/ttyAMA0")]
    opened: list[str] = []

    async def open_serial_connection(*, url: str) -> tuple[asyncio.StreamReader, FakeWriter]:
        opened.append(url)
        return asyncio.StreamReader(), FakeWriter()

    looked: list[float] = []

    def list_ports() -> list[SimpleNamespace]:
        looked.append(clock.now())
        return list(ports)

    async def next_attempt() -> None:
        await asyncio.sleep(0.01)  # comports() runs in a thread, which the fake clock ignores
        await clock.advance(RECONNECT_PERIOD)

    monkeypatch.setattr(motion, "comports", list_ports)
    monkeypatch.setattr(motion, "open_serial_connection", open_serial_connection)
    clock = FakeClock()
    port = TeensyMotion(clock, serial_number="16384000")
    task = asyncio.create_task(port.run())
    for _ in range(3):
        await next_attempt()
    assert opened == []  # not plugged: looked for again every RECONNECT_PERIOD
    assert len(looked) >= 3

    ports.append(SimpleNamespace(serial_number="16384000", device="/dev/ttyACM1"))
    for _ in range(100):
        if opened:
            break
        await next_attempt()

    assert opened == ["/dev/ttyACM1"]
    assert port.link_ok()
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_a_move_follows_the_contract_and_ends_on_its_own_status(link: Link) -> None:
    link.board.status(move_id=7)
    await link.settle()

    task = await start_move(link, replace_goto(reverse=True, has_heading=True))

    flags = wire.MoveFlags.REVERSE | wire.MoveFlags.HAS_HEADING
    expected = wire.Move(8, wire.MoveKind.GOTO, flags, 1.2, 0.8, 1.0, 0.0, 0.4, 0.6)
    assert link.board.received() == [sent(expected)]
    link.board.status(move_id=7, state=wire.MotionState.ARRIVED)  # sent before the MOVE arrived
    link.board.status(move_id=8, state=wire.MotionState.MOVING)
    await link.settle()
    assert not task.done()

    link.board.status(move_id=8, state=wire.MotionState.BLOCKED, pose=(1.0, 0.5, 0.25))
    await link.settle()

    result = task.result()
    assert link.port.status().get() == result
    assert (result.move_id, result.state) == (8, MotionState.BLOCKED)
    assert result.pose == Pose(1.0, 0.5, 0.25)


def replace_goto(*, reverse: bool, has_heading: bool) -> MoveCommand:
    return MoveCommand(
        MoveKind.GOTO,
        x=GOTO.x,
        y=GOTO.y,
        theta=GOTO.theta,
        max_speed=GOTO.max_speed,
        max_accel=GOTO.max_accel,
        reverse=reverse,
        has_heading=has_heading,
    )


@pytest.mark.parametrize(
    ("kind", "wire_kind"),
    [
        (MoveKind.ROTATE_BY, wire.MoveKind.ROTATE_BY),
        (MoveKind.ROTATE_TO, wire.MoveKind.ROTATE_TO),
        (MoveKind.STRAIGHT, wire.MoveKind.STRAIGHT),
        (MoveKind.GOTO, wire.MoveKind.GOTO),
        (MoveKind.PUSH_UNTIL_BLOCKED, wire.MoveKind.PUSH_UNTIL_BLOCKED),
    ],
)
def test_each_kind_of_move_has_its_id_on_the_wire(kind: MoveKind, wire_kind: wire.MoveKind) -> None:
    cmd = MoveCommand(kind, distance=-0.25)

    assert motion.move_message(3, cmd) == wire.Move(
        3, wire_kind, wire.MoveFlags.NONE, 0.0, 0.0, 0.0, -0.25, 0.0, 0.0
    )


@pytest.mark.parametrize(
    ("flag", "name"),
    [
        (wire.StatusFlags.CONFIGURED, "configured"),
        (wire.StatusFlags.EMERGENCY_STOP, "emergency_stop"),
        (wire.StatusFlags.HEARTBEAT_LOST, "heartbeat_lost"),
        (wire.StatusFlags.VBAT_MISSING, "vbat_missing"),
        (wire.StatusFlags.ESTOP_SENSOR_MISSING, "estop_sensor_missing"),
        (wire.StatusFlags.TRACE_RUNNING, "trace_running"),
    ],
)
def test_each_status_flag_becomes_its_boolean(flag: wire.StatusFlags, name: str) -> None:
    msg = wire.MotionStatus(4, wire.MotionState.ARRIVED, flag, 1, 2, 3, 0.5, 0.25, 15, 1500, 9, 6)

    status = motion.motion_status(msg)

    names = {"configured", "emergency_stop", "heartbeat_lost", "vbat_missing"}
    names |= {"estop_sensor_missing", "trace_running"}
    assert {n for n in names if getattr(status, n)} == {name}
    assert (status.move_id, status.state, status.pose) == (4, MotionState.ARRIVED, Pose(1, 2, 3))
    assert (status.v, status.omega, status.vbat) == (0.5, 0.25, 15.0)
    assert (status.teensy_time, status.boot_id, status.heartbeat) == (1.5, 9, 6)


@pytest.mark.parametrize(("board_move_id", "first"), [(0, 1), (41, 42), (65535, 1)])
@pytest.mark.asyncio
async def test_move_ids_start_after_the_board_and_never_take_0(
    link: Link, board_move_id: int, first: int
) -> None:
    assert_refused(link.port.move(GOTO))  # the last move_id of the board is not known yet
    link.board.status(move_id=board_move_id)
    await link.settle()

    task = await start_move(link, GOTO)
    task.cancel()
    await link.settle()

    moves = [m for m in link.board.received() if isinstance(m, wire.Move)]
    assert [m.move_id for m in moves] == [first]


@pytest.mark.asyncio
async def test_cancelling_a_move_stops_and_holds_the_reset_until_a_status_shows_it_still(
    link: Link,
) -> None:
    link.board.status(move_id=1)
    await link.settle()
    task = await start_move(link, GOTO)

    task.cancel()
    await link.settle()
    link.board.status(move_id=1)  # an old status, sent before the MOVE: says nothing
    await link.settle()

    assert link.board.received()[-1] == wire.Stop(wire.StopMode.SMOOTH)
    assert_refused(link.port.reset_pose(Pose(1.0, 1.0, 0.0)))
    link.board.status(move_id=2, state=wire.MotionState.STOPPED)
    await link.settle()
    reset = asyncio.create_task(link.port.reset_pose(Pose(1.0, 1.0, 0.0)))
    await link.settle()
    assert link.board.received()[-1] == wire.ResetPose(1.0, 1.0, 0.0)
    reset.cancel()
    await link.settle()


@pytest.mark.asyncio
async def test_after_an_urgent_stop_only_heartbeats_leave(link: Link) -> None:
    link.board.status(move_id=1)
    await link.settle()
    task = await start_move(link, GOTO)

    await link.port.stop(StopMode.URGENT)
    task.cancel()
    await link.port.stop(StopMode.SMOOTH)
    assert not await link.port.set_max_speed(0.1)
    await link.port.heartbeat()
    await link.settle()

    assert link.board.received()[1:] == [wire.Stop(wire.StopMode.URGENT), wire.Heartbeat(1)]


@pytest.mark.asyncio
async def test_set_max_speed_sends_the_goto_again_with_its_move_id(link: Link) -> None:
    link.board.status(move_id=1)
    await link.settle()
    task = await start_move(link, GOTO)

    assert await link.port.set_max_speed(0.2)
    assert link.port.current_move() == replace_speed(GOTO, 0.2)

    expected = wire.Move(2, wire.MoveKind.GOTO, wire.MoveFlags.NONE, 1.2, 0.8, 1.0, 0.0, 0.2, 0.6)
    assert link.board.received()[-1] == sent(expected)
    task.cancel()
    await link.settle()


def replace_speed(cmd: MoveCommand, max_speed: float) -> MoveCommand:
    return MoveCommand(
        cmd.kind,
        x=cmd.x,
        y=cmd.y,
        theta=cmd.theta,
        distance=cmd.distance,
        max_speed=max_speed,
        max_accel=cmd.max_accel,
        reverse=cmd.reverse,
        has_heading=cmd.has_heading,
    )


@pytest.mark.asyncio
async def test_the_17_settings_are_sent_one_per_message(link: Link) -> None:
    await link.port.set_control_params(SETTINGS)

    received = link.board.received()
    assert all(isinstance(m, wire.SetControlParams) for m in received)
    params = {m.param: m.value for m in received if isinstance(m, wire.SetControlParams)}
    assert params == {param: float(param + 1) for param in wire.ControlParam}


@pytest.mark.asyncio
async def test_reset_pose_ends_within_the_precision_of_the_wire(link: Link) -> None:
    link.board.status()
    await link.settle()
    reset = asyncio.create_task(link.port.reset_pose(Pose(1.1, 0.7, math.pi)))
    await link.settle()

    link.board.status(pose=(1.0, 0.7, math.pi))  # not there yet
    await link.settle()
    assert not reset.done()

    sent_pose = link.board.received()[-1]
    assert isinstance(sent_pose, wire.ResetPose)
    # float32, theta wrapped by the board into [-pi, pi) (ADR 0003)
    link.board.status(pose=(sent_pose.x, sent_pose.y, -3.1415925))
    await link.settle()
    assert reset.done()


@pytest.mark.asyncio
async def test_damaged_truncated_and_glued_frames_are_dropped_and_answered(
    link: Link, caplog: pytest.LogCaptureFixture
) -> None:
    good = encode_frame(
        wire.MotionStatus(
            5, wire.MotionState.MOVING, wire.StatusFlags.CONFIGURED, 0, 0, 0, 0, 0, 14.8, 0, 7, 0
        ).pack()
    )
    damaged = bytearray(good)
    damaged[2] ^= 0x01 if damaged[2] != 0x01 else 0x02

    link.board.reader.feed_data(b"\x07\x13\x00" + bytes(damaged) + good + good[:6] + b"\x00")
    link.board.status(move_id=6)
    await link.settle()

    assert link.board.received() == [wire.Nack()] * 3
    status = link.port.status().get()
    assert status is not None
    assert status.move_id == 6  # both whole statuses read, the last one kept
    assert caplog.text.count("frame_damaged") == 3


@pytest.mark.asyncio
async def test_a_whole_frame_with_an_unknown_id_is_only_logged(
    link: Link, caplog: pytest.LogCaptureFixture
) -> None:
    link.board.reader.feed_data(encode_frame(bytes([200, 1, 2])))
    link.board.status(move_id=3)
    await link.settle()

    assert link.board.received() == []  # not damaged: a NACK would bring nothing back
    assert "message_rejected" in caplog.text
    status = link.port.status().get()
    assert status is not None
    assert status.move_id == 3


@pytest.mark.asyncio
async def test_a_nack_sends_a_stop_again_even_after_a_heartbeat(link: Link) -> None:
    link.board.status(move_id=1)
    await link.settle()
    task = await start_move(link, GOTO)
    await link.port.stop(StopMode.URGENT)
    await link.port.heartbeat()  # sent before the NACK of the damaged STOP comes back

    link.board.send(wire.Nack())
    await link.settle()

    urgent, heartbeat = wire.Stop(wire.StopMode.URGENT), wire.Heartbeat(1)
    assert link.board.received()[1:] == [urgent, heartbeat, heartbeat, urgent]
    task.cancel()
    await link.settle()


@pytest.mark.asyncio
async def test_a_nack_never_sends_a_stop_a_move_has_followed(link: Link) -> None:
    link.board.status(move_id=1)
    await link.settle()
    first = await start_move(link, GOTO)
    first.cancel()  # STOP
    await link.settle()
    await start_move(link, GOTO)
    await link.port.heartbeat()

    link.board.send(wire.Nack())
    await link.settle()

    kinds = [type(m) for m in link.board.received()]
    assert kinds == [wire.Move, wire.Stop, wire.Move, wire.Heartbeat, wire.Heartbeat]


@pytest.mark.asyncio
async def test_a_nack_sends_the_last_message_again_once(link: Link) -> None:
    await link.port.heartbeat()
    link.board.send(wire.Nack())
    link.board.send(wire.Nack())
    await link.settle()

    assert link.board.received() == [wire.Heartbeat(1), wire.Heartbeat(1)]


@pytest.mark.asyncio
async def test_print_goes_to_the_teensy_logger(
    link: Link, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="hardware.teensy")

    link.board.send(wire.Print("pid saturated"))
    await link.settle()

    assert [r.getMessage() for r in caplog.records if r.name == "hardware.teensy"] == [
        "print text=pid saturated"
    ]


@pytest.mark.asyncio
async def test_a_value_float32_cannot_hold_is_not_sent_like_a_move_the_board_ignores(
    link: Link,
) -> None:
    link.board.status(move_id=1)
    await link.settle()

    task = await start_move(link, MoveCommand(MoveKind.GOTO, x=1e39, y=0.5))
    await link.port.set_control_params(replace_settings_max_speed(1e39))

    assert not task.done()  # as for a MOVE the board ignores: the caller bounds its wait
    assert [type(m) for m in link.board.received()] == [wire.SetControlParams] * 16
    task.cancel()  # the port stays usable
    await link.settle()
    second = await start_move(link, GOTO)
    assert [type(m) for m in link.board.received()][-2:] == [wire.Stop, wire.Move]
    second.cancel()
    await link.settle()


def replace_settings_max_speed(max_speed: float) -> ControlSettings:
    values = [float(i + 1) for i in range(17)]
    values[6] = max_speed  # MAX_SPEED
    return ControlSettings(*values)


@pytest.mark.asyncio
async def test_a_cancelled_run_leaves_the_port_open_for_the_last_stop() -> None:
    clock = FakeClock()
    board = Board("/dev/dvb-motor")

    async def open_serial_connection(*, url: str) -> tuple[asyncio.StreamReader, FakeWriter]:
        return board.reader, board.writer

    port = TeensyMotion(clock, path=board.url)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(motion, "open_serial_connection", open_serial_connection)
        task = asyncio.create_task(port.run())
        await clock.advance(0)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    await port.stop(StopMode.URGENT)  # the finally of run_brain (architecture 5.3)

    assert board.received() == [wire.Stop(wire.StopMode.URGENT)]
    assert port.link_ok()
    port.close()
    assert board.writer.closed
    assert not port.link_ok()


@pytest.mark.asyncio
async def test_a_lost_link_is_opened_again_and_never_starts_the_goto_again(link: Link) -> None:
    link.board.status(move_id=1)
    await link.settle()
    task = await start_move(link, GOTO)
    link.board.status(move_id=2, state=wire.MotionState.MOVING)
    await link.settle()

    link.board.reader.set_exception(OSError("device disconnected"))
    await link.settle()
    assert not link.port.link_ok()
    assert not await link.port.set_max_speed(0.2)  # sent at a replug, it would start the robot

    await link.clock.advance(RECONNECT_PERIOD)
    assert len(link.boards) == 2
    assert link.port.link_ok()
    assert not await link.port.set_max_speed(0.2)
    assert link.board.received() == []
    task.cancel()  # move() does not see the lost link: the caller bounds its wait (ADR 0010)
    await link.settle()
    assert link.board.received() == [wire.Stop(wire.StopMode.SMOOTH)]
