"""Teensy adapter on the virtual Teensy (TODO 15.1, ADR 0016): the link, beyond the contract.

Real time, Linux and WSL only: the fixture open_virtual_board of tests/conftest.py builds the
firmware, configures the board and sends the heartbeat of the SafetyMonitor.
"""

import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Protocol

import pytest

from dvb_brain.adapters.teensy import motion
from dvb_brain.adapters.teensy.motion import TeensyMotion
from dvb_brain.domain.geometry import Pose
from dvb_brain.domain.motion import MotionState, MoveCommand, MoveKind
from dvb_sim.virtual_teensy import VirtualTeensy
from dvb_usb_com import messages as wire
from dvb_usb_com.framing import encode_frame

pytestmark = pytest.mark.asyncio

START = Pose(0.5, 0.5, 0.0)


class Board(Protocol):
    """What the tests use of the VirtualBoard of tests/conftest.py."""

    @property
    def teensy(self) -> VirtualTeensy: ...
    @property
    def port(self) -> TeensyMotion: ...
    @property
    def heartbeat(self) -> asyncio.Task[None]: ...


type OpenBoard = Callable[[Pose], AbstractAsyncContextManager[Board]]


async def test_an_unplugged_board_is_found_again_and_the_robot_stays_still(
    open_virtual_board: OpenBoard,
) -> None:
    async with open_virtual_board(START) as board:
        port, teensy = board.port, board.teensy
        goto = MoveCommand(MoveKind.GOTO, x=2.0, y=0.5, max_speed=0.3, max_accel=0.5)
        task = asyncio.create_task(port.move(goto))
        await asyncio.sleep(1.0)
        before = port.status().get()
        assert before is not None

        teensy.unplug()
        await asyncio.sleep(0.1)

        assert not port.link_ok()
        assert await port.status().wait_next(0.3) is None  # the silence the SafetyMonitor sees
        assert not await port.set_max_speed(0.2)  # sent at the replug, it would start again

        teensy.replug()
        # a new status: the last one before the unplug says MOVING
        after = await port.status().wait_for(
            lambda s: s.state is MotionState.STOPPED and not s.heartbeat_lost, 2.0
        )

        assert after is not None
        assert port.link_ok()
        assert after.boot_id == before.boot_id  # the firmware went on without the brain
        # the watchdog stopped the robot, and nothing starts it again without a new move
        assert after.state is MotionState.STOPPED
        assert task.done()
        assert task.result().state is MotionState.STOPPED
        await asyncio.sleep(0.5)
        still = port.status().get()
        assert still is not None
        assert still.state is MotionState.STOPPED
        assert abs(still.pose.x - after.pose.x) < 0.005


async def test_the_board_stops_the_robot_when_the_heartbeat_stops(
    open_virtual_board: OpenBoard,
) -> None:
    async with open_virtual_board(START) as board:
        port = board.port
        straight = MoveCommand(MoveKind.STRAIGHT, distance=2.0, max_speed=0.3, max_accel=0.5)
        task = asyncio.create_task(port.move(straight))
        await asyncio.sleep(1.0)

        board.heartbeat.cancel()  # a frozen brain
        async with asyncio.timeout(2.0):
            result = await task

        # 200 ms without heartbeat: the board brakes and stops on its own (ADR 0003)
        assert result.state is MotionState.STOPPED
        assert result.heartbeat_lost
        assert result.pose.x < START.x + 1.0


async def test_a_frame_the_board_found_damaged_is_sent_again_after_its_nack(
    open_virtual_board: OpenBoard,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with open_virtual_board(START) as board:
        port, teensy = board.port, board.teensy
        board.heartbeat.cancel()  # one message at a time
        await asyncio.sleep(0.1)
        damaged: list[bytes] = []

        def damage_once(data: bytes) -> bytes:
            frame = bytearray(encode_frame(data))
            if not damaged:
                damaged.append(data)
                frame[-2] ^= 0x01 if frame[-2] != 0x01 else 0x02  # wrong CRC, never a 0x00
            return bytes(frame)

        monkeypatch.setattr(motion, "encode_frame", damage_once)
        await port.heartbeat()
        await asyncio.sleep(0.2)

        # the damaged frame is dropped by the board, which answers NACK: the adapter sends the
        # message again, as usb_com does (architecture 6.2)
        heartbeats = [m for m in teensy.received() if isinstance(m, wire.Heartbeat)]
        assert heartbeats[-1] == wire.decode_message(damaged[0])
        assert heartbeats.count(heartbeats[-1]) == 1
