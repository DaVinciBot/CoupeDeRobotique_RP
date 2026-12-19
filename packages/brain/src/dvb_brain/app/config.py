"""Configuration of the robot, config/robot.json (architecture, section 5.6; ADR 0008).

The file is decoded at startup into SI dataclasses of the domain, which the services receive.
For now it holds the geometry and the navigation (TODO 5.1, 5.3, ADR 0013, 0014), the avoidance
and the MAX_ACCEL setting of the motor board it brakes at (TODO 6.1, ADR 0015), the return of the
end of the match (TODO 7.4, ADR 0019), the match, its safety and the calibration (TODO 8, ADR 0020)
and the lifetimes of the world model (TODO 4); TODO 9.1 adds the rest.
"""

from dataclasses import dataclass
from typing import Annotated, Literal

import msgspec

from dvb_brain.domain.calibration import CalibrationSettings
from dvb_brain.domain.decoding import Id, NonNegative, Positive, decode_json, field_error
from dvb_brain.domain.endgame import EndgameSettings
from dvb_brain.domain.navmap import NavigationSettings
from dvb_brain.domain.readiness import MatchSettings
from dvb_brain.domain.robot import RobotGeometry
from dvb_brain.domain.safety import SafetySettings
from dvb_brain.domain.safety_zone import AvoidanceSettings
from dvb_brain.domain.units import deg_to_rad, mm_to_m
from dvb_brain.domain.world import WorldLifetimes


@dataclass(frozen=True, slots=True)
class RobotConfig:
    geometry: RobotGeometry
    navigation: NavigationSettings
    avoidance: AvoidanceSettings
    endgame: EndgameSettings
    match: MatchSettings
    safety: SafetySettings
    calibration: CalibrationSettings
    world: WorldLifetimes
    # Fields whose value is not known yet, e.g. "geometry.radius_mm": TODO 9.1 refuses them in
    # the match profile.
    provisional: frozenset[str]


def parse_robot_config(data: bytes) -> RobotConfig:
    """Decode the content of a robot.json file and convert it to SI.

    Raise a SchemaError that names the field and the value.
    """
    raw = decode_json(data, _RobotFile)
    for i, path in enumerate(raw.provisional):
        _check_field(raw, f"$.provisional[{i}]", path)
    return RobotConfig(
        geometry=RobotGeometry(
            radius=mm_to_m(raw.geometry.radius_mm), rear=mm_to_m(raw.geometry.rear_mm)
        ),
        navigation=NavigationSettings(
            margin=mm_to_m(raw.navigation.margin_mm),
            turn_penalty=mm_to_m(raw.navigation.turn_penalty_mm),
            reverse_max_distance=mm_to_m(raw.navigation.reverse_max_distance_mm),
            reverse_min_gain=deg_to_rad(raw.navigation.reverse_min_gain_deg),
            reverse_max_speed=raw.navigation.reverse_max_speed_mps,
        ),
        avoidance=_avoidance(raw.navigation.avoidance, raw.control),
        endgame=EndgameSettings(
            speed=raw.endgame.speed_mps,
            accel=raw.control.max_accel_mps2,  # one value, the board's (ADR 0010)
            angular_speed=deg_to_rad(raw.endgame.angular_speed_dps),
            tolerance=mm_to_m(raw.endgame.tolerance_mm),
            period=raw.endgame.period_s,
        ),
        match=MatchSettings(
            hard_stop_margin=raw.match.hard_stop_margin_s, vbat_min=raw.match.vbat_min_v
        ),
        safety=SafetySettings(
            heartbeat_period=raw.safety.heartbeat_period_s,
            status_timeout=raw.safety.status_timeout_s,
            max_loop_lag=raw.safety.max_loop_lag_s,
        ),
        calibration=CalibrationSettings(
            speed=raw.calibration.speed_mps,
            max_error=mm_to_m(raw.calibration.max_error_mm),
            timeout=raw.calibration.timeout_s,
        ),
        world=WorldLifetimes(
            lidar_tracks=raw.world.lidar_tracks_ttl_s,
            remote=raw.world.remote_ttl_s,
            element_seen=raw.world.element_seen_ttl_s,
            odometry_history=raw.world.odometry_history_s,
        ),
        provisional=frozenset(raw.provisional),
    )


