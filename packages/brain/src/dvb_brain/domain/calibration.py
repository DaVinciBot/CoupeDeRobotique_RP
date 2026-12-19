"""Calibration of the pose against the borders, before the match (TODO 8.1, ADR 0020)."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CalibrationSettings:
    speed: float  # m/s, of the moves between two contacts
    max_error: float  # m, between the odometry and the border at the contact
    timeout: float  # s, for the whole calibration
