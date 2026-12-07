"""Game actions of the edition, registered by name in the core registry (TODO 7.1, ADR 0017).

The sequences are plausible ones until the mechanics are known (TODO 14). The names of the
actuators and of their positions are written here (architecture, section 10) and must exist in
robot.json (TODO 9.2); the values are in actions.json. All are provisional.

An action tells each change of the world as soon as it makes it: a stone once the gripper has
closed on it, the Grail as soon as the gripper starts closing, since held or not the robot must
keep it in the castle (RJ E.2.b). Cancelled while the gripper moves, it tells the change all the
same: the gripper goes on to its position (ActuatorPort.command).
"""

import asyncio
import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Annotated, Literal

import msgspec

from dvb_brain.domain.actions import ActionResult, ElementChange
from dvb_brain.domain.actuators import ActuatorResult
from dvb_brain.domain.arena import Arena, ElementSpec, Side, Size
from dvb_brain.domain.decoding import Id, NonNegative, Positive, decode_json, field_error
from dvb_brain.domain.geometry import Pose, Vec2
from dvb_brain.domain.motion import MotionState
from dvb_brain.domain.strategy_model import Action
from dvb_brain.domain.units import mm_to_m
from dvb_brain.domain.world import Construction, ElementState
from dvb_brain.services.actions import ActionContext, ActionRegistry, Handler, WorldChange

from .table import STONE, grail_of, quarry_stacks


class ActionType(StrEnum):
    """Types of the 2027 actions, as the strategies name them (architecture, section 9.1)."""

    PICK_STONES = "pick_stones"
    BUILD_WALL = "build_wall"
    BUILD_TOWER = "build_tower"
    BUILD_GATE = "build_gate"
    STORE_STONES = "store_stones"
    RAISE_GRAIL = "raise_grail"
    SHOOT_BALLS = "shoot_balls"


# Actuators of robot.json and their named positions (provisional, TODO 9.1)
GRIPPER, OPEN, CLOSED = "gripper", "open", "closed"
LIFT, LOW, CARRY, HIGH = "lift", "low", "carry", "high"
LAUNCHER, ARMED, FIRE = "launcher", "armed", "fire"

# Stones of each construction (RJ E.1.b)
_STONES_OF = {ActionType.BUILD_WALL: 3, ActionType.BUILD_TOWER: 1, ActionType.BUILD_GATE: 3}

_CARRIED = ElementState(
    present=False, taken=True, placed_at=None, carried_by_us=True, confidence=1.0
)


@dataclass(frozen=True, slots=True)
class ActionSettings:
    approach: float  # m, straight move from the pose of the step to the element, and back
    approach_speed: float  # m/s, low: the avoidance slows down a GOTO only (ADR 0015)
    hold: float  # m, from the centre of the robot to a held element, within its radius
    actuator_timeout: float  # s, of each command
    carry_lift: float  # m, height of the bottom of the carried stones (RG F.3)
    shots: int  # balls shot by shoot_balls
    provisional: frozenset[str]  # settings of actions.json still to measure (TODO 9.2)


def parse_actions(data: bytes) -> ActionSettings:
    """Decode the content of actions.json and convert it to SI.

    Raise a SchemaError that names the field and the value.
    """
    raw = decode_json(data, _ActionsFile)
    settings = set(_ActionsFile.__struct_fields__) - {"schema_version", "kind", "provisional"}
    for i, name in enumerate(raw.provisional):
        if name not in settings:
            raise field_error(f"$.provisional[{i}]", "no such setting", name)
    return ActionSettings(
        approach=mm_to_m(raw.approach_mm),
        approach_speed=raw.approach_speed_mps,
        hold=mm_to_m(raw.hold_mm),
        actuator_timeout=raw.actuator_timeout_s,
        carry_lift=mm_to_m(raw.carry_lift_mm),
        shots=raw.shots,
        provisional=frozenset(raw.provisional),
    )


def register(registry: ActionRegistry, arena: Arena, settings: ActionSettings) -> None:
    """Register the 2027 actions next to those of the core (ADR 0017)."""
    actions = _Actions(arena, settings)
    handlers: tuple[tuple[ActionType, Handler], ...] = (
        (ActionType.PICK_STONES, actions.pick_stones),
        (ActionType.BUILD_WALL, actions.build),
        (ActionType.BUILD_TOWER, actions.build),
        (ActionType.BUILD_GATE, actions.build),
        (ActionType.STORE_STONES, actions.store_stones),
        (ActionType.RAISE_GRAIL, actions.raise_grail),
        (ActionType.SHOOT_BALLS, actions.shoot_balls),
    )
    for type_name, handler in handlers:
        registry.register(type_name, _failing(handler))


