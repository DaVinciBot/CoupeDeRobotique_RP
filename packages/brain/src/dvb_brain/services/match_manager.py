"""The match, from the launch to the final stop (TODO 8.1, ADR 0021; architecture, section 11.1).

domain/match_fsm.py says where each event leads; the manager checks the conditions of the event
and acts. Changing state cancels the jobs of the state before, without awaiting them: an action
that swallows its cancellation must not delay a stop. The ports refuse its late commands
(ADR 0010, ADR 0011).
"""

import asyncio
import logging
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from dvb_brain.domain.match_clock import MatchClock
from dvb_brain.domain.match_fsm import Fault, MatchEvent, MatchState, Refused, transition
from dvb_brain.domain.motion import MotionStatus
from dvb_brain.domain.readiness import (
    MatchSettings,
    MatchSetup,
    Readiness,
    not_ready,
    not_real,
    refusals,
)
from dvb_brain.domain.remote_vision import MatchStarted
from dvb_brain.ports import Ports
from dvb_brain.ports.watch import Watch
from dvb_brain.services.avoidance import AvoidanceStatus
from dvb_brain.services.calibration import Calibration
from dvb_brain.services.endgame import Endgame
from dvb_brain.services.safety import halt
from dvb_brain.services.strategy_executor import StrategyExecutor

# s, long enough for several statuses of the motor board, which sends one every 50 ms (ADR 0003)
_SEVERAL_STATUSES = 0.2
# MatchStarted is sent several times: UDP may lose one (architecture, section 5.2)
_ANNOUNCES = 3
_ANNOUNCE_PERIOD = 0.1  # s

_PRESSED = "emergency stop pressed"
_RUNNING = "calibration running"
_STOPPED = "calibration stopped: put the robot back at its start"

_log = logging.getLogger("match.manager")


@dataclass(frozen=True, slots=True)
class MatchStatus:
    state: MatchState
    reasons: tuple[str, ...]  # what INIT waits for, the calibration that runs or failed, the fault
    t0: float | None  # s, on the Clock: when the start cord was pulled


