"""Edition module of the Coupe de France de Robotique 2027 (Eurobot 2027 rules).

The brain calls load() at startup, through dvb_brain.app.edition.load_edition.
"""

from dataclasses import dataclass
from pathlib import Path

from dvb_brain.app.edition import Edition
from dvb_brain.app.files import load_file
from dvb_brain.domain.arena import Arena, Side, parse_arena
from dvb_brain.domain.calibration import BorderContact, CalibrationPath, parse_calibration
from dvb_brain.domain.match_rules import MatchRules
from dvb_brain.domain.scoring import Scoring, parse_scoring
from dvb_brain.services.actions import ActionRegistry

from .actions import ActionSettings, parse_actions, register
from .rules import Rules

_FOLDER = Path(__file__).parent


@dataclass(frozen=True, slots=True)
class _Edition:
    id: str
    arena: Arena
    scoring: Scoring
    actions: ActionSettings
    calibration_path: CalibrationPath

    def rules(self) -> MatchRules:
        return Rules(self.arena, self.scoring, self.actions)

    def register_actions(self, registry: ActionRegistry) -> None:
        register(registry, self.arena, self.actions)

    def calibration(self, side: Side) -> tuple[BorderContact, ...]:
        return self.calibration_path.contacts_of(side, self.arena.width)


def load() -> Edition:
    """Read the files of the edition. At startup only: this blocks on the disk."""
    return _Edition(
        id=_FOLDER.name,
        arena=load_file(_FOLDER / "arena.json", parse_arena),
        scoring=load_file(_FOLDER / "scoring.json", parse_scoring),
        actions=load_file(_FOLDER / "actions.json", parse_actions),
        calibration_path=load_file(_FOLDER / "calibration.json", parse_calibration),
    )
