"""The action registry and the generic actions of the core (TODO 7.1, ADR 0017)."""

import asyncio

import pytest

from dvb_brain.adapters.fake.actuators import FakeActuators
from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.domain.actions import ActionOutcome, ActionResult
from dvb_brain.domain.arena import Side
from dvb_brain.domain.strategy_model import Action
from dvb_brain.domain.world import WorldModel
from dvb_brain.services.actions import ActionContext, ActionRegistry
from dvb_brain.services.navigator import Navigator


def action(type_name: str, duration: float = 0.0) -> Action:
    return Action(type_name, duration, actuator_id=None, element_id=None, score_delta=0)


@pytest.fixture
def ctx(
    clock: FakeClock, fake_actuators: FakeActuators, navigator: Navigator, world: WorldModel
) -> ActionContext:
    return ActionContext(
        actuators=fake_actuators,
        navigator=navigator,
        clock=clock,
        side=Side.BLUE,
        deadline=100.0,
        snapshot=lambda: world.snapshot(clock.now()),
        report=lambda _change: None,
    )


async def finish_on_the_spot(ctx: ActionContext, action: Action) -> ActionResult:
    return ActionResult.done()


def test_the_core_registers_wait_and_noop() -> None:
    assert ActionRegistry().types() == {"wait", "noop"}


def test_an_edition_registers_its_own_types() -> None:
    registry = ActionRegistry()

    registry.register("lift_flag", finish_on_the_spot)

    assert registry.get("lift_flag") is finish_on_the_spot
    assert registry.types() == {"wait", "noop", "lift_flag"}


@pytest.mark.parametrize("type_name", ["wait", "lift_flag"])
def test_a_type_registered_twice_is_refused(type_name: str) -> None:
    # Two handlers for one name: the strategy could not say which one it means
    registry = ActionRegistry()
    registry.register("lift_flag", finish_on_the_spot)

    with pytest.raises(ValueError, match=type_name):
        registry.register(type_name, finish_on_the_spot)


def test_an_unknown_type_is_a_key_error() -> None:
    with pytest.raises(KeyError):
        ActionRegistry().get("lift_flag")


@pytest.mark.asyncio
async def test_wait_waits_its_duration_on_the_clock(clock: FakeClock, ctx: ActionContext) -> None:
    task = asyncio.ensure_future(ActionRegistry().get("wait")(ctx, action("wait", 2.0)))

    await clock.advance(1.9)
    assert not task.done()
    await clock.advance(0.1)
    assert task.result().outcome is ActionOutcome.DONE


@pytest.mark.asyncio
async def test_noop_is_done_at_once(ctx: ActionContext) -> None:
    result = await ActionRegistry().get("noop")(ctx, action("noop"))

    assert result == ActionResult(ActionOutcome.DONE)


def test_a_failure_or_a_skip_says_why() -> None:
    assert ActionResult.failed("gripper blocked") == ActionResult(
        ActionOutcome.FAILED, "gripper blocked"
    )
    assert ActionResult.skipped("nothing left") == ActionResult(
        ActionOutcome.SKIPPED, "nothing left"
    )
