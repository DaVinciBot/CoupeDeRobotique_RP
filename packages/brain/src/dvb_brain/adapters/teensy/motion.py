"""Motor board on its USB serial link: the motion port of the robot (TODO 15.1, ADR 0020).

The messages are those of the motor board contract (ADR 0003), framed by usb_com v2 (COBS and
CRC-16): the brain types become wire messages here and nowhere else. run() finds the port by the
serial number of the board (or takes its path), reads it, and opens it again once the link is
lost (architecture 11.2). Each method keeps the contract of MotionPort (ADR 0010).
"""

import asyncio
import logging
import math
from dataclasses import fields, replace

from serial.tools.list_ports import comports
from serial_asyncio_fast import open_serial_connection

from dvb_brain.domain.geometry import Pose, angle_diff
from dvb_brain.domain.motion import (
    ControlSettings,
    MotionState,
    MotionStatus,
    MoveCommand,
    MoveKind,
    StopMode,
)
from dvb_brain.ports.clock import Clock
from dvb_brain.ports.watch import Watch
from dvb_usb_com import messages as wire
from dvb_usb_com.framing import FrameDecoder, encode_frame

RECONNECT_PERIOD = 0.5  # s, between two attempts to open the port
READ_SIZE = 4096  # bytes
# float32 on the wire: about 2.4e-7 on a table of 3 m and on an angle up to pi
WIRE_RESOLUTION = 1e-6  # m and rad

_log = logging.getLogger("hardware.motion")
_teensy_log = logging.getLogger("hardware.teensy")

_KINDS = {
    MoveKind.ROTATE_BY: wire.MoveKind.ROTATE_BY,
    MoveKind.ROTATE_TO: wire.MoveKind.ROTATE_TO,
    MoveKind.STRAIGHT: wire.MoveKind.STRAIGHT,
    MoveKind.GOTO: wire.MoveKind.GOTO,
    MoveKind.PUSH_UNTIL_BLOCKED: wire.MoveKind.PUSH_UNTIL_BLOCKED,
}
_STOPS = {StopMode.SMOOTH: wire.StopMode.SMOOTH, StopMode.URGENT: wire.StopMode.URGENT}
_STATES = {
    wire.MotionState.MOVING: MotionState.MOVING,
    wire.MotionState.ARRIVED: MotionState.ARRIVED,
    wire.MotionState.BLOCKED: MotionState.BLOCKED,
    wire.MotionState.STOPPED: MotionState.STOPPED,
}


def move_message(move_id: int, cmd: MoveCommand) -> wire.Move:
    flags = wire.MoveFlags.NONE
    if cmd.reverse:
        flags |= wire.MoveFlags.REVERSE
    if cmd.has_heading:
        flags |= wire.MoveFlags.HAS_HEADING
    return wire.Move(
        move_id,
        _KINDS[cmd.kind],
        flags,
        cmd.x,
        cmd.y,
        cmd.theta,
        cmd.distance,
        cmd.max_speed,
        cmd.max_accel,
    )


def control_messages(settings: ControlSettings) -> list[wire.SetControlParams]:
    """One SET_CONTROL_PARAMS per setting: each field is named after its parameter."""
    return [
        wire.SetControlParams(wire.ControlParam[field.name.upper()], getattr(settings, field.name))
        for field in fields(settings)
    ]


def motion_status(msg: wire.MotionStatus) -> MotionStatus:
    return MotionStatus(
        move_id=msg.move_id,
        state=_STATES[msg.state],
        pose=Pose(msg.x, msg.y, msg.theta),
        v=msg.v,
        omega=msg.omega,
        vbat=msg.vbat,
        teensy_time=msg.time_ms / 1000,
        boot_id=msg.boot_id,
        heartbeat=msg.heartbeat,
        configured=wire.StatusFlags.CONFIGURED in msg.flags,
        emergency_stop=wire.StatusFlags.EMERGENCY_STOP in msg.flags,
        heartbeat_lost=wire.StatusFlags.HEARTBEAT_LOST in msg.flags,
        vbat_missing=wire.StatusFlags.VBAT_MISSING in msg.flags,
        estop_sensor_missing=wire.StatusFlags.ESTOP_SENSOR_MISSING in msg.flags,
        trace_running=wire.StatusFlags.TRACE_RUNNING in msg.flags,
    )


def _same_pose(a: Pose, b: Pose) -> bool:
    """Equal within the float32 of the wire; theta compared modulo 2 pi (ADR 0010)."""
    return (
        abs(a.x - b.x) <= WIRE_RESOLUTION
        and abs(a.y - b.y) <= WIRE_RESOLUTION
        and abs(angle_diff(a.theta, b.theta)) <= WIRE_RESOLUTION
    )


