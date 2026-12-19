"""Failures of the motor board and of the event loop that stop the match (TODO 8.2, ADR 0020)."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SafetySettings:
    heartbeat_period: float  # s, between two heartbeats, and two checks
    status_timeout: float  # s, without a status the motor board is mute
    max_loop_lag: float  # s, a later wake-up means that a call blocked the event loop
