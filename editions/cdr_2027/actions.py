"""Game actions of the edition, registered by name in the core registry (TODO 7.1)."""

from enum import StrEnum


class ActionType(StrEnum):
    """Types of the 2027 actions, as the strategies name them (architecture, section 9.1)."""

    PICK_STONES = "pick_stones"
    BUILD_WALL = "build_wall"
    BUILD_TOWER = "build_tower"
    BUILD_GATE = "build_gate"
    STORE_STONES = "store_stones"
    RAISE_GRAIL = "raise_grail"
    SHOOT_BALLS = "shoot_balls"