class TeensyMotion:
    def __init__(
        self, clock: Clock, *, serial_number: str | None = None, path: str | None = None
    ) -> None:
        """Board found by its USB serial number (the robot), or at path (the virtual Teensy)."""
        if (serial_number is None) == (path is None):
            raise ValueError("give either the serial number of the board or the path of its port")
        self._clock = clock
        self._serial_number = serial_number
        self._path = path
        self._status = Watch[MotionStatus](clock)
        self._writer: asyncio.StreamWriter | None = None
        self._last_sent: bytes | None = None  # sent again once on a NACK, as usb_com does
        self._stop: bytes | None = None  # the last STOP, until a MOVE follows it
        # The port
        self._move_id: int | None = None  # last move_id given; the board's until its first move
        self._move: tuple[int, asyncio.Future[MotionStatus]] | None = None
        self._current: MoveCommand | None = None  # command of the running move()
        self._goto: tuple[int, MoveCommand] | None = None  # the running GOTO, until a stop
        self._goto_speed = 0.0  # m/s, the max_speed the running GOTO was last sent with
        self._braking: int | None = None  # move_id of a cancelled move, until a status shows it
        self._reset: tuple[Pose, asyncio.Future[None]] | None = None
        self._urgent = False
        self._heartbeat = 0

    # Motion port

    async def move(self, cmd: MoveCommand) -> MotionStatus:
        if self._urgent:
            raise RuntimeError("urgent stop: no move until the brain restarts")
        if self._move is not None:
            raise RuntimeError(f"move {self._move[0]} still runs: one move at a time")
        if self._move_id is None:
            raise RuntimeError("no status from the board yet: its last move_id is unknown")
        # 1 to 65535, never 0 (ADR 0003); never the board's last move_id, whose final status
        # would end this move at once
        move_id = self._move_id % 0xFFFF + 1
        self._move_id = move_id
        done: asyncio.Future[MotionStatus] = asyncio.get_running_loop().create_future()
        self._move = (move_id, done)
        self._current = cmd
        self._goto = (move_id, cmd) if cmd.kind is MoveKind.GOTO else None
        self._goto_speed = cmd.max_speed
        self._braking = None  # this move ends with a status of its own
        self._send(move_message(move_id, cmd))
        _log.info("move_sent move_id=%d kind=%s", move_id, cmd.kind)
        try:
            return await done
        except asyncio.CancelledError:
            if not self._urgent:
                self._braking = move_id
                self._send(wire.Stop(wire.StopMode.SMOOTH))
            raise
        finally:
            self._move = None
            self._current = None
            self._goto = None

    async def stop(self, mode: StopMode) -> None:
        self._goto = None
        if mode is StopMode.URGENT:
            self._urgent = True
        elif self._urgent:
            return  # nothing softens an urgent stop (ADR 0010)
        self._send(wire.Stop(_STOPS[mode]))
        _log.info("stop_sent mode=%s", mode)

    async def set_max_speed(self, max_speed: float | None) -> bool:
        if max_speed is not None and not (math.isfinite(max_speed) and max_speed > 0.0):
            raise ValueError(f"max_speed must be finite and > 0, got {max_speed}")
        if self._urgent or self._goto is None:
            return False
        move_id, cmd = self._goto
        if max_speed is None or 0.0 < cmd.max_speed < max_speed:
            max_speed = cmd.max_speed  # 0, the board limit, bounds nothing
        if max_speed == self._goto_speed:
            return True  # sent again, it would only reset the block detection of the board
        self._goto_speed = max_speed
        self._current = replace(cmd, max_speed=max_speed)
        self._send(move_message(move_id, self._current))
        _log.info("max_speed_sent move_id=%d max_speed=%.3f", move_id, max_speed)
        return True

    async def heartbeat(self) -> None:
        self._heartbeat = (self._heartbeat + 1) % 0x10000
        self._send(wire.Heartbeat(self._heartbeat))

    async def reset_pose(self, pose: Pose) -> None:
        if self._urgent:
            raise RuntimeError("urgent stop: no reset until the brain restarts")
        last = self._status.get()
        moving = last is not None and last.state is MotionState.MOVING
        # Still braking after a cancelled move, maybe before any status has shown it
        if self._move is not None or moving or self._braking is not None:
            raise RuntimeError("the robot moves: reset the pose once it is still")
        done: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._reset = (pose, done)
        self._send(wire.ResetPose(pose.x, pose.y, pose.theta))
        _log.info("reset_pose_sent x=%.4f y=%.4f theta=%.4f", pose.x, pose.y, pose.theta)
        try:
            await done
        finally:
            self._reset = None

    async def set_control_params(self, settings: ControlSettings) -> None:
        for message in control_messages(settings):
            self._send(message)
        _log.info("control_params_sent %s", settings)

    def current_move(self) -> MoveCommand | None:
        return self._current

    def status(self) -> Watch[MotionStatus]:
        return self._status

    def link_ok(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    # The link

    async def run(self) -> None:
        """Read the board, and open its port again once the link is lost, until cancelled.

        Cancelled, run() leaves the port open: the end of run_brain still sends its last stop
        (architecture 5.3, 11.2). close() closes it afterwards.
        """
        while True:
            device = await self._device()
            if device is not None:
                try:
                    reader, writer = await open_serial_connection(url=device)
                except OSError as error:  # SerialException is an OSError
                    _log.debug("port_not_opened device=%s error=%s", device, error)
                else:
                    await self._read(device, reader, writer)
            await self._clock.sleep(RECONNECT_PERIOD)

    def close(self) -> None:
        """Close the port, after the last stop of run_brain."""
        if self._writer is not None:
            self._writer.close()
            self._writer = None

    async def _device(self) -> str | None:
        if self._path is not None:
            return self._path
        # comports() reads the system: in a thread, not in the loop of the SafetyMonitor (5.2)
        for port in await asyncio.to_thread(comports):
            if port.serial_number == self._serial_number:
                return port.device
        return None

    async def _read(
        self, device: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Read the board until the link is lost; a cancellation goes through, port open."""
        self._writer = writer
        decoder = FrameDecoder()
        _log.info("link_opened device=%s", device)
        try:
            while data := await reader.read(READ_SIZE):
                errors = decoder.errors
                for message in decoder.feed(data):
                    self._receive(message)
                for _ in range(decoder.errors - errors):  # one NACK per damaged frame (ADR 0003)
                    _log.warning("frame_damaged")
                    self._send(wire.Nack())
        except OSError as error:
            _log.error("link_lost device=%s error=%s", device, error)
        else:
            _log.error("link_lost device=%s error=closed", device)
        writer.close()
        self._writer = None
        # Sent again at a replug, a GOTO stopped by the watchdog would start again (ADR 0010)
        self._goto = None

    def _receive(self, data: bytes) -> None:
        try:
            message = wire.decode_message(data)
        except wire.MessageError as error:  # a whole frame with a wrong content
            _log.warning("message_rejected error=%s", error)
            return
        match message:
            case wire.MotionStatus():
                self._on_status(motion_status(message))
            case wire.Nack():
                self._on_nack()
            case wire.Print():
                _teensy_log.info("print text=%s", message.text)
            case wire.UnknownMsgType():
                _log.warning("unknown_message_type msg_id=%d", message.type_id)
            case _:
                pass  # TRACE_SAMPLE and TRACE_END come with the control screen (TODO 19.2)

    def _on_status(self, status: MotionStatus) -> None:
        if self._move_id is None:
            self._move_id = status.move_id
        self._status.set(status)
        ended = status.state is not MotionState.MOVING
        if ended and status.move_id == self._braking:
            self._braking = None
        # A future may already be done, cancelled with its task that has not run yet.
        if self._move is not None:
            move_id, moved = self._move
            if ended and move_id == status.move_id and not moved.done():
                moved.set_result(status)
        if self._reset is not None:
            pose, reset = self._reset
            if _same_pose(pose, status.pose) and not reset.done():
                reset.set_result(None)

    def _on_nack(self) -> None:
        """The board got a damaged frame: send the last message again, once, as usb_com does.

        The last STOP goes again too, unless a MOVE has followed it: a heartbeat sent between the
        damaged STOP and the NACK would leave it lost, and the robot moving (RG H.3). Sent twice,
        a STOP changes nothing (ADR 0003).
        """
        _log.warning("nack_received")
        resent, self._last_sent = self._last_sent, None
        if resent is not None:
            self._write(resent)
        if self._stop is not None and self._stop != resent:
            self._write(self._stop)

    def _send(self, message: wire.Message) -> None:
        try:
            data = message.pack()
        except OverflowError as error:  # beyond float32: the board would never get it (ADR 0010)
            _log.error("not_encoded msg_id=%d error=%s", message.ID, error)
            return
        if isinstance(message, wire.Stop):
            self._stop = data
        elif isinstance(message, wire.Move):
            self._stop = None
        if not isinstance(message, wire.Nack):
            self._last_sent = data  # a NACK sent again would not bring the lost message back
        self._write(data)

    def _write(self, data: bytes) -> None:
        """Write without waiting: one writer, and no await between a check and its send."""
        writer = self._writer
        if writer is None:
            _log.debug("not_sent msg_id=%d reason=no_link", data[0])  # link_lost is logged
            return
        writer.write(encode_frame(data))  # never raises: the transport closes on an error
