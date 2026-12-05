"""Results of the game actions of a strategy, and the changes they tell (TODO 7.1, ADR 0017).

An action tells each change of the world as soon as it makes it (an element taken, a construction
built): an action cancelled at the deadline of its step has already told what it did. Its result
only says how it ended.
"""

from dataclasses import dataclass
from enum import StrEnum, auto

from dvb_brain.domain.world import ElementState


class ActionOutcome(StrEnum):
    DONE = auto()
    FAILED = auto()  # tried, did not work: an actuator blocked, an approach missed...
    SKIPPED = auto()  # not tried: refused by the rules, or nothing left to do


@dataclass(frozen=True, slots=True)
class ActionResult:
    outcome: ActionOutcome
    reason: str = ""  # why it failed or was skipped, for the logs

    @staticmethod
    def done() -> ActionResult:
        return ActionResult(ActionOutcome.DONE)

    @staticmethod
    def failed(reason: str) -> ActionResult:
        return ActionResult(ActionOutcome.FAILED, reason)

    @staticmethod
    def skipped(reason: str) -> ActionResult:
        return ActionResult(ActionOutcome.SKIPPED, reason)


@dataclass(frozen=True, slots=True)
class ElementChange:
    """New state of an element, by our own action (ADR 0012)."""

    element_id: str
    state: ElementState