class MatchManager:
    def __init__(
        self,
        ports: Ports,
        avoidance: Watch[AvoidanceStatus],
        calibration: Calibration,
        executor: StrategyExecutor,
        endgame: Endgame,
        setup: MatchSetup,
        settings: MatchSettings,
    ) -> None:
        self._ports = ports
        self._clock = ports.clock
        self._avoidance = avoidance
        self._calibration = calibration
        self._executor = executor
        self._endgame = endgame
        self._setup = setup
        self._settings = settings
        self._state = MatchState.IDLE
        self._t0: float | None = None
        self._calibrated = False
        self._tasks: asyncio.TaskGroup | None = None
        self._jobs: set[asyncio.Task[None]] = set()  # of the current state
        self._status = Watch[MatchStatus](ports.clock)
        self._publish(())

    @property
    def state(self) -> MatchState:
        return self._state

    def status(self) -> Watch[MatchStatus]:
        return self._status

    async def run(self, tasks: asyncio.TaskGroup) -> None:
        """Wait for the boards and the lidar, then return: the operator goes on with request().

        The jobs of the match run in tasks, the group of run_brain.
        """
        self._tasks = tasks
        self._apply(MatchEvent.LAUNCH)
        if reasons := not_real(self._setup):
            await self._end_in_fault(", ".join(reasons))
            return
        motion = self._ports.motion
        while self._state is MatchState.INIT:
            # Only a status that came after the settings tells what the board is now: the one of
            # a board the last brain left says that it lost the heartbeats. Sent on a closed link,
            # the settings are lost, and that board says configured all the same (ADR 0021)
            before, sent = motion.status().get(), motion.link_ok()
            await motion.set_control_params(self._setup.control)
            await self._clock.sleep(_SEVERAL_STATUSES)
            status = motion.status().get()
            reasons = not_ready(self._readiness(status if sent and status is not before else None))
            if not reasons:
                self._apply(MatchEvent.CHECKS_OK)
            elif self._state is MatchState.INIT:
                self._publish(reasons)

    def request(self, event: MatchEvent) -> Refused | None:
        """Do what the operator asks, CALIBRATE, ARM or DISARM; Refused changes nothing.

        CALIBRATE while a calibration runs only stops it; asked again, it starts again. The start
        comes from the cord only (RG F.6): the other events are refused.
        """
        match event:
            case MatchEvent.CALIBRATE:
                refused = self._calibrate()
            case MatchEvent.ARM:
                refused = self._arm()
            case MatchEvent.DISARM:
                refused = self._disarm()
            case _:
                refused = Refused(f"{event.name} is not a request of the operator")
        if refused is not None:
            _log.info("request_refused event=%s reason=%r", event, refused.reason)
        return refused

    def fault(self, reason: str) -> bool:
        """End the match in FAULT; False when it was already over, the first reason stays.

        Cancels the jobs without waiting: the caller then calls halt.
        """
        if self._apply(Fault(reason), (reason,)) is not None:
            return False
        _log.error("fault reason=%r", reason)
        self._cancel_jobs()
        return True

    async def guard[*Ts](self, job: Callable[[*Ts], Coroutine[Any, Any, None]], *args: *Ts) -> None:
        """Run job(*args); its exception ends the match in FAULT, halts, then goes through.

        After the end, a job still there meets ports that refuse its commands: only logged.
        """
        try:
            await job(*args)
        except Exception as error:
            if not await self._end_in_fault(f"{type(error).__name__}: {error}"):
                _log.warning("late_error error=%r", error)
                return
            raise

    # Requests of the operator

    def _calibrate(self) -> Refused | None:
        # A calibration gives the robot the pose of its start: once it has left it, the operator
        # has to put it back there first
        running = self._state is MatchState.CALIBRATING and bool(self._jobs)
        refused = self._apply(MatchEvent.CALIBRATE, (_STOPPED if running else _RUNNING,))
        if refused is None:
            self._calibrated = False
            self._cancel_jobs()
            if not running:
                self._spawn(self._run_calibration)
        return refused

    async def _run_calibration(self) -> None:
        reason = await self._calibration.run()
        self._calibrated = reason is None
        self._publish(() if reason is None else (reason,))

    def _arm(self) -> Refused | None:
        if isinstance(refused := transition(self._state, MatchEvent.ARM), Refused):
            return refused
        readiness = self._readiness(self._ports.motion.status().get())
        if reasons := refusals(self._setup, self._settings, readiness):
            return Refused(", ".join(reasons))
        self._apply(MatchEvent.ARM)
        self._cancel_jobs()
        # Eager: the wait starts before request() returns, so that no pull is missed (RG F.6)
        self._spawn(self._wait_cord, eager=True)
        self._spawn(self._show_emergency_stop)
        return None

    def _disarm(self) -> Refused | None:
        if isinstance(refused := transition(self._state, MatchEvent.DISARM), Refused):
            return refused
        if self._pressed():  # tolerated in ARMED only: READY would end in FAULT
            return Refused(f"{_PRESSED}: release it first")
        self._apply(MatchEvent.DISARM)
        self._cancel_jobs()
        return None

    # Jobs of ARMED

    async def _wait_cord(self) -> None:
        t0 = await self._ports.start_switch.wait_pulled()
        if self._pressed():
            await self._end_in_fault(_PRESSED)
            return
        self._t0 = t0
        match = MatchClock(t0, self._setup.duration, self._setup.phase_starts)
        self._apply(MatchEvent.CORD_PULLED)
        self._cancel_jobs()
        self._spawn(self._stop_at_the_end, match)  # first: nothing of the match comes before it
        self._spawn(self._play, match)
        self._spawn(self._show_return, match)
        self._spawn(self._announce, t0)

    async def _show_emergency_stop(self) -> None:
        pressed = False
        while True:
            status = await self._ports.motion.status().wait_next(_SEVERAL_STATUSES)
            if status is not None and status.emergency_stop is not pressed:
                pressed = status.emergency_stop
                self._publish((_PRESSED,) if pressed else ())

    # Jobs of RUNNING and ENDING

    async def _stop_at_the_end(self, match: MatchClock) -> None:
        """Stop everything before the end of the match, whatever the strategy does (RG H.3)."""
        await self._clock.sleep_until(match.t0 + match.duration - self._settings.hard_stop_margin)
        self._apply(MatchEvent.T_END)
        self._cancel_jobs()
        await self._halt()

    async def _play(self, match: MatchClock) -> None:
        await self._endgame.run(self._executor.run(match), match)

    async def _show_return(self, match: MatchClock) -> None:
        status = await self._endgame.status().wait_for(lambda s: s.returning, match.duration)
        if status is not None:
            self._apply(MatchEvent.END_BUDGET)

    async def _announce(self, t0: float) -> None:
        for _ in range(_ANNOUNCES):
            await self._ports.remote_vision.send(MatchStarted(t0))
            await self._clock.sleep(_ANNOUNCE_PERIOD)

    # State

    def _apply(self, event: MatchEvent | Fault, reasons: tuple[str, ...] = ()) -> Refused | None:
        state = transition(self._state, event)
        if isinstance(state, Refused):
            return state
        _log.info("state_changed from=%s to=%s", self._state, state)
        self._state = state
        self._publish(reasons)
        return None

    def _publish(self, reasons: tuple[str, ...]) -> None:
        self._status.set(MatchStatus(self._state, reasons, self._t0))

    def _readiness(self, status: MotionStatus | None) -> Readiness:
        avoidance = self._avoidance.get()
        return Readiness(
            status=status,
            motor_link=self._ports.motion.link_ok(),
            actuators_link=self._ports.actuators.link_ok(),
            lidar_alive=avoidance is not None and avoidance.lidar_alive,
            calibrated=self._calibrated,
            cord_inserted=self._ports.start_switch.inserted(),
        )

    def _pressed(self) -> bool:
        status = self._ports.motion.status().get()
        return status is not None and status.emergency_stop

    async def _end_in_fault(self, reason: str) -> bool:
        if not self.fault(reason):
            return False
        await self._halt()
        return True

    async def _halt(self) -> None:
        await halt(self._ports.motion, self._ports.actuators)

    # Jobs

    def _spawn[*Ts](
        self, job: Callable[[*Ts], Coroutine[Any, Any, None]], *args: *Ts, eager: bool = False
    ) -> None:
        if self._tasks is None:
            raise RuntimeError("run() gives the group of the jobs first")
        task = self._tasks.create_task(self.guard(job, *args), eager_start=eager)
        self._jobs.add(task)
        task.add_done_callback(self._jobs.discard)

    def _cancel_jobs(self) -> None:
        """Cancel every job but the one that asks."""
        current = asyncio.current_task()
        for job in self._jobs:
            if job is not current:
                job.cancel()
