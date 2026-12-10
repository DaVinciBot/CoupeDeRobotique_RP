"""End of the match: cut the strategy in time to end in an end zone (TODO 7.4, ADR 0019).

The return time is estimated each period on the map, the opponents left out. The return starts
when the time left reaches it plus the reserve of the strategy and one period, at once without a
path, or when the strategy ends. Once arrived, nothing stays held (RJ E.1.b, E.2.b). The timer of
the end of the match stays apart, in the match manager (TODO 8.1).
"""

import asyncio
import logging
import math
from collections.abc import Awaitable, Mapping
from dataclasses import dataclass

from dvb_brain.domain.actuators import ActuatorResult
from dvb_brain.domain.arena import Side
from dvb_brain.domain.endgame import EndgameSettings, end_poses, return_time
from dvb_brain.domain.geometry import Pose
from dvb_brain.domain.match_clock import MatchClock
from dvb_brain.domain.match_rules import MatchRules
from dvb_brain.domain.motion import MotionStatus
from dvb_brain.domain.planner import Path
from dvb_brain.domain.robot import RobotGeometry
from dvb_brain.domain.strategy_model import Move, MoveMode, Tolerance
from dvb_brain.ports.actuators import ActuatorPort
from dvb_brain.ports.clock import Clock
from dvb_brain.ports.deadline import until
from dvb_brain.ports.watch import Watch
from dvb_brain.services.navigator import Navigator, NavResult

_log = logging.getLogger("strategy.endgame")


@dataclass(frozen=True, slots=True)
class EndgameStatus:
    return_time: float | None  # s, to the first end pose with a path; None without one
    returning: bool


class Endgame:
    def __init__(
        self,
        navigator: Navigator,
        actuators: ActuatorPort,
        motion_status: Watch[MotionStatus],
        clock: Clock,
        rules: MatchRules,
        side: Side,
        geometry: RobotGeometry,
        settings: EndgameSettings,
        stow: Mapping[str, str],  # stowed position, by actuator
        reserve: float,  # s, end_reserve_s of the strategy
    ) -> None:
        # Arrived anywhere within the tolerance, the robot is entirely in its zone (RJ E.3.c)
        self._poses = end_poses(rules.end_zones(side), geometry.radius + settings.tolerance)
        if not self._poses:
            raise ValueError(f"no end pose of {side} where the robot fits whole")
        self._navigator = navigator
        self._actuators = actuators
        self._motion_status = motion_status
        self._clock = clock
        self._settings = settings
        self._stow = dict(stow)
        self._reserve = reserve
        self._status = Watch[EndgameStatus](clock)

    def status(self) -> Watch[EndgameStatus]:
        return self._status

    async def run(self, strategy: Awaitable[None], match: MatchClock) -> NavResult:
        """Play strategy until it is time to go back, then go back and leave nothing held.

        Return ARRIVED once in an end pose, the actuators released then stowed; TIMEOUT when the
        match ends first. An exception of the strategy goes through, without a return: the safety
        monitor makes it a FAULT (TODO 8.2). Cancelling run cancels the strategy or the return
        and awaits it: no command follows, and a cancelled go_to stops the robot (ADR 0010).
        """
        play = asyncio.ensure_future(strategy)
        try:
            estimate = await self._time_to_go(play, match)
        finally:
            play.cancel()
            await asyncio.wait((play,))
        if not play.cancelled() and (error := play.exception()) is not None:
            raise error  # raised by the strategy while it was cancelled: no return either
        self._status.set(EndgameStatus(estimate, returning=True))
        end = match.t0 + match.duration
        result = await self._go_back(end)
        if result is NavResult.ARRIVED:
            await self._leave_nothing_held(end)
        _log.info("endgame_end result=%s", result)
        return result

    async def _time_to_go(self, play: asyncio.Future[None], match: MatchClock) -> float | None:
        """Wait for the time to go back and return the last estimate; raise what play raises."""
        estimate = None
        while not play.done():
            now = self._clock.now()
            status = self._motion_status.get()
            if status is not None:  # before the first status of the board, no pose to start from
                estimate = self._return_time(status.pose)
                self._status.set(EndgameStatus(estimate, returning=False))
                remaining = match.remaining(now)
                if estimate is None:
                    _log.info("return_start reason=no_path remaining=%.2f", remaining)
                    return None
                if remaining <= estimate + self._reserve + self._settings.period:
                    _log.info(
                        "return_start reason=time remaining=%.2f return_time=%.2f",
                        remaining,
                        estimate,
                    )
                    return estimate
            # Until the strategy ends, one period at most: the shield keeps until from cancelling it
            await until(self._clock, asyncio.shield(play), now + self._settings.period)
        play.result()
        _log.info("return_start reason=strategy_end")
        return estimate

    def _return_time(self, pose: Pose) -> float | None:
        """Return the time from pose to the first end pose with a path, or None without one."""
        for end_pose in self._poses:
            path = self._navigator.path_to(pose.position, end_pose.position)
            if isinstance(path, Path):
                return return_time(path, pose.theta, self._settings)
        return None

    async def _go_back(self, end: float) -> NavResult:
        """Go to the first end pose reached, trying them in turn until the end of the match.

        An end pose an opponent takes gives NO_PATH or BLOCKED_BY_OPPONENT: the next is tried.
        """
        while self._clock.now() < end:
            for pose in self._poses:
                target = Move(
                    pose.position,
                    None,  # the footprint is a disc: no final rotation
                    self._settings.speed,
                    MoveMode.FORWARD,  # the lidar sees ahead all the way back
                    Tolerance(self._settings.tolerance, math.pi),
                )
                result = await self._navigator.go_to(target, end)
                if result in (NavResult.ARRIVED, NavResult.TIMEOUT):
                    return result
                _log.info("end_pose_missed x=%.3f y=%.3f result=%s", pose.x, pose.y, result)
            # Every pose missed: wait a period, never looping without the time going on
            await self._clock.sleep_until(min(self._clock.now() + self._settings.period, end))
        return NavResult.TIMEOUT

    async def _leave_nothing_held(self, end: float) -> None:
        """Release every actuator, then stow them, each by the end of the match."""
        await self._actuators.release_all(final=False)
        timeout = end - self._clock.now()
        if timeout <= 0.0:
            return
        async with asyncio.TaskGroup() as group:
            tasks = {
                actuator: group.create_task(self._actuators.command(actuator, position, timeout))
                for actuator, position in self._stow.items()
            }
        for actuator, task in tasks.items():
            if task.result() is not ActuatorResult.DONE:
                _log.warning("stow_failed actuator=%s result=%s", actuator, task.result())
