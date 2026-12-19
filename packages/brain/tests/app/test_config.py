import copy
import math
from pathlib import Path
from typing import Any

import msgspec
import pytest

from dvb_brain.app.config import parse_robot_config
from dvb_brain.app.files import load_file
from dvb_brain.domain.calibration import CalibrationSettings
from dvb_brain.domain.decoding import SchemaError
from dvb_brain.domain.endgame import EndgameSettings
from dvb_brain.domain.navmap import NavigationSettings
from dvb_brain.domain.readiness import MatchSettings
from dvb_brain.domain.robot import RobotGeometry
from dvb_brain.domain.safety import SafetySettings
from dvb_brain.domain.safety_zone import AvoidanceSettings
from dvb_brain.domain.world import WorldLifetimes

ROBOT_CONFIG = Path(__file__).parents[4] / "config" / "robot.json"


def valid_document() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "kind": "cdr.robot",
        "geometry": {"radius_mm": 250, "rear_mm": 140},
        "navigation": {
            "margin_mm": 20,
            "turn_penalty_mm": 100,
            "reverse_max_distance_mm": 250,
            "reverse_min_gain_deg": 30,
            "reverse_max_speed_mps": 0.15,
            "avoidance": {
                "reaction_time_s": 0.2,
                "margin_mm": 40,
                "reduced_margin_mm": 15,
                "reduced_speed_mps": 0.25,
                "lookahead_mm": 600,
                "slowdown_speed_mps": 0.35,
                "mask_margin_mm": 25,
                "wait_s": 2,
                "max_stops": 4,
            },
        },
        "control": {"max_accel_mps2": 1.5},
        "endgame": {
            "speed_mps": 0.4,
            "angular_speed_dps": 120,
            "tolerance_mm": 30,
            "period_s": 0.25,
        },
        "match": {"hard_stop_margin_s": 0.6, "vbat_min_v": 15},
        "safety": {"heartbeat_period_s": 0.04, "status_timeout_s": 0.25, "max_loop_lag_s": 0.08},
        "calibration": {"speed_mps": 0.2, "max_error_mm": 40, "timeout_s": 25},
        "world": {
            "lidar_tracks_ttl_s": 0.25,
            "remote_ttl_s": 0.5,
            "element_seen_ttl_s": 3,
            "odometry_history_s": 1.5,
        },
    }


def encode(document: dict[str, Any]) -> bytes:
    return msgspec.json.encode(document)


def test_parse_robot_config_gives_the_world_lifetimes() -> None:
    config = parse_robot_config(encode(valid_document()))

    assert config.world == WorldLifetimes(
        lidar_tracks=0.25, remote=0.5, element_seen=3.0, odometry_history=1.5
    )


def test_parse_robot_config_gives_the_geometry_and_navigation_in_si() -> None:
    config = parse_robot_config(encode(valid_document()))

    assert config.geometry == RobotGeometry(radius=0.25, rear=0.14)
    assert config.navigation == NavigationSettings(
        margin=0.02,
        turn_penalty=0.1,
        reverse_max_distance=0.25,
        reverse_min_gain=math.radians(30),
        reverse_max_speed=0.15,
    )
    assert config.provisional == frozenset()


def test_parse_robot_config_gives_the_avoidance_in_si_braking_at_max_accel() -> None:
    config = parse_robot_config(encode(valid_document()))

    # The deceleration of the zone is the MAX_ACCEL setting of the motor board (ADR 0010)
    assert config.avoidance == AvoidanceSettings(
        reaction_time=0.2,
        decel=1.5,
        margin=0.04,
        reduced_margin=0.015,
        reduced_speed=0.25,
        lookahead=0.6,
        slowdown_speed=0.35,
        mask_margin=0.025,
        wait=2.0,
        max_stops=4,
    )


def test_parse_robot_config_gives_the_endgame_in_si_at_max_accel() -> None:
    config = parse_robot_config(encode(valid_document()))

    # The return is estimated at the MAX_ACCEL setting of the motor board (ADR 0010, 0019)
    assert config.endgame == EndgameSettings(
        speed=0.4, accel=1.5, angular_speed=math.radians(120), tolerance=0.03, period=0.25
    )


def test_parse_robot_config_gives_the_match_safety_and_calibration_in_si() -> None:
    config = parse_robot_config(encode(valid_document()))

    assert config.match == MatchSettings(hard_stop_margin=0.6, vbat_min=15.0)
    assert config.safety == SafetySettings(
        heartbeat_period=0.04, status_timeout=0.25, max_loop_lag=0.08
    )
    assert config.calibration == CalibrationSettings(speed=0.2, max_error=0.04, timeout=25.0)


