"""Navigator: takes the robot to a target of the strategy, or against a border (TODO 5.4).

It plans with the planner (5.2), runs the moves of motion_plan (5.3) one at a time and bounds
each wait on the Clock (ADR 0010). The pose comes from the motion port; the world model gives
the opponents, our constructions and the elements in place (ADR 0014). When the avoidance stops
a move, it waits for the way to clear, plans again, and gives up after a few stops (TODO 6.3,
ADR 0015); it never starts a move while the lidar is mute (section 8.5).
"""

import logging
import math
from dataclasses import replace
from enum import StrEnum, auto

from dvb_brain.domain.arena import Arena, Side
from dvb_brain.domain.geometry import Pose, Vec2
from dvb_brain.domain.match_rules import MatchRules
from dvb_brain.domain.motion import MotionState, MotionStatus, MoveCommand, MoveKind
from dvb_brain.domain.motion_plan import (
    Border,
    border_heading,
    calibrated_pose,
    moves_along,
    position_reached,
    reached,
)
from dvb_brain.domain.navmap import NavigationSettings
from dvb_brain.domain.planner import NoPath, Path, Planner
from dvb_brain.domain.robot import RobotGeometry
from dvb_brain.domain.safety_zone import AvoidanceSettings, unmasked, way_blocked
from dvb_brain.domain.strategy_model import Move
from dvb_brain.domain.world import Track, WorldModel, WorldSnapshot
from dvb_brain.ports.clock import Clock
from dvb_brain.ports.deadline import until
from dvb_brain.ports.motion import MotionPort
from dvb_brain.ports.watch import Watch
from dvb_brain.services.avoidance import AvoidanceStatus, ObstacleStop, StopCause

_log = logging.getLogger("nav.navigator")

# New plans when the robot arrives out of the tolerance of the step: the board says ARRIVED within
# its own tolerances, so trying again and again would go round in circles (ADR 0014).
CORRECTIONS = 1


class NavResult(StrEnum):
    ARRIVED = auto()
    BLOCKED_BY_OPPONENT = auto()  # stopped by opponents max_stops times, or no path after a stop
    NO_PATH = auto()
    TIMEOUT = auto()
    MOTION_FAULT = auto()  # a move ended BLOCKED or STOPPED, or arrived out of tolerance


