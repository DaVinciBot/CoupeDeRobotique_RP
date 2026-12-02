"""Avoidance: stops and slows the robot on the lidar tracks (TODO 6.2, architecture 8.4, 8.5).

One turn per lidar scan. The tracks are those of the scan just received: the lidar is what the
avoidance trusts, without waiting for the task that fills the world model. The pose and the
speed are those of the last status of the motor board, as for the Navigator (ADR 0014); our
constructions and the elements in place come from the snapshot of the world model (ADR 0015).

Nothing turns it off: disabling the avoidance on purpose disqualifies the team (RG H.4).
"""

from dataclasses import dataclass
from enum import StrEnum, auto

from dvb_brain.domain.arena import Arena
from dvb_brain.domain.motion import MotionState, StopMode
from dvb_brain.domain.robot import RobotGeometry
from dvb_brain.domain.safety_zone import AvoidanceSettings, decide, known_footprints
from dvb_brain.domain.world import Track, TrackSet, WorldModel
from dvb_brain.ports.clock import Clock
from dvb_brain.ports.lidar import LidarPort
from dvb_brain.ports.motion import MotionPort
from dvb_brain.ports.watch import Watch


class StopCause(StrEnum):
    OBSTACLE = auto()  # a track in the safety zone
    LIDAR_MUTE = auto()  # no scan for the lifetime of the tracks (section 8.5)


@dataclass(frozen=True, slots=True)
class ObstacleStop:
    """A move the avoidance stopped: the Navigator tells it from another STOPPED (TODO 6.3)."""

    move_id: int
    stamp: float  # s, on the Clock
    cause: StopCause
    tracks: tuple[Track, ...]  # those in the safety zone; none when the lidar is mute


@dataclass(frozen=True, slots=True)
class AvoidanceStatus:
    """Published at each turn: once per scan, or once per status of the board while it is mute."""

    stamp: float  # s, on the Clock
    lidar_alive: bool  # a scan came within the timeout: a move may start (section 8.5)
    last_stop: ObstacleStop | None


class Avoidance:
    def __init__(
        self,
        motion: MotionPort,
        lidar: LidarPort,
        clock: Clock,
        world: WorldModel,
        arena: Arena,
        geometry: RobotGeometry,
        settings: AvoidanceSettings,
        lidar_timeout: float,  # s, without a scan the lidar is mute (world.lidar_tracks_ttl_s)
    ) -> None:
        self._motion = motion
        self._lidar = lidar
        self._clock = clock
        self._world = world
        self._arena = arena
        self._geometry = geometry
        self._settings = settings
        self._lidar_timeout = lidar_timeout
        self._status = Watch[AvoidanceStatus](clock)
        self._alive = False
        self._last_stop: ObstacleStop | None = None
        self._step: tuple[int, float | None] = (0, None)  # move_id, speed step it was sent

    def status(self) -> Watch[AvoidanceStatus]:
        return self._status

    async def run(self) -> None:
        """Watch the lidar until cancelled: a task of the TaskGroup of the brain (TODO 9.2)."""
        tracks = self._lidar.tracks()
        while True:
            scan = await tracks.wait_next(self._lidar_timeout)
            if scan is None:
                scan = await self._while_mute(tracks)
            self._alive = True
            await self._react(scan)
            self._publish()

    async def _while_mute(self, tracks: Watch[TrackSet]) -> TrackSet:
        """Stop the robot at each status of the board until a scan comes, and return it (8.5).

        A move sent just before the lidar is found mute may show MOVING just after: waiting for
        another lidar timeout would let it run blind.
        """
        self._alive = False
        last = tracks.get()
        statuses = self._motion.status()
        while True:
            await self._react(None)
            self._publish()
            await statuses.wait_next(self._lidar_timeout)
            scan = tracks.get()
            if scan is not None and scan is not last:
                return scan

    async def _react(self, scan: TrackSet | None) -> None:
        status = self._motion.status().get()
        if status is None or status.state is not MotionState.MOVING:
            return
        stopped = self._last_stop
        if stopped is not None and stopped.move_id == status.move_id:
            # The board does not acknowledge a stop: send it again while the robot moves
            await self._motion.stop(StopMode.SMOOTH)
            return
        if scan is None:
            await self._stop(status.move_id, StopCause.LIDAR_MUTE, ())
            return
        world = self._world.snapshot(self._clock.now())
        decision = decide(
            status.pose,
            status.v,
            status.omega,
            scan.tracks,
            known_footprints(self._arena, world),
            [c.value.footprint for c in world.our_constructions.values()],
            self._geometry.radius,
            self._settings,
        )
        if decision.stop:
            await self._stop(status.move_id, StopCause.OBSTACLE, decision.stop)
        elif decision.translating:
            await self._set_step(status.move_id, decision.speed_cap)

    async def _stop(self, move_id: int, cause: StopCause, tracks: tuple[Track, ...]) -> None:
        """Publish the stop, then send it: the Navigator finds it when the move ends STOPPED."""
        self._last_stop = ObstacleStop(move_id, self._clock.now(), cause, tracks)
        self._publish()
        await self._motion.stop(StopMode.SMOOTH)

    async def _set_step(self, move_id: int, step: float | None) -> None:
        """Send the speed step when it changes: each resend resets the block detection."""
        sent_id, sent = self._step
        if sent_id != move_id:
            sent = None  # a new GOTO starts at its own max_speed
        if step == sent:
            return
        if await self._motion.set_max_speed(step):
            self._step = (move_id, step)

    def _publish(self) -> None:
        self._status.set(AvoidanceStatus(self._clock.now(), self._alive, self._last_stop))
