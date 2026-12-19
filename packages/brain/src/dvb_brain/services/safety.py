"""Safety of the robot: the final stop, and the monitor of the boards (TODO 8.2, ADR 0020)."""

from typing import Protocol

from dvb_brain.domain.match_fsm import MatchState
from dvb_brain.domain.motion import MotionStatus, StopMode
from dvb_brain.domain.safety import SafetySettings, board_fault
from dvb_brain.ports.actuators import ActuatorPort
from dvb_brain.ports.clock import Clock
from dvb_brain.ports.motion import MotionPort

# INIT waits for the boards itself; after FINISHED or FAULT, the stop is already given.
_WATCHED = frozenset(
    {
        MatchState.READY,
        MatchState.CALIBRATING,
        MatchState.ARMED,
        MatchState.RUNNING,
        MatchState.ENDING,
    }
)


async def halt(motion: MotionPort, actuators: ActuatorPort) -> None:
    """Stop the robot for good: end of the match, fault, end of the brain (RG H.3).

    Both ports refuse every later command (ADR 0010, ADR 0011), so nothing has to be over
    before. Calling it again does no harm.
    """
    try:
        await motion.stop(StopMode.URGENT)
    finally:
        await actuators.release_all(final=True)


class Match(Protocol):
    """What the monitor needs of the MatchManager."""

    @property
    def state(self) -> MatchState: ...

    def fault(self, reason: str) -> bool:
        """End the match in FAULT, without waiting; False when it was already over."""
        ...


class SafetyMonitor:
    """Watch the motor board and the event loop, and keep both boards alive."""

    def __init__(
        self,
        motion: MotionPort,
        actuators: ActuatorPort,
        clock: Clock,
        match: Match,
        settings: SafetySettings,
    ) -> None:
        self._motion = motion
        self._actuators = actuators
        self._clock = clock
        self._match = match
        self._settings = settings
        self._status: MotionStatus | None = None
        self._status_at = 0.0  # s, when the monitor first saw this status
        self._boot_id: int | None = None  # of the board the match became READY with

    async def run(self) -> None:
        """Check at each status of the motor board and each heartbeat; send these at 20 Hz.

        The heartbeats come after the check: after a blocked loop, one sent first would let a
        board that braked on its own accept a MOVE again, before the stop. They go on in every
        state: without them, the board would soften the urgent stop (ADR 0010).
        """
        statuses = self._motion.status()
        due = self._status_at = self._clock.now()  # s, of the next heartbeat
        while True:
            now = self._clock.now()
            reason = self._failure(now, lag=now - due)
            if reason is not None and self._match.fault(reason):
                await halt(self._motion, self._actuators)
            if now >= due:
                await self._motion.heartbeat()
                await self._actuators.heartbeat()
                due = max(due + self._settings.heartbeat_period, now)
            # Woken by each status: a failure may show in a single one
            await statuses.wait_next(due - self._clock.now())

    def _failure(self, now: float, lag: float) -> str | None:
        status = self._motion.status().get()
        if status is not self._status:
            self._status, self._status_at = status, now
        state = self._match.state
        if state not in _WATCHED:
            self._boot_id = None
            return None
        if lag > self._settings.max_loop_lag:
            return f"event loop blocked for {lag:.2f} s"
        if not self._motion.link_ok():
            return "motor board link lost"
        if status is None or now - self._status_at >= self._settings.status_timeout:
            return "motor board silent"
        if self._boot_id is None:
            self._boot_id = status.boot_id
        return board_fault(status, self._boot_id, state)
