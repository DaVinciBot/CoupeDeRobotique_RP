"""Checks before arming (TODO 8.3, ADR 0020)."""

from dataclasses import replace

import pytest

from dvb_brain.domain.arena import Side
from dvb_brain.domain.control import ControlSettings
from dvb_brain.domain.geometry import Pose
from dvb_brain.domain.motion import MotionState, MotionStatus
from dvb_brain.domain.readiness import (
    Backend,
    Hardware,
    MatchSettings,
    MatchSetup,
    Profile,
    Readiness,
    not_ready,
    not_real,
    refusals,
)
from dvb_brain.domain.strategy_model import Strategy

SETTINGS = MatchSettings(hard_stop_margin=0.5, vbat_min=14.8)
REAL = Hardware(
    base=Backend.REAL,
    actuators=Backend.REAL,
    lidar=Backend.REAL,
    remote_vision=Backend.REAL,
    start_switch=Backend.REAL,
)
STATUS = MotionStatus(
    move_id=1,
    state=MotionState.STOPPED,
    pose=Pose(1.0, 0.5, 0.0),
    v=0.0,
    omega=0.0,
    vbat=16.0,
    teensy_time=12.0,
    boot_id=7,
    heartbeat=240,
    configured=True,
    emergency_stop=False,
    heartbeat_lost=False,
    vbat_missing=False,
    estop_sensor_missing=False,
    trace_running=False,
)
READY = Readiness(
    status=STATUS,
    motor_link=True,
    actuators_link=True,
    lidar_alive=True,
    calibrated=True,
    cord_inserted=True,
)


@pytest.fixture
def setup(control_settings: ControlSettings) -> MatchSetup:
    return MatchSetup(
        profile=Profile.MATCH,
        hardware=REAL,
        side=Side.BLUE,
        strategy=Strategy("test", "_template", Side.BLUE, end_reserve=2.0, steps=()),
        control=control_settings,
        duration=100.0,
        phase_starts={},
    )


def test_a_robot_with_everything_is_armed(setup: MatchSetup) -> None:
    assert refusals(setup, SETTINGS, READY) == ()


@pytest.mark.parametrize(
    ("readiness", "reason"),
    [
        (replace(READY, motor_link=False), "motor board link down"),
        (replace(READY, status=None), "no status of the motor board"),
        (
            replace(READY, status=replace(STATUS, configured=False)),
            "motor board without its settings",
        ),
        (
            replace(READY, status=replace(STATUS, heartbeat_lost=True)),
            "heartbeat lost by the motor board",
        ),
        (replace(READY, status=replace(STATUS, emergency_stop=True)), "emergency stop pressed"),
        (replace(READY, actuators_link=False), "actuator board link down"),
        (replace(READY, lidar_alive=False), "lidar silent"),
    ],
)
def test_the_boards_and_the_lidar_are_needed_from_init(
    setup: MatchSetup, readiness: Readiness, reason: str
) -> None:
    assert not_ready(readiness) == (reason,)
    assert refusals(setup, SETTINGS, readiness) == (reason,)


@pytest.mark.parametrize(
    ("readiness", "reason"),
    [
        (replace(READY, calibrated=False), "pose not calibrated"),
        (replace(READY, cord_inserted=False), "start cord not in place"),
        (
            replace(READY, status=replace(STATUS, vbat=14.7)),
            "battery at 14.70 V, 14.80 V needed",
        ),
    ],
)
def test_arming_needs_more_than_init(setup: MatchSetup, readiness: Readiness, reason: str) -> None:
    assert not_ready(readiness) == ()
    assert refusals(setup, SETTINGS, readiness) == (reason,)


def test_every_reason_is_given_at_once(setup: MatchSetup) -> None:
    readiness = replace(READY, lidar_alive=False, calibrated=False, cord_inserted=False)

    assert refusals(setup, SETTINGS, readiness) == (
        "lidar silent",
        "pose not calibrated",
        "start cord not in place",
    )


def test_a_strategy_of_the_other_side_is_refused(setup: MatchSetup) -> None:
    other = replace(setup, strategy=replace(setup.strategy, side=Side.YELLOW))

    assert refusals(other, SETTINGS, READY) == ("strategy for yellow, the robot plays blue",)


def test_an_end_reserve_under_the_stop_margin_is_refused(setup: MatchSetup) -> None:
    # The timer would cut the return before its end (ADR 0019)
    short = replace(setup, strategy=replace(setup.strategy, end_reserve=0.4))

    assert refusals(short, SETTINGS, READY) == ("end reserve of 0.4 s, 0.5 s needed",)


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (replace(STATUS, vbat_missing=True, vbat=12.0), "battery sensor not wired"),
        (replace(STATUS, estop_sensor_missing=True), "emergency stop sensor not wired"),
    ],
)
def test_a_missing_sensor_is_refused_in_a_match_only(
    setup: MatchSetup, status: MotionStatus, reason: str
) -> None:
    readiness = replace(READY, status=status)

    assert refusals(setup, SETTINGS, readiness) == (reason,)  # vbat is then a default value
    assert refusals(replace(setup, profile=Profile.TEST), SETTINGS, readiness) == ()


@pytest.mark.parametrize("backend", [Backend.SIMULATED, Backend.DISABLED])
@pytest.mark.parametrize(
    ("field", "name"),
    [
        ("base", "base"),
        ("actuators", "actuators"),
        ("lidar", "lidar"),
        ("start_switch", "start cord"),
    ],
)
def test_a_match_needs_the_real_hardware(
    setup: MatchSetup, field: str, name: str, backend: Backend
) -> None:
    # Architecture 4.5; without its lidar, the robot would play without avoidance (RG H.4)
    partial = replace(setup, hardware=replace(REAL, **{field: backend}))

    assert not_real(partial) == (f"{name} {backend} in a match",)
    assert refusals(partial, SETTINGS, READY) == not_real(partial)
    for profile in (Profile.TEST, Profile.SIM, Profile.REPLAY):
        assert not_real(replace(partial, profile=profile)) == ()


@pytest.mark.parametrize("backend", Backend)
def test_the_remote_vision_is_never_needed(setup: MatchSetup, backend: Backend) -> None:
    partial = replace(setup, hardware=replace(REAL, remote_vision=backend))

    assert refusals(partial, SETTINGS, READY) == ()
