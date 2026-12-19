"""The loops of the brain in one task group, and the stop of the robot when they end (TODO 8.2).

build_ports, the construction of the services and the dvb-brain command come with TODO 9.2.
"""

import asyncio
import logging
import signal
from collections.abc import Callable, Coroutine, Sequence
from typing import Any, Final

from dvb_brain.ports import Ports
from dvb_brain.services.match_manager import MatchManager
from dvb_brain.services.safety import SafetyMonitor, halt

_SIGNALS: Final = (signal.SIGTERM, signal.SIGINT)

_log = logging.getLogger("app.main")


class _TerminatedError(Exception):
    """SIGTERM or SIGINT came: raised in the group to cancel its tasks."""


async def run_brain(
    ports: Ports,
    safety: SafetyMonitor,
    match: MatchManager,
    services: Sequence[Callable[[], Coroutine[Any, Any, None]]],
) -> None:
    """Run the brain until SIGTERM or SIGINT; services are its other loops (Avoidance.run...).

    Whatever ends it, the robot stops for good. An exception of a task puts the match in FAULT
    and goes through: the process ends (architecture, section 11.2).

    One flat group (ADR 0020): a nested one would wait for its cancelled tasks before it lets an
    error through, and an action that swallows its cancellation would delay the stop.
    """
    terminated = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in _SIGNALS:
        loop.add_signal_handler(signum, terminated.set)
    try:
        async with asyncio.TaskGroup() as tasks:
            try:
                for job in (safety.run, *services):  # the safety first, always
                    tasks.create_task(match.guard(job))
                tasks.create_task(match.guard(match.run, tasks))
                await terminated.wait()
                raise _TerminatedError
            finally:
                # Inside the group: before it waits for anyone
                await halt(ports.motion, ports.actuators)
    except* _TerminatedError:
        _log.info("terminated")
    finally:
        for signum in _SIGNALS:
            loop.remove_signal_handler(signum)
