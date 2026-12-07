"""Registry of the game actions, and what a handler gets (TODO 7.1, ADR 0017).

A strategy names its actions by type (architecture, section 9.1). The core registers wait and
noop; each edition registers its own (Edition.register_actions, ADR 0006). A handler moves the
robot through the navigator only, never through the motion port: no move starts while the lidar
is mute (ADR 0015). It reads the world and tells its changes through the context; the executor
writes them in the world model at once (ADR 0012).
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from dvb_brain.domain.actions import ActionResult, ElementChange
from dvb_brain.domain.arena import Side
from dvb_brain.domain.strategy_model import Action
from dvb_brain.domain.world import Construction, WorldSnapshot
from dvb_brain.ports.actuators import ActuatorPort
from dvb_brain.ports.clock import Clock
from dvb_brain.services.navigator import Navigator

type WorldChange = ElementChange | Construction


@dataclass(frozen=True, slots=True)
class ActionContext:
    actuators: ActuatorPort
    navigator: Navigator
    clock: Clock
    side: Side  # of the strategy
    deadline: float  # s, on the Clock: the end of the step, finite (ADR 0014)
    snapshot: Callable[[], WorldSnapshot]  # the world now
    report: Callable[[WorldChange], None]  # tells a change at once, before the action ends


type Handler = Callable[[ActionContext, Action], Awaitable[ActionResult]]


class ActionRegistry:
    """Handlers by action type; wait and noop come with the core."""

    def __init__(self) -> None:
        self._handlers: dict[str, Handler] = {}
        self.register("wait", wait)
        self.register("noop", noop)

    def register(self, type_name: str, handler: Handler) -> None:
        """Add a type; ValueError when it already has a handler."""
        if type_name in self._handlers:
            raise ValueError(f"action type {type_name!r} is already registered")
        self._handlers[type_name] = handler

    def get(self, type_name: str) -> Handler:
        """Return the handler of a type; KeyError when none is registered."""
        return self._handlers[type_name]

    def types(self) -> frozenset[str]:
        """Return the registered types, which check_strategy accepts (ADR 0005)."""
        return frozenset(self._handlers)


async def wait(ctx: ActionContext, action: Action) -> ActionResult:
    """Wait the duration of the action on the clock."""
    await ctx.clock.sleep(action.duration)
    return ActionResult.done()


async def noop(ctx: ActionContext, action: Action) -> ActionResult:
    """Do nothing: a step that only goes somewhere."""
    return ActionResult.done()
