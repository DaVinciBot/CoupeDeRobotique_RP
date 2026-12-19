"""Control settings of the motor board, in SI units (ADR 0003, ADR 0020)."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ControlSettings:
    """The 17 settings of SET_CONTROL_PARAMS: without them all, the board ignores MOVE."""

    left_speed_kp: float  # V/(m/s)
    left_speed_ki: float  # V/m
    right_speed_kp: float  # V/(m/s)
    right_speed_ki: float  # V/m
    distance_kp: float  # 1/s
    heading_kp: float  # 1/s
    max_speed: float  # m/s
    max_accel: float  # m/s², also the deceleration of stop(SMOOTH) the safety zone counts on
    max_angular_speed: float  # rad/s
    max_angular_accel: float  # rad/s²
    position_tolerance: float  # m
    angle_tolerance: float  # rad
    block_voltage: float  # V
    block_speed: float  # m/s
    block_time: float  # s
    push_voltage: float  # V
    loop_period: float  # s, from 0.001 to 0.02
