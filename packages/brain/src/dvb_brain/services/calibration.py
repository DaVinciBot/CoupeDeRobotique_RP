"""Calibration of the pose against the borders, before arming (TODO 8.1, ADR 0020).

The robot is placed by hand at the start of the strategy, so its pose is known within a few
centimetres only. It touches the borders its edition chose, each one giving a coordinate and the
heading (architecture 7.2), then comes back to the start.
"""

import logging
from dataclasses import replace

from dvb_brain.domain.calibration import BorderContact, CalibrationSettings
from dvb_brain.domain.geometry import Pose
from dvb_brain.domain.strategy_model import Move, MoveMode
from dvb_brain.ports.clock import Clock
from dvb_brain.services.navigator import Navigator, NavResult

_log = logging.getLogger("match.calibration")


class Calibration:
    def __init__(
        self,
        navigator: Navigator,
        clock: Clock,
        contacts: tuple[BorderContact, ...],
        start: Move,  # first move of the strategy: where the robot is placed, and comes back to
        settings: CalibrationSettings,
    ) -> None:
        if start.theta is None:
            raise ValueError("start: theta is missing, the calibration needs the start heading")
        self._navigator = navigator
        self._clock = clock
        self._contacts = contacts
        self._start = replace(start, max_speed=settings.speed, mode=MoveMode.FORWARD)
        self._start_pose = Pose(start.position.x, start.position.y, start.theta)
        self._settings = settings

    async def run(self) -> str | None:
        """Calibrate the pose: None once back at the start, else why it stopped where it is.

        Every move shares the timeout of the settings. Cancelling it stops the robot (ADR 0010).
        """
        deadline = self._clock.now() + self._settings.timeout
        reason = await self._run(deadline)
        if reason is None:
            _log.info("calibrated contacts=%d", len(self._contacts))
        else:
            _log.warning("calibration_failed reason=%r", reason)
        return reason

    async def _run(self, deadline: float) -> str | None:
        result = await self._navigator.set_pose(self._start_pose, deadline)
        if result is not NavResult.ARRIVED:
            return f"start pose: {result}"
        for contact in self._contacts:
            approach = replace(self._start, position=contact.approach, theta=None)
            result = await self._navigator.go_to(approach, deadline)
            if result is not NavResult.ARRIVED:
                return f"way to {contact.border}: {result}"
            result = await self._navigator.recalibrate(
                contact.border, self._settings.max_error, deadline
            )
            if result is not NavResult.ARRIVED:
                return f"contact with {contact.border}: {result}"
        result = await self._navigator.go_to(self._start, deadline)
        return None if result is NavResult.ARRIVED else f"way back to the start: {result}"
