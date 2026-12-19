"""Loading of the 2027 edition and its game rules (RJ E.3)."""

import pytest

from dvb_brain.app.edition import load_edition
from dvb_brain.domain.arena import Side
from dvb_brain.domain.motion_plan import Border


def test_edition_loads() -> None:
    edition = load_edition("cdr_2027")

    assert edition.id == "cdr_2027"
    assert len(edition.arena.elements) == 32  # RJ D.4: the stones; RJ E.2.b: a Grail per side
    assert edition.scoring.phase_starts["attack"] == 85.0  # RJ E.4.b


@pytest.mark.parametrize("side", [Side.BLUE, Side.YELLOW])
def test_end_zone_is_the_throne_room_of_the_side(side: Side) -> None:
    # RJ E.3: the robot ends the match in its throne room.
    edition = load_edition("cdr_2027")

    assert edition.rules().end_zones(side) == (edition.arena.zone(f"{side.value}_throne_room"),)


@pytest.mark.parametrize(
    ("side", "border"), [(Side.BLUE, Border.X_MAX), (Side.YELLOW, Border.X_MIN)]
)
def test_the_calibration_uses_the_border_of_the_throne_room_then_the_public_one(
    side: Side, border: Border
) -> None:
    # RJ D.3.b: the throne room touches its side of the table only. The Grail is at the back.
    contacts = load_edition("cdr_2027").calibration(side)

    assert [contact.border for contact in contacts] == [border, Border.Y_MIN]
