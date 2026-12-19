"""Failures of the motor board and of the event loop that stop the match (TODO 8.2, ADR 0021)."""

from dataclasses import dataclass

from dvb_brain.domain.match_fsm import MatchState
from dvb_brain.domain.motion import MotionStatus


@dataclass(frozen=True, slots=True)
class SafetySettings:
    heartbeat_period: float  # s, between two heartbeats, and two checks
    status_timeout: float  # s, without a status the motor board is mute
    max_loop_lag: float  # s, a later wake-up means that a call blocked the event loop


def board_fault(status: MotionStatus, boot_id: int, state: MatchState) -> str | None:
    """Return the failure status shows on the board first seen with boot_id, or None.

    The rules tolerate the emergency stop before the start (RG H.1), and nothing moves after it
    without a new MOVE (ADR 0003): an armed robot stays armed.
    """
    if status.boot_id != boot_id:
        return "motor board restarted"
    if not status.configured:
        return "motor board without its settings"
    if status.heartbeat_lost:
        return "heartbeat lost by the motor board"
    if status.emergency_stop and state is not MatchState.ARMED:
        return "emergency stop pressed"
    return None
