"""Checks before arming the robot (TODO 8.3, ADR 0020).

Each check gives a reason to show to the operator, and every failed one is given at once.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum, auto

from dvb_brain.domain.arena import Side
from dvb_brain.domain.control import ControlSettings
from dvb_brain.domain.motion import MotionStatus
from dvb_brain.domain.strategy_model import Strategy


@dataclass(frozen=True, slots=True)
class MatchSettings:
    hard_stop_margin: float  # s, the final stop leaves this long before the end (RG H.3)
    vbat_min: float  # V, under it the robot does not arm


class Profile(StrEnum):
    MATCH = auto()
    TEST = auto()
    SIM = auto()
    REPLAY = auto()


class Backend(StrEnum):
    """What is behind the port of a subsystem (architecture, section 4.5)."""

    REAL = auto()
    SIMULATED = auto()
    DISABLED = auto()


@dataclass(frozen=True, slots=True)
class Hardware:
    base: Backend
    actuators: Backend
    lidar: Backend
    remote_vision: Backend
    start_switch: Backend


@dataclass(frozen=True, slots=True)
class MatchSetup:
    """What the launch chose for this match; nothing changes it afterwards."""

    profile: Profile
    hardware: Hardware
    side: Side
    strategy: Strategy
    control: ControlSettings
    duration: float  # s, MatchConstants.duration
    phase_starts: Mapping[str, float]  # s from the start, Scoring.phase_starts of the edition


@dataclass(frozen=True, slots=True)
class Readiness:
    """What the robot knows of itself now."""

    status: MotionStatus | None  # last one of the motor board; None without a fresh one
    motor_link: bool
    actuators_link: bool
    lidar_alive: bool
    calibrated: bool
    cord_inserted: bool


def not_real(setup: MatchSetup) -> tuple[str, ...]:
    """Return the subsystems a match refuses: all but the remote vision must be real.

    A disabled lidar sees no obstacle: the robot would play without avoidance (RG H.4).
    """
    if setup.profile is not Profile.MATCH:
        return ()
    hardware = setup.hardware
    needed = {
        "base": hardware.base,
        "actuators": hardware.actuators,
        "lidar": hardware.lidar,
        "start cord": hardware.start_switch,
    }
    return tuple(
        f"{name} {backend} in a match"
        for name, backend in needed.items()
        if backend is not Backend.REAL
    )


def not_ready(readiness: Readiness) -> tuple[str, ...]:
    """Return what is missing to leave INIT: both boards and the lidar."""
    reasons: list[str] = []
    if not readiness.motor_link:
        reasons.append("motor board link down")
    if (status := readiness.status) is None:
        reasons.append("no status of the motor board")
    else:
        if not status.configured:
            reasons.append("motor board without its settings")
        if status.heartbeat_lost:
            reasons.append("heartbeat lost by the motor board")
        if status.emergency_stop:
            reasons.append("emergency stop pressed")
    if not readiness.actuators_link:
        reasons.append("actuator board link down")
    if not readiness.lidar_alive:
        reasons.append("lidar silent")
    return tuple(reasons)


def refusals(setup: MatchSetup, settings: MatchSettings, readiness: Readiness) -> tuple[str, ...]:
    """Return every reason not to arm the robot; none when it is ready for the match."""
    reasons = [*not_real(setup), *not_ready(readiness)]
    if not readiness.calibrated:
        reasons.append("pose not calibrated")
    strategy = setup.strategy
    if strategy.side is not setup.side:
        reasons.append(f"strategy for {strategy.side.value}, the robot plays {setup.side.value}")
    if strategy.end_reserve < settings.hard_stop_margin:
        needed = settings.hard_stop_margin
        reasons.append(f"end reserve of {strategy.end_reserve:g} s, {needed:g} s needed")
    if not readiness.cord_inserted:
        reasons.append("start cord not in place")
    if (status := readiness.status) is not None:
        if not status.vbat_missing and status.vbat < settings.vbat_min:
            reasons.append(f"battery at {status.vbat:.2f} V, {settings.vbat_min:.2f} V needed")
        if setup.profile is Profile.MATCH:
            if status.vbat_missing:
                reasons.append("battery sensor not wired")
            if status.estop_sensor_missing:
                reasons.append("emergency stop sensor not wired")
    return tuple(reasons)
