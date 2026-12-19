"""Edition chosen by the config, loaded by name (architecture, section 0; ADR 0006).

The core never imports an edition: the config names it ("edition": "cdr_<year>") and
load_edition imports editions.<name> at startup. Each edition module exposes a load() function
that reads its files and returns its Edition; nothing is read at import.
"""

import importlib
from typing import Protocol, runtime_checkable

from dvb_brain.domain.arena import Arena, Side
from dvb_brain.domain.calibration import BorderContact
from dvb_brain.domain.match_rules import MatchRules
from dvb_brain.domain.scoring import Scoring
from dvb_brain.domain.symmetry import check_symmetry
from dvb_brain.services.actions import ActionRegistry


@runtime_checkable
class Edition(Protocol):
    """Theme of a year: table, scoring table, game rules, game actions and calibration.

    The interface grows with the core (ADR 0006): sim_elements comes with the simulation
    (TODO 11.1).
    """

    @property
    def id(self) -> str:
        """Name of the module of the edition, e.g. "cdr_<year>"; the arena_id of its strategies."""
        ...

    @property
    def arena(self) -> Arena: ...

    @property
    def scoring(self) -> Scoring: ...

    def rules(self) -> MatchRules: ...

    def register_actions(self, registry: ActionRegistry) -> None:
        """Register the game actions of the edition, next to wait and noop (ADR 0017)."""
        ...

    def calibration(self, side: Side) -> tuple[BorderContact, ...]:
        """Return the borders the robot of side touches before the match, in order (ADR 0021)."""
        ...


class EditionError(Exception):
    """The edition named by the config cannot be loaded."""


def load_edition(name: str) -> Edition:
    """Import editions.<name>, call its load() and check its table.

    At startup only: this reads the files of the edition. Raise an EditionError when the edition
    cannot be found or does not give an Edition with this id, and a SchemaError when its files
    are invalid or its table is not symmetric.
    """
    if not name.isidentifier():
        raise EditionError(f"edition: expected a module name such as 'cdr_<year>', got {name!r}")
    module_name = f"editions.{name}"
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as error:
        if error.name == "editions":
            raise EditionError(
                "edition: the editions package is not installed (uv sync)"
            ) from error
        if error.name != module_name:
            raise  # a module missing inside the edition: its own error says more
        raise EditionError(f"edition: no module {module_name}, got {name!r}") from error
    load = getattr(module, "load", None)
    if not callable(load):
        raise EditionError(f"{module_name}: expected a load() function, got {load!r}")
    edition = load()
    if not isinstance(edition, Edition):
        raise EditionError(f"{module_name}.load(): expected an Edition, got {edition!r}")
    if edition.id != name:
        raise EditionError(f"{module_name}.load(): expected the id {name!r}, got {edition.id!r}")
    # The other side is played by mirroring the strategy through the mirror_id of the table
    # (architecture, section 9.5): a wrong mirror_id could lead into an opponent zone (RG H.4).
    check_symmetry(edition.arena)
    return edition