class Navigator:
    def __init__(
        self,
        motion: MotionPort,
        clock: Clock,
        world: WorldModel,
        arena: Arena,
        side: Side,
        rules: MatchRules,
        geometry: RobotGeometry,
        settings: NavigationSettings,
        avoidance: Watch[AvoidanceStatus],
        avoidance_settings: AvoidanceSettings,
    ) -> None:
        self._motion = motion
        self._clock = clock
        self._world = world
        self._arena = arena
        self._side = side
        self._rules = rules
        self._geometry = geometry
        self._settings = settings
        self._avoidance = avoidance
        self._avoidance_settings = avoidance_settings
        self._planner = Planner(arena, side, geometry, settings, world.snapshot(clock.now()))

    async def go_to(self, target: Move, deadline: float) -> NavResult:
        """Take the robot to target before deadline (s, on the Clock), then check its arrival.

        Each new plan, the correction included, goes from the measured pose to the absolute
        target. A move the avoidance stops for an opponent is not a fault: the navigator waits
        for the way to clear, then plans again with the opponents as obstacles; at the
        max_stops-th stop, or without a path after a stop, BLOCKED_BY_OPPONENT. Never forcing
        its way: the avoidance watches each move (ADR 0015). Cancelling go_to stops the robot
        (ADR 0010).
        """
        _check_deadline(deadline)
        status = await self._still(deadline)
        if status is None:
            return NavResult.TIMEOUT
        pose = status.pose
        plans = 0  # plans run to their end: the first one, then the correction (ADR 0014)
        stops = 0  # moves stopped by an opponent
        while not reached(pose, target):
            if plans > CORRECTIONS:
                return NavResult.MOTION_FAULT
            if not await self._lidar_alive(deadline):  # plan with the tracks of a live lidar
                return NavResult.TIMEOUT
            moves = self._moves(pose, target)
            if moves is None:
                return NavResult.BLOCKED_BY_OPPONENT if stops else NavResult.NO_PATH
            plans += 1
            for cmd in moves:
                status = await self._move(cmd, deadline)
                if status is None:
                    return NavResult.TIMEOUT
                pose = status.pose
                if status.state is MotionState.ARRIVED:
                    continue
                stop = self._stopped_by_avoidance(status)
                if stop is None:
                    return NavResult.MOTION_FAULT
                plans -= 1  # planning again after a stop is not a correction
                if stop.cause is StopCause.OBSTACLE:
                    stops += 1
                    if stops >= self._avoidance_settings.max_stops:
                        return NavResult.BLOCKED_BY_OPPONENT
                    await self._wait_clear(cmd, deadline)
                # After a mute lidar, the next plan waits for it to come back
                still = await self._still(deadline)
                if still is None:
                    return NavResult.TIMEOUT
                pose = still.pose
                break
        return NavResult.ARRIVED

    def path_to(self, start: Vec2, goal: Vec2) -> Path | NoPath:
        """Return the path from start to goal on the map of now, the opponents left out.

        For the estimate of the return time (TODO 7.4, ADR 0019): an opponent moves, the map and
        the forbidden zones of the rules stay.
        """
        world = self._world.snapshot(self._clock.now())
        self._planner = self._planner.updated(world)
        return self._planner.plan(start, goal, (), self._rules.forbidden_zones(self._side, world))

    async def push_until_blocked(self, distance: float, deadline: float) -> MotionStatus | None:
        """Push in a straight line, backwards when distance < 0, until both wheels block.

        Return the final status, BLOCKED on contact or ARRIVED after |distance| without one, or
        None at the deadline. Backwards, the lidar sees nothing: short and slow (ADR 0014).
        """
        _check_deadline(deadline)
        if not (math.isfinite(distance) and distance != 0.0):
            raise ValueError(f"distance must be finite and not 0, got {distance}")
        if distance < -self._settings.reverse_max_distance:
            raise ValueError(
                f"distance must not back up over {self._settings.reverse_max_distance} m, "
                f"got {distance}"
            )
        # 0: the board limit, a push being bounded by its PUSH_VOLTAGE anyway (ADR 0010)
        max_speed = self._settings.reverse_max_speed if distance < 0.0 else 0.0
        cmd = MoveCommand(MoveKind.PUSH_UNTIL_BLOCKED, distance=distance, max_speed=max_speed)
        return await self._move(cmd, deadline)

    async def straight(
        self, distance: float, max_speed: float, deadline: float
    ) -> MotionStatus | None:
        """Move in a straight line, backwards when distance < 0, at max_speed at most (m/s).

        For the short moves of an action: an approach, a backing off (ADR 0017). Like every move
        of the navigator, it starts only while the lidar is alive; the avoidance slows down a
        GOTO only, so the action chooses a low speed itself (ADR 0015). Backwards, the lidar sees
        nothing: within reverse_max_distance and reverse_max_speed (ADR 0014). Return the final
        status, or None at the deadline.
        """
        _check_deadline(deadline)
        if not (math.isfinite(distance) and distance != 0.0):
            raise ValueError(f"distance must be finite and not 0, got {distance}")
        if not (math.isfinite(max_speed) and max_speed > 0.0):
            raise ValueError(f"max_speed must be finite and > 0, got {max_speed}")
        if distance < 0.0:
            if distance < -self._settings.reverse_max_distance:
                raise ValueError(
                    f"distance must not back up over {self._settings.reverse_max_distance} m, "
                    f"got {distance}"
                )
            if max_speed > self._settings.reverse_max_speed:
                raise ValueError(
                    f"max_speed must not exceed {self._settings.reverse_max_speed} m/s backwards, "
                    f"got {max_speed}"
                )
        cmd = MoveCommand(MoveKind.STRAIGHT, distance=distance, max_speed=max_speed)
        return await self._move(cmd, deadline)

    async def recalibrate(self, border: Border, max_error: float, deadline: float) -> NavResult:
        """Push the rear against border, then set the pose it gives (architecture 7.2).

        The lidar sees nothing behind: a contact more than max_error away from where the odometry
        puts the border is something else, and the pose stays as it was (ADR 0020). ARRIVED once
        the pose is set; MOTION_FAULT on a contact too early or none, when a move stops, or with
        the border too far for a push, which goes backwards, reverse_max_distance at most
        (ADR 0014); TIMEOUT at the deadline.
        """
        _check_deadline(deadline)
        before = await self._still(deadline)
        if before is None:
            return NavResult.TIMEOUT
        distance = self._border_error(border, before.pose) + max_error
        if distance > self._settings.reverse_max_distance:
            _log.warning("border_out_of_reach border=%s distance=%.3f", border, distance)
            return NavResult.MOTION_FAULT
        turn = MoveCommand(MoveKind.ROTATE_TO, theta=border_heading(border))
        turned = await self._move(turn, deadline)
        if turned is None:
            return NavResult.TIMEOUT
        if turned.state is not MotionState.ARRIVED:
            return NavResult.MOTION_FAULT
        pushed = await self.push_until_blocked(-distance, deadline)
        if pushed is None:
            return NavResult.TIMEOUT
        if pushed.state is not MotionState.BLOCKED:
            _log.warning("border_not_found border=%s distance=%.3f", border, distance)
            return NavResult.MOTION_FAULT
        still = await self._still(deadline)  # reset_pose needs a robot that does not move
        if still is None:
            return NavResult.TIMEOUT
        error = self._border_error(border, still.pose)
        if error > max_error:
            _log.warning("contact_refused border=%s error=%.3f", border, error)
            return NavResult.MOTION_FAULT
        _log.info("contact border=%s error=%.3f", border, error)
        return await self._reset_pose(self._at_border(border, still.pose), deadline)

    async def set_pose(self, pose: Pose, deadline: float) -> NavResult:
        """Set the pose of a robot put there by hand: ARRIVED, or TIMEOUT at the deadline.

        Waits for a new status of a robot that does not move: after a cancelled move, the last
        one may still say STOPPED while the robot brakes (ADR 0011).
        """
        _check_deadline(deadline)
        statuses = self._motion.status()
        while True:
            status = await statuses.wait_next(deadline - self._clock.now())
            if status is None:
                return NavResult.TIMEOUT
            if status.state is not MotionState.MOVING:
                return await self._reset_pose(pose, deadline)

    def _at_border(self, border: Border, pose: Pose) -> Pose:
        """Return the pose of the robot with its rear against border, at the place of pose."""
        arena = self._arena
        return calibrated_pose(border, pose, arena.width, arena.depth, self._geometry.rear)

    def _border_error(self, border: Border, pose: Pose) -> float:
        """Return how far pose is from the contact with border, in m."""
        return (self._at_border(border, pose).position - pose.position).norm()

    def _moves(self, pose: Pose, target: Move) -> tuple[MoveCommand, ...] | None:
        """Return the moves from pose to target, or None when there is no path."""
        if position_reached(pose, target):
            path = Path((pose.position,))  # no GOTO on the spot: its direction is undefined
        else:
            world = self._world.snapshot(self._clock.now())
            self._planner = self._planner.updated(world)
            opponents = self._opponents(world)
            forbidden = self._rules.forbidden_zones(self._side, world)
            planned = self._planner.plan(pose.position, target.position, opponents, forbidden)
            if isinstance(planned, NoPath):
                return None
            path = planned
        return moves_along(
            path, pose.theta, target.mode, target.theta, target.max_speed, self._settings
        )

    def _opponents(self, world: WorldSnapshot) -> tuple[Track, ...]:
        """Return the opponents the avoidance sees, grown by the margin of its zone (ADR 0015).

        The tracks on our constructions are masked, as by the avoidance: the construction is
        already an obstacle of the map. A way around an opponent stays out of the safety zone:
        passing it does not stop the robot.
        """
        settings = self._avoidance_settings
        constructions = [c.value.footprint for c in world.our_constructions.values()]
        tracks = unmasked((t.value for t in world.opponents), constructions, settings.mask_margin)
        return tuple(replace(t, radius=t.radius + settings.margin) for t in tracks)

    async def _move(self, cmd: MoveCommand, deadline: float) -> MotionStatus | None:
        """Run one move and return its final status, or None at the deadline.

        The move starts only while the lidar is alive (section 8.5). At the deadline the move
        is cancelled, which stops the robot (ADR 0010).
        """
        if self._clock.now() >= deadline or not await self._lidar_alive(deadline):
            return None
        return await until(self._clock, self._motion.move(cmd), deadline)

    async def _lidar_alive(self, deadline: float) -> bool:
        """Wait until the avoidance sees the lidar alive; False at the deadline."""
        alive = await self._avoidance.wait_for(
            lambda status: status.lidar_alive, deadline - self._clock.now()
        )
        return alive is not None

    def _stopped_by_avoidance(self, status: MotionStatus) -> ObstacleStop | None:
        """Return the stop of the avoidance that ended this move, if it did."""
        avoidance = self._avoidance.get()
        stop = None if avoidance is None else avoidance.last_stop
        if status.state is not MotionState.STOPPED or stop is None:
            return None
        return stop if stop.move_id == status.move_id else None

    async def _wait_clear(self, interrupted: MoveCommand, deadline: float) -> None:
        """Wait, for wait at most, until no opponent is on the way of the interrupted move.

        The way is the straight line to the target of a GOTO, or the robot itself for a turn.
        Checked at each status of the avoidance, so at each lidar scan.
        """
        end = min(self._clock.now() + self._avoidance_settings.wait, deadline)
        while self._way_blocked(interrupted):
            remaining = end - self._clock.now()
            if remaining <= 0.0 or await self._avoidance.wait_next(remaining) is None:
                return

    def _way_blocked(self, interrupted: MoveCommand) -> bool:
        status = self._motion.status().get()
        if status is None:
            return True
        here = status.pose.position
        goal = Vec2(interrupted.x, interrupted.y) if interrupted.kind is MoveKind.GOTO else here
        opponents = self._opponents(self._world.snapshot(self._clock.now()))
        return way_blocked(here, goal, opponents, self._planner.clearance)

    async def _still(self, deadline: float) -> MotionStatus | None:
        """Return a status of a robot that does not move, or None at the deadline.

        After a cancelled move, the robot still brakes: its pose is not yet the one to start from.
        """
        return await self._motion.status().wait_for(
            lambda status: status.state is not MotionState.MOVING, deadline - self._clock.now()
        )

    async def _reset_pose(self, pose: Pose, deadline: float) -> NavResult:
        async def reset() -> NavResult:
            await self._motion.reset_pose(pose)
            return NavResult.ARRIVED

        return await until(self._clock, reset(), deadline) or NavResult.TIMEOUT


def _check_deadline(deadline: float) -> None:
    """Refuse a deadline that is not finite: on the robot, the Clock would wait for ever."""
    if not math.isfinite(deadline):
        raise ValueError(f"deadline must be finite, got {deadline}")