def test_parse_robot_config_keeps_the_provisional_fields() -> None:
    document = valid_document()
    document["provisional"] = [
        "geometry.radius_mm",
        "navigation.margin_mm",
        "navigation.avoidance.margin_mm",
        "control.max_accel_mps2",
    ]

    config = parse_robot_config(encode(document))

    assert config.provisional == {
        "geometry.radius_mm",
        "navigation.margin_mm",
        "navigation.avoidance.margin_mm",
        "control.max_accel_mps2",
    }


@pytest.mark.parametrize(
    ("provisional", "expected"),
    [
        (["geometry.diameter_mm"], "$.provisional[0]: no such field, got 'geometry.diameter_mm'"),
        (["world.remote_ttl_s", "radius_mm"], "$.provisional[1]: no such field, got 'radius_mm'"),
        (["geometry"], "$.provisional[0]: names a section, not a value, got 'geometry'"),
    ],
)
def test_parse_robot_config_refuses_a_provisional_field_that_does_not_exist(
    provisional: list[str], expected: str
) -> None:
    document = valid_document()
    document["provisional"] = provisional

    with pytest.raises(SchemaError) as error:
        parse_robot_config(encode(document))

    assert str(error.value) == expected


@pytest.mark.parametrize(
    ("path", "value", "expected"),
    [
        (("kind",), "cdr.match", "$.kind: Invalid enum value 'cdr.match'"),
        (
            ("world", "lidar_tracks_ttl_s"),
            0,
            "$.world.lidar_tracks_ttl_s: Expected `float` > 0.0, got 0",
        ),
        (("world", "remote_ttl_s"), -1, "$.world.remote_ttl_s: Expected `float` > 0.0, got -1"),
        (("world", "colour"), "red", "$.world: Object contains unknown field `colour`"),
        (
            ("match", "hard_stop_margin_s"),
            0,
            "$.match.hard_stop_margin_s: Expected `float` > 0.0, got 0",
        ),
        (
            ("safety", "status_timeout_s"),
            0,
            "$.safety.status_timeout_s: Expected `float` > 0.0, got 0",
        ),
        (
            ("calibration", "max_error_mm"),
            -5,
            "$.calibration.max_error_mm: Expected `float` > 0.0, got -5",
        ),
        (("geometry", "radius_mm"), 0, "$.geometry.radius_mm: Expected `float` > 0.0, got 0"),
        (("geometry", "rear_mm"), 0, "$.geometry.rear_mm: Expected `float` > 0.0, got 0"),
        (
            ("navigation", "margin_mm"),
            -1,
            "$.navigation.margin_mm: Expected `float` >= 0.0, got -1",
        ),
        (
            ("navigation", "turn_penalty_mm"),
            -5,
            "$.navigation.turn_penalty_mm: Expected `float` >= 0.0, got -5",
        ),
        (
            ("navigation", "reverse_max_distance_mm"),
            0,
            "$.navigation.reverse_max_distance_mm: Expected `float` > 0.0, got 0",
        ),
        (
            ("navigation", "reverse_min_gain_deg"),
            -1,
            "$.navigation.reverse_min_gain_deg: Expected `float` >= 0.0, got -1",
        ),
        (
            ("navigation", "reverse_max_speed_mps"),
            0,
            "$.navigation.reverse_max_speed_mps: Expected `float` > 0.0, got 0",
        ),
        # No switch turns the avoidance off: disabling it disqualifies the team (RG H.4, ADR 0015)
        (
            ("navigation", "avoidance", "enabled"),
            False,
            "$.navigation.avoidance: Object contains unknown field `enabled`",
        ),
        (
            ("navigation", "avoidance", "wait_s"),
            -1,
            "$.navigation.avoidance.wait_s: Expected `float` >= 0.0, got -1",
        ),
        (
            ("navigation", "avoidance", "max_stops"),
            0,
            "$.navigation.avoidance.max_stops: Expected `int` >= 1, got 0",
        ),
        (
            ("navigation", "avoidance", "reaction_time_s"),
            0,
            "$.navigation.avoidance.reaction_time_s: Expected `float` > 0.0, got 0",
        ),
        (
            ("control", "max_accel_mps2"),
            0,
            "$.control.max_accel_mps2: Expected `float` > 0.0, got 0",
        ),
    ],
)
def test_parse_robot_config_error_names_field_and_value(
    path: tuple[str, ...], value: object, expected: str
) -> None:
    document = copy.deepcopy(valid_document())
    node = document
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value

    with pytest.raises(SchemaError) as error:
        parse_robot_config(encode(document))

    assert str(error.value) == expected


