"""Calibration of the pose against the borders, before the match (TODO 8.1, ADR 0020).

Each edition chooses its contacts in calibration.json, written for one side of the table and
mirrored for the other, as a strategy is.
"""

from dataclasses import dataclass
from typing import Literal

import msgspec

from dvb_brain.domain.arena import Side
from dvb_brain.domain.decoding import decode_json
from dvb_brain.domain.geometry import Vec2
from dvb_brain.domain.motion_plan import Border
from dvb_brain.domain.symmetry import mirror_point
from dvb_brain.domain.units import mm_to_m


@dataclass(frozen=True, slots=True)
class CalibrationSettings:
    speed: float  # m/s, of the moves between two contacts
    max_error: float  # m, between the odometry and the border at the contact
    timeout: float  # s, for the whole calibration


@dataclass(frozen=True, slots=True)
class BorderContact:
    border: Border
    approach: Vec2  # m, where the robot turns its rear to the border, before it pushes


@dataclass(frozen=True, slots=True)
class CalibrationPath:
    """The contacts of an edition, in order, for a robot on side."""

    side: Side
    contacts: tuple[BorderContact, ...]

    def contacts_of(self, side: Side, table_width: float) -> tuple[BorderContact, ...]:
        if side is self.side:
            return self.contacts
        return tuple(
            BorderContact(
                _MIRROR.get(contact.border, contact.border),
                mirror_point(contact.approach, table_width),
            )
            for contact in self.contacts
        )


_MIRROR = {Border.X_MIN: Border.X_MAX, Border.X_MAX: Border.X_MIN}


def parse_calibration(data: bytes) -> CalibrationPath:
    """Parse calibration.json; raise a SchemaError that names the wrong field."""
    raw = decode_json(data, _CalibrationFile)
    return CalibrationPath(
        side=raw.side,
        contacts=tuple(
            BorderContact(
                contact.border, Vec2(mm_to_m(contact.approach.x_mm), mm_to_m(contact.approach.y_mm))
            )
            for contact in raw.contacts
        ),
    )


# Schema of calibration.json: lengths in mm.


class _PointFile(msgspec.Struct, forbid_unknown_fields=True):
    x_mm: float
    y_mm: float


class _ContactFile(msgspec.Struct, forbid_unknown_fields=True):
    border: Border
    approach: _PointFile


class _CalibrationFile(msgspec.Struct, forbid_unknown_fields=True):
    schema_version: Literal[1]
    kind: Literal["cdr.calibration"]
    side: Side
    contacts: list[_ContactFile]
