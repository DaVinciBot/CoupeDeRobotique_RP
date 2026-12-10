"""Elements and zones of the 2027 table, as the rules and the actions find them (ADR 0004, 0018)."""

from dvb_brain.domain.arena import Arena, Side, Zone

STONE = "stone"  # kinds of arena.json
GRAIL = "grail"


def tagged(arena: Arena, tag: str, side: Side | None) -> tuple[Zone, ...]:
    """Return the zones with this tag that belong to side; None gives the shared ones."""
    return tuple(z for z in arena.zones.values() if tag in z.tags and z.owner is side)


def grail_of(arena: Arena, side: Side) -> str:
    """Return the id of the Grail of side: the one in its throne room at the start (RJ E.2.b)."""
    throne_rooms = tagged(arena, "throne_room", side)
    (grail,) = (
        e.id
        for e in arena.elements.values()
        if e.kind == GRAIL and any(arena.contains(z.id, e.pose.position) for z in throne_rooms)
    )
    return grail


def quarry_stacks(arena: Arena) -> dict[str, tuple[str, ...]]:
    """Return, by stone id, the stones that start in the same quarry (RJ D.4: 3 per quarry)."""
    stacks: dict[str, tuple[str, ...]] = {}
    for quarry in tagged(arena, "quarry", None):
        stack = tuple(
            sorted(
                e.id
                for e in arena.elements.values()
                if e.kind == STONE and quarry.polygon.covers(e.footprint())
            )
        )
        stacks |= dict.fromkeys(stack, stack)
    return stacks
