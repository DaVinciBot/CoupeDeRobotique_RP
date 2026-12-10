"""Guards of the game rules: allowed actions, forbidden zones, end zones (TODO 2.7, 7.2, ADR 0018).

The castle of a side is its courtyard and its ramparts, walls and towers (RJ E.2.b); the throne
room is in the courtyard. A stone is in a zone when any part of its footprint is (RJ E.1.b).
What the robot puts down goes approach + hold ahead of it (actions.py): the guards check there.
"""

from dataclasses import replace

from shapely import MultiPolygon, Point, Polygon, box, unary_union
from shapely.geometry.base import BaseGeometry

from dvb_brain.domain.arena import Arena, Side, Zone, ZoneKind
from dvb_brain.domain.scoring import Scoring
from dvb_brain.domain.strategy_model import Action
from dvb_brain.domain.symmetry import mirror_side
from dvb_brain.domain.world import WorldSnapshot

from .actions import ActionSettings, ActionType, put_down_pose
from .table import STONE, grail_of, quarry_stacks, tagged

_MAX_STORED = 3  # RJ E.1.b: stones stored in the courtyard of the castle
_ATTACK = "attack"  # phase of scoring.json (RJ E.4.b)
# m, kept between the throne room and what the robot puts down. The planner bevels the corners
# of the grown obstacles, which reach about 8 % further than the clearance (ADR 0013): a stone
# a millimetre off the room may still take the end pose
_END_CLEARANCE = 0.02
_RAISING = frozenset(
    {ActionType.BUILD_WALL, ActionType.BUILD_TOWER, ActionType.BUILD_GATE, ActionType.RAISE_GRAIL}
)