class _SequenceError(Exception):
    """A command or a move did not end as planned: the action fails, with this reason."""


def _failing(handler: Handler) -> Handler:
    async def run(ctx: ActionContext, action: Action) -> ActionResult:
        try:
            return await handler(ctx, action)
        except _SequenceError as failure:
            return ActionResult.failed(str(failure))

    return run


class _Actions:
    def __init__(self, arena: Arena, settings: ActionSettings) -> None:
        self._arena = arena
        self._settings = settings
        self._stacks = quarry_stacks(arena)
        self._stones = frozenset(e.id for e in arena.elements.values() if e.kind == STONE)
        self._grails = {side: grail_of(arena, side) for side in Side}

    async def pick_stones(self, ctx: ActionContext, action: Action) -> ActionResult:
        """Take the stones still in the quarry of the stone element_id, the whole stack."""
        stack = self._stacks.get(action.element_id or "")
        if stack is None:
            raise _SequenceError(f"{action.element_id} is not a stone of a quarry")
        world = ctx.snapshot()
        if world.carrying:
            return ActionResult.skipped(f"the gripper holds {sorted(world.carrying)}")
        stones = [i for i in stack if world.element(i).value.present]
        if not stones:
            return ActionResult.skipped("the quarry is empty")
        await self._take(ctx, stones, tell_first=False)
        return ActionResult.done()

    async def build(self, ctx: ActionContext, action: Action) -> ActionResult:
        """Put down in front the stones of a wall, a tower or a gate (RJ E.1.b)."""
        count = _STONES_OF[ActionType(action.type)]
        carried = sorted(ctx.snapshot().carrying & self._stones)
        if len(carried) < count:
            raise _SequenceError(
                f"{action.type} needs {count} stones, the robot carries {len(carried)}"
            )
        at = await self._approach(ctx, LOW)
        stone = self._arena.elements[carried[0]]
        match action.type:
            case ActionType.BUILD_WALL:
                footprints = [replace(stone, pose=at).footprint()]
            case ActionType.BUILD_TOWER:
                footprints = [_standing(stone, at.position, at.theta).footprint()]
            case _:
                # A gate: only its 2 pillars stop the robot, the way under the top stays open
                offset = (stone.size.length - stone.size.width) / 2
                footprints = [
                    _standing(stone, at.to_world(Vec2(side * offset, 0.0)), at.theta).footprint()
                    for side in (-1, 1)
                ]
        if len(carried) > count:
            # The gripper opens on every stone: the others lie in front. Putting down only some
            # of them depends on the mechanics (TODO 14)
            footprints.append(replace(stone, pose=at).footprint())
        built = [
            Construction(f"{action.type}:{carried[0]}:{i}", footprint)
            for i, footprint in enumerate(footprints)
        ]
        await self._grip(ctx, OPEN, [*_put_down(carried, at), *built])
        await self._move(ctx, -self._settings.approach)
        return ActionResult.done()

    async def store_stones(self, ctx: ActionContext, action: Action) -> ActionResult:
        """Put down in front every carried stone, in our courtyard (RJ E.1.b, ADR 0018)."""
        carried = sorted(ctx.snapshot().carrying & self._stones)
        if not carried:
            return ActionResult.skipped("the robot carries no stone")
        at = await self._approach(ctx, LOW)
        footprint = replace(self._arena.elements[carried[0]], pose=at).footprint()
        stored = Construction(f"{action.type}:{carried[0]}", footprint)
        await self._grip(ctx, OPEN, [*_put_down(carried, at), stored])
        await self._move(ctx, -self._settings.approach)
        return ActionResult.done()

    async def raise_grail(self, ctx: ActionContext, action: Action) -> ActionResult:
        """Take our Grail where it stands; once carried, put it up on what is in front."""
        grail = self._grails[ctx.side]
        world = ctx.snapshot()
        if grail in world.carrying:
            at = await self._approach(ctx, HIGH)
            footprint = replace(self._arena.elements[grail], pose=at).footprint()
            raised = Construction(f"{action.type}:{grail}", footprint)  # an obstacle, ADR 0013
            await self._grip(ctx, OPEN, [*_put_down([grail], at), raised])
            await self._move(ctx, -self._settings.approach)
            return ActionResult.done()
        if world.carrying:
            return ActionResult.skipped(f"the gripper holds {sorted(world.carrying)}")
        if not world.element(grail).value.present:
            return ActionResult.skipped("our Grail is not in its place")
        await self._take(ctx, [grail], tell_first=True)
        return ActionResult.done()

    async def shoot_balls(self, ctx: ActionContext, action: Action) -> ActionResult:
        """Arm and fire each ball (RJ E.4.b)."""
        for _ in range(self._settings.shots):
            await self._command(ctx, LAUNCHER, ARMED)
            await self._command(ctx, LAUNCHER, FIRE)
        return ActionResult.done()

    async def _take(self, ctx: ActionContext, ids: Sequence[str], *, tell_first: bool) -> None:
        await self._command(ctx, LIFT, LOW)
        await self._command(ctx, GRIPPER, OPEN)
        await self._move(ctx, self._settings.approach)
        held = [ElementChange(element_id, _CARRIED) for element_id in ids]
        if tell_first:
            _report(ctx, held)
            held = []
        await self._grip(ctx, CLOSED, held)
        await self._command(ctx, LIFT, CARRY)
        await self._move(ctx, -self._settings.approach)

    async def _approach(self, ctx: ActionContext, lift: str) -> Pose:
        """Approach and lower the held elements; return where they go down."""
        robot = await self._move(ctx, self._settings.approach)
        await self._command(ctx, LIFT, lift)
        return put_down_pose(robot, self._settings.hold)

    async def _grip(
        self, ctx: ActionContext, position: str, changes: Sequence[WorldChange]
    ) -> None:
        """Move the gripper, then tell the changes it makes.

        Cancelled, the gripper goes on to position (ActuatorPort.command): the changes are told
        all the same. Blocked, it may not have moved: they are not.
        """
        try:
            await self._command(ctx, GRIPPER, position)
        except asyncio.CancelledError:
            _report(ctx, changes)
            raise
        _report(ctx, changes)

    async def _command(self, ctx: ActionContext, actuator: str, position: str) -> None:
        result = await ctx.actuators.command(actuator, position, self._settings.actuator_timeout)
        if result is not ActuatorResult.DONE:
            raise _SequenceError(f"{actuator} to {position}: {result}")

    async def _move(self, ctx: ActionContext, distance: float) -> Pose:
        status = await ctx.navigator.straight(distance, self._settings.approach_speed, ctx.deadline)
        if status is None or status.state is not MotionState.ARRIVED:
            ended = "the deadline" if status is None else status.state
            raise _SequenceError(f"straight move of {distance} m ended with {ended}")
        return status.pose


