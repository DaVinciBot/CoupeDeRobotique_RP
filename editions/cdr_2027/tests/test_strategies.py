"""Checks of the 2027 strategies against the table and the actions.

The shape of the homologation strategy (RG I.3.b) is checked for every edition in editions/tests.
"""

from pathlib import Path

import pytest

from dvb_brain.app.edition import load_edition
from dvb_brain.app.files import load_file
from dvb_brain.domain.arena import Arena, parse_arena
from dvb_brain.domain.match_constants import MatchConstants, parse_match_constants
from dvb_brain.domain.strategy_model import (
    check_strategy,
    mirror_strategy,
    parse_strategy,
)
from dvb_brain.services.actions import ActionRegistry

EDITION = Path(__file__).parents[1]
STRATEGIES = sorted((EDITION / "strategies").glob("*.strategy.json"))
MATCH_CONFIG = EDITION.parents[1] / "config" / "match.json"


@pytest.fixture(scope="module")
def arena() -> Arena:
    return load_file(EDITION / "arena.json", parse_arena)


@pytest.fixture(scope="module")
def match() -> MatchConstants:
    return load_file(MATCH_CONFIG, parse_match_constants)


@pytest.fixture(scope="module")
def action_types() -> frozenset[str]:
    # The types the edition registers, as the brain checks them at startup (ADR 0017)
    registry = ActionRegistry()
    load_edition("cdr_2027").register_actions(registry)
    return registry.types()


@pytest.mark.parametrize("path", STRATEGIES, ids=lambda path: path.name)
def test_strategy_passes_the_checks_on_both_sides(
    path: Path, arena: Arena, match: MatchConstants, action_types: frozenset[str]
) -> None:
    strategy = load_file(path, parse_strategy)

    for played in (strategy, mirror_strategy(strategy, arena)):
        check_strategy(
            played,
            arena=arena,
            arena_id="cdr_2027",
            action_types=action_types,
            match_duration=match.duration,
        )
