"""Failures read in a status of the motor board (TODO 8.2, ADR 0020)."""

from dataclasses import replace

import pytest

from dvb_brain.domain.geometry import Pose
from dvb_brain.domain.match_fsm import MatchState
from dvb_brain.domain.motion import MotionState, MotionStatus
from dvb_brain.domain.safety import board_fault

BOOT_ID = 7
HEALTHY = MotionStatus(
    move_id=1,
    state=MotionState.MOVING,
    pose=Pose(1.0, 0.5, 0.0),
    v=0.3,
    omega=0.0,
    vbat=16.0,
    teensy_time=12.0,
    boot_id=BOOT_ID,
    heartbeat=240,
    configured=True,
    emergency_stop=False,
    heartbeat_lost=False,
    vbat_missing=False,
    estop_sensor_missing=False,
    trace_running=False,
)


@pytest.mark.parametrize("state", MatchState)
def test_a_healthy_board_has_no_fault(state: MatchState) -> None:
    assert board_fault(HEALTHY, BOOT_ID, state) is None


@pytest.mark.parametrize("state", [MatchState.ARMED, MatchState.RUNNING])
@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (replace(HEALTHY, boot_id=8), "motor board restarted"),
        (replace(HEALTHY, configured=False), "motor board without its settings"),
        (replace(HEALTHY, heartbeat_lost=True), "heartbeat lost by the motor board"),
    ],
)
def test_a_failure_of_the_board_is_a_fault(
    status: MotionStatus, reason: str, state: MatchState
) -> None:
    assert board_fault(status, BOOT_ID, state) == reason


def test_the_emergency_stop_is_a_fault_except_when_armed() -> None:
    # RG H.1 tolerates it before the start; nothing moves after it without a new MOVE (ADR 0003)
    pressed = replace(HEALTHY, emergency_stop=True)

    assert board_fault(pressed, BOOT_ID, MatchState.ARMED) is None
    for state in (MatchState.READY, MatchState.CALIBRATING, MatchState.RUNNING, MatchState.ENDING):
        assert board_fault(pressed, BOOT_ID, state) == "emergency stop pressed"