def _put_down(ids: Sequence[str], at: Pose) -> list[WorldChange]:
    placed = ElementState(
        present=False, taken=True, placed_at=at, carried_by_us=False, confidence=1.0
    )
    return [ElementChange(element_id, placed) for element_id in ids]


def _report(ctx: ActionContext, changes: Sequence[WorldChange]) -> None:
    for change in changes:
        ctx.report(change)


def put_down_pose(robot: Pose, ahead: float) -> Pose:
    """Pose of the elements held ahead m in front of the robot: they lie across it."""
    front = robot.to_world(Vec2(ahead, 0.0))
    return Pose(front.x, front.y, robot.theta + math.pi / 2)


def _standing(stone: ElementSpec, position: Vec2, theta: float) -> ElementSpec:
    """The stone standing up at position: its footprint is its section (RJ E.1.b)."""
    size = Size(length=stone.size.width, width=stone.size.height, height=stone.size.length)
    return replace(stone, pose=Pose(position.x, position.y, theta), size=size)


# Schema of actions.json: lengths in mm, times in s, speeds in m/s.


class _ActionsFile(msgspec.Struct, forbid_unknown_fields=True):
    schema_version: Literal[1]
    kind: Literal["cdr.actions"]
    approach_mm: Positive
    approach_speed_mps: Positive
    hold_mm: Positive
    actuator_timeout_s: Positive
    carry_lift_mm: NonNegative
    shots: Annotated[int, msgspec.Meta(ge=1)]
    provisional: list[Id] = []