class Rules:
    """Rules of the 2027 game (RJ v1.0)."""

    def __init__(self, arena: Arena, scoring: Scoring, actions: ActionSettings) -> None:
        self._arena = arena
        self._attack = scoring.phase_starts[_ATTACK]
        self._reach = actions.approach + actions.hold  # m, ahead of the robot: where it puts down
        # A stone lying across bounds every put-down: a wall, a tower, a gate, the Grail
        self._lying = next(e for e in arena.elements.values() if e.kind == STONE)
        self._end = {side: _union(self.end_zones(side)) for side in Side}
        self._stones = frozenset(e.id for e in arena.elements.values() if e.kind == STONE)
        self._in_quarries = frozenset(quarry_stacks(arena))
        self._grail = {side: grail_of(arena, side) for side in Side}
        table = box(0.0, 0.0, arena.width, arena.depth)
        self._courtyard: dict[Side, BaseGeometry] = {}
        self._ramparts: dict[Side, BaseGeometry] = {}
        self._raise_area: dict[Side, BaseGeometry] = {}
        self._out_of_castle: dict[Side, tuple[Polygon, ...]] = {}
        for side in Side:
            self._courtyard[side] = _union(tagged(arena, "courtyard", side))
            self._ramparts[side] = _union(
                tagged(arena, "wall", side) + tagged(arena, "tower", side)
            )
            castle = self._courtyard[side].union(self._ramparts[side])
            constructions = _union(arena.zones_of(ZoneKind.CONSTRUCTION, side))
            self._raise_area[side] = castle.union(constructions)
            self._out_of_castle[side] = _polygons(table.difference(castle))

    def end_zones(self, side: Side) -> tuple[Zone, ...]:
        # RJ E.3, D.3: the robot ends the match in its throne room, its start area.
        return self._arena.zones_of(ZoneKind.END, side)

    def forbidden_zones(self, side: Side, world: WorldSnapshot) -> tuple[Polygon, ...]:
        # RJ E.2.b: the Grail never leaves the courtyard and the ramparts. The planner inflates
        # the zones: the whole robot carrying it stays in the castle.
        if self._grail[side] in world.carrying:
            return self._out_of_castle[side]
        return ()

    def action_refusal(
        self, side: Side, action: Action, world: WorldSnapshot, t: float
    ) -> str | None:
        if action.element_id == self._grail[mirror_side(side)]:
            return "RJ E.2.b: the Grail of the opponent is never moved"
        match action.type:
            case ActionType.PICK_STONES if action.element_id is not None:
                return self._theft_refusal(side, action.element_id, world)
            case ActionType.STORE_STONES:
                return self._storage_refusal(side, world)
            case ActionType.SHOOT_BALLS if t < self._attack:
                return f"RJ E.4.b: no shot counts before the attack phase, at {self._attack} s"
            case type_name if type_name in _RAISING:
                return self._raising_refusal(side, world) or self._end_pose_refusal(
                    side, action, world
                )
            case _:
                return None

    def _theft_refusal(self, side: Side, element_id: str, world: WorldSnapshot) -> str | None:
        # RJ E.1.b: a stone of the opponent castle is taken only once every quarry is empty, and
        # without destroying the castle: never from a rampart. Where the opponent put a stone is
        # unknown (ADR 0012): only its initial place, or where we put it, is checked.
        spec = self._arena.elements[element_id]
        placed_at = world.element(element_id).value.placed_at
        footprint = replace(spec, pose=placed_at).footprint() if placed_at else spec.footprint()
        opponent = mirror_side(side)
        if footprint.intersects(self._ramparts[opponent]):
            return "RJ E.1.b: a stone of the opponent ramparts is never taken"
        if footprint.intersects(self._courtyard[opponent]) and any(
            world.element(i).value.present for i in self._in_quarries
        ):
            return (
                "RJ E.1.b: a stone of the opponent castle is taken only once every quarry is empty"
            )
        return None

    def _storage_refusal(self, side: Side, world: WorldSnapshot) -> str | None:
        # RJ E.1.b: up to 3 stones stored in our courtyard, counted with those the robot
        # carries. Out of the throne room, where they would take the end pose (RJ E.3).
        landing = self._landing(world)
        if (
            landing is None
            or not self._in_storage(side, landing.centroid)
            or self._near_end(side, landing)
        ):
            return "RJ E.1.b: stones are stored in our courtyard, out of the throne room"
        stored = sum(1 for i in self._stones if self._stored(side, world, i))
        carried = len(world.carrying & self._stones)
        if stored + carried > _MAX_STORED:
            return f"RJ E.1.b: at most {_MAX_STORED} stones are stored in the courtyard"
        return None

    def _stored(self, side: Side, world: WorldSnapshot, stone_id: str) -> bool:
        """Stone put by us in our courtyard, out of the ramparts where it builds."""
        placed_at = world.element(stone_id).value.placed_at
        return placed_at is not None and self._in_storage(side, Point(placed_at.x, placed_at.y))

    def _in_storage(self, side: Side, point: Point) -> bool:
        return self._courtyard[side].covers(point) and not self._ramparts[side].covers(point)

    def _near_end(self, side: Side, landing: BaseGeometry) -> bool:
        return landing.distance(self._end[side]) < _END_CLEARANCE

    def _landing(self, world: WorldSnapshot) -> BaseGeometry | None:
        """Footprint of what the robot would put down now; None without its pose."""
        if world.robot_pose is None:
            return None
        at = put_down_pose(world.robot_pose.value, self._reach)
        return replace(self._lying, pose=at).footprint()

    def _raising_refusal(self, side: Side, world: WorldSnapshot) -> str | None:
        # RG F.3, RJ E.1.b, E.2.b: an element goes above 350 mm only in a construction zone or
        # in the castle. The centre of the robot is checked: where the element stands out
        # depends on the mechanics (to validate).
        robot = _robot(world)
        if robot is None or not self._raise_area[side].covers(robot):
            return "RG F.3, RJ E.1.b: above 350 mm only in a construction zone or the castle"
        return None

    def _end_pose_refusal(self, side: Side, action: Action, world: WorldSnapshot) -> str | None:
        # RJ E.3.c: put down in the throne room, an element takes the end pose, and the robot
        # no longer ends entirely in the zone. Taking our Grail puts nothing down.
        if action.type == ActionType.RAISE_GRAIL and self._grail[side] not in world.carrying:
            return None
        landing = self._landing(world)
        if landing is None or self._near_end(side, landing):
            return "RJ E.3.c: nothing is put down in the throne room, which keeps the end pose"
        return None


def _union(zones: tuple[Zone, ...]) -> BaseGeometry:
    return unary_union([zone.polygon for zone in zones])


def _polygons(area: BaseGeometry) -> tuple[Polygon, ...]:
    match area:
        case Polygon():
            return (area,) if not area.is_empty else ()
        case MultiPolygon():
            return tuple(area.geoms)
        case _:
            raise ValueError(f"expected an area, got {area.geom_type}")


def _robot(world: WorldSnapshot) -> Point | None:
    if world.robot_pose is None:
        return None
    pose = world.robot_pose.value
    return Point(pose.x, pose.y)
