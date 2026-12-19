"""Contacts of the calibration with the borders, from calibration.json (TODO 8.1, ADR 0020)."""

from typing import Any

import msgspec
import pytest

from dvb_brain.domain.arena import Side
from dvb_brain.domain.calibration import BorderContact, parse_calibration
from dvb_brain.domain.decoding import SchemaError
from dvb_brain.domain.geometry import Vec2
from dvb_brain.domain.motion_plan import Border

WIDTH = 3.0  # m


def document() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "kind": "cdr.calibration",
        "side": "blue",
        "contacts": [
            {"border": "x_max", "approach": {"x_mm": 2600, "y_mm": 700}},
            {"border": "y_min", "approach": {"x_mm": 2500, "y_mm": 300}},
        ],
    }


def test_the_contacts_are_in_si_in_the_order_of_the_file() -> None:
    path = parse_calibration(msgspec.json.encode(document()))

    assert path.contacts_of(Side.BLUE, WIDTH) == (
        BorderContact(Border.X_MAX, Vec2(2.6, 0.7)),
        BorderContact(Border.Y_MIN, Vec2(2.5, 0.3)),
    )


def test_the_other_side_gets_the_mirrored_contacts() -> None:
    path = parse_calibration(msgspec.json.encode(document()))

    left, bottom = path.contacts_of(Side.YELLOW, WIDTH)

    assert (left.border, bottom.border) == (Border.X_MIN, Border.Y_MIN)
    assert (left.approach.x, left.approach.y) == pytest.approx((0.4, 0.7))
    assert (bottom.approach.x, bottom.approach.y) == pytest.approx((0.5, 0.3))


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"kind": "cdr.strategy"}, "$.kind: Invalid enum value 'cdr.strategy'"),
        ({"side": "red"}, "$.side: Invalid enum value 'red'"),
        (
            {"contacts": [{"border": "left", "approach": {"x_mm": 1, "y_mm": 1}}]},
            "$.contacts[0].border: Invalid enum value 'left'",
        ),
        (
            {"contacts": [{"border": "x_min"}]},
            "$.contacts[0]: Object missing required field `approach`",
        ),
    ],
)
def test_an_invalid_file_names_the_field(change: dict[str, Any], expected: str) -> None:
    with pytest.raises(SchemaError) as error:
        parse_calibration(msgspec.json.encode(document() | change))

    assert str(error.value).startswith(expected)