def test_robot_config_gives_the_lifetimes_of_the_architecture() -> None:
    config = load_file(ROBOT_CONFIG, parse_robot_config)

    # Section 5.5 and TODO 4: tracks and remote vision 0.3 s, elements seen 2 s, history 2 s.
    assert config.world == WorldLifetimes(
        lidar_tracks=0.3, remote=0.3, element_seen=2.0, odometry_history=2.0
    )


def test_robot_config_gives_a_provisional_radius_and_the_margin_of_the_architecture() -> None:
    config = load_file(ROBOT_CONFIG, parse_robot_config)

    # ADR 0013: circumscribed circle of a 300 x 300 mm square, until the real footprint is known.
    assert config.geometry.radius == pytest.approx(0.212)
    assert "geometry.radius_mm" in config.provisional
    # Section 8.1: 20 mm margin around the inflated obstacles.
    assert config.navigation.margin == pytest.approx(0.02)


def test_robot_config_gives_provisional_rear_and_reverse_settings() -> None:
    config = load_file(ROBOT_CONFIG, parse_robot_config)

    # ADR 0014: half of a 300 mm square, and reverse thresholds to tune on the table (TODO 21.1).
    assert config.geometry.rear == pytest.approx(0.15)
    assert config.navigation.reverse_max_distance == pytest.approx(0.3)
    assert config.navigation.reverse_min_gain == pytest.approx(math.radians(45))
    assert config.navigation.reverse_max_speed == pytest.approx(0.2)
    assert {
        "geometry.rear_mm",
        "navigation.reverse_max_distance_mm",
        "navigation.reverse_min_gain_deg",
        "navigation.reverse_max_speed_mps",
    } <= config.provisional


def test_robot_config_gives_the_avoidance_of_the_architecture_and_provisional_values() -> None:
    config = load_file(ROBOT_CONFIG, parse_robot_config)

    # Section 8.4: wait 1.5 s, give up after 3 tries, brake at 1 m/s² until measured; reaction
    # 0.13 s of the lidar plus 0.05 s of age of the motion status (ADR 0015).
    assert config.avoidance.wait == pytest.approx(1.5)
    assert config.avoidance.max_stops == 3
    assert config.avoidance.decel == pytest.approx(1.0)
    assert config.avoidance.reaction_time == pytest.approx(0.18)
    assert {
        "control.max_accel_mps2",
        "navigation.avoidance.reaction_time_s",
        "navigation.avoidance.margin_mm",
        "navigation.avoidance.reduced_margin_mm",
        "navigation.avoidance.reduced_speed_mps",
        "navigation.avoidance.lookahead_mm",
        "navigation.avoidance.slowdown_speed_mps",
        "navigation.avoidance.mask_margin_mm",
    } <= config.provisional


def test_robot_config_gives_a_provisional_endgame() -> None:
    config = load_file(ROBOT_CONFIG, parse_robot_config)

    assert {
        "endgame.speed_mps",
        "endgame.angular_speed_dps",
        "endgame.tolerance_mm",
        "endgame.period_s",
    } <= config.provisional


def test_robot_config_gives_the_safety_thresholds_of_the_architecture() -> None:
    config = load_file(ROBOT_CONFIG, parse_robot_config)

    # Architecture, sections 6.1 and 11.2: 20 Hz, 300 ms without a status; TODO 8.2: 100 ms late
    assert config.safety.heartbeat_period == 0.05
    assert config.safety.status_timeout == 0.3
    assert config.safety.max_loop_lag == 0.1


def test_robot_config_gives_provisional_match_and_calibration_settings() -> None:
    config = load_file(ROBOT_CONFIG, parse_robot_config)

    assert config.match == MatchSettings(hard_stop_margin=0.5, vbat_min=14.8)
    assert config.calibration == CalibrationSettings(speed=0.3, max_error=0.05, timeout=30.0)
    assert {
        "match.hard_stop_margin_s",
        "match.vbat_min_v",
        "calibration.speed_mps",
        "calibration.max_error_mm",
    } <= config.provisional
