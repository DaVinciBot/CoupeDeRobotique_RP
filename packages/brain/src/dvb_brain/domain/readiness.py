"""Checks before arming the robot (TODO 8.3, ADR 0020)."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MatchSettings:
    hard_stop_margin: float  # s, the final stop leaves this long before the end (RG H.3)
    vbat_min: float  # V, under it the robot does not arm