def _avoidance(raw: _AvoidanceSection, control: _ControlSection) -> AvoidanceSettings:
    return AvoidanceSettings(
        reaction_time=raw.reaction_time_s,
        # The zone brakes at the MAX_ACCEL setting the board receives: one value (ADR 0010)
        decel=control.max_accel_mps2,
        margin=mm_to_m(raw.margin_mm),
        reduced_margin=mm_to_m(raw.reduced_margin_mm),
        reduced_speed=raw.reduced_speed_mps,
        lookahead=mm_to_m(raw.lookahead_mm),
        slowdown_speed=raw.slowdown_speed_mps,
        mask_margin=mm_to_m(raw.mask_margin_mm),
        wait=raw.wait_s,
        max_stops=raw.max_stops,
    )


def _check_field(raw: _RobotFile, at: str, path: str) -> None:
    """Check that path, such as "geometry.radius_mm", names a value of the file."""
    node: object = raw
    for name in path.split("."):
        if not isinstance(node, msgspec.Struct) or name not in node.__struct_fields__:
            raise field_error(at, "no such field", path)
        node = getattr(node, name)
    if isinstance(node, msgspec.Struct):
        raise field_error(at, "names a section, not a value", path)


# Schema of robot.json: lengths in mm, angles in degrees, times in s, speeds in m/s,
# accelerations in m/s², voltages in V.

_PositiveInt = Annotated[int, msgspec.Meta(ge=1)]


class _GeometrySection(msgspec.Struct, forbid_unknown_fields=True):
    radius_mm: Positive
    rear_mm: Positive


# No field turns the avoidance off: disabling it disqualifies the team (RG H.4, ADR 0015).
class _AvoidanceSection(msgspec.Struct, forbid_unknown_fields=True):
    reaction_time_s: Positive
    margin_mm: NonNegative
    reduced_margin_mm: NonNegative
    reduced_speed_mps: Positive
    lookahead_mm: Positive
    slowdown_speed_mps: Positive
    mask_margin_mm: NonNegative
    wait_s: NonNegative
    max_stops: _PositiveInt


class _NavigationSection(msgspec.Struct, forbid_unknown_fields=True):
    margin_mm: NonNegative
    turn_penalty_mm: NonNegative
    reverse_max_distance_mm: Positive
    reverse_min_gain_deg: NonNegative
    reverse_max_speed_mps: Positive
    avoidance: _AvoidanceSection


# The settings of the motor board (ADR 0003): TODO 9.1 adds the others, sent by TODO 8.1.
class _ControlSection(msgspec.Struct, forbid_unknown_fields=True):
    max_accel_mps2: Positive  # MAX_ACCEL, also the deceleration of stop(SMOOTH) (ADR 0010)


class _EndgameSection(msgspec.Struct, forbid_unknown_fields=True):
    speed_mps: Positive
    angular_speed_dps: Positive
    tolerance_mm: Positive
    period_s: Positive


class _MatchSection(msgspec.Struct, forbid_unknown_fields=True):
    hard_stop_margin_s: Positive
    vbat_min_v: Positive


class _SafetySection(msgspec.Struct, forbid_unknown_fields=True):
    heartbeat_period_s: Positive
    status_timeout_s: Positive
    max_loop_lag_s: Positive


class _CalibrationSection(msgspec.Struct, forbid_unknown_fields=True):
    speed_mps: Positive
    max_error_mm: Positive
    timeout_s: Positive


class _WorldSection(msgspec.Struct, forbid_unknown_fields=True):
    lidar_tracks_ttl_s: Positive
    remote_ttl_s: Positive
    element_seen_ttl_s: Positive
    odometry_history_s: Positive


class _RobotFile(msgspec.Struct, forbid_unknown_fields=True):
    schema_version: Literal[1]
    kind: Literal["cdr.robot"]
    geometry: _GeometrySection
    navigation: _NavigationSection
    control: _ControlSection
    endgame: _EndgameSection
    match: _MatchSection
    safety: _SafetySection
    calibration: _CalibrationSection
    world: _WorldSection
    provisional: list[Id] = []
