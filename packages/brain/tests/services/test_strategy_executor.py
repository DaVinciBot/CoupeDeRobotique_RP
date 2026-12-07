"""The strategy executor on the navigator and the fake boards (TODO 7.3, ADR 0017).

The steps go to points of the empty table of the template edition; their actions are handlers of
the test, which note when they run.
"""

import asyncio
import json
import math
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest
from shapely import box

from dvb_brain.adapters.fake.actuators import FakeActuators
from dvb_brain.adapters.fake.clock import FakeClock
from dvb_brain.domain.actions import ActionResult, ElementChange
from dvb_brain.domain.arena import Arena, Side, parse_arena
from dvb_brain.domain.geometry import Vec2
from dvb_brain.domain.match_clock import MatchClock
from dvb_brain.domain.match_rules import MatchRules
from dvb_brain.domain.strategy_model import (
    Abort,
    Action,
    GoTo,
    Move,
    MoveMode,
    OnTimeout,
    Skip,
    Step,
    Strategy,
    Tolerance,
)
from dvb_brain.domain.world import Construction, ElementState, WorldModel
from dvb_brain.services.actions import ActionContext, ActionRegistry
from dvb_brain.services.navigator import Navigator, NavResult
from dvb_brain.services.strategy_executor import ExecutorStatus, StrategyExecutor

pytestmark = pytest.mark.asyncio

TEMPLATE = Path(__file__).parents[4] / "editions" / "_template"
MATCH = MatchClock(t0=0.0, duration=100.0, phase_starts={})
SPEED = 0.5  # m/s
TOLERANCE = Tolerance(position=0.02, angle=math.radians(3))
HERE = (0.25, 0.25)  # m, the start pose of tests/conftest.py: a step there arrives at once
FLAG = "flag"  # the only element of the table of these tests

type Marks = list[tuple[str, float]]


@pytest.fixture
def arena() -> Arena:
    """The template table, with one element on the axis, far from every step."""
    content = json.loads((TEMPLATE / "arena.json").read_bytes())
    content["elements"] = [
        {
            "id": FLAG,
            "kind": FLAG,
            "pose": {"x_mm": 1500, "y_mm": 1800, "theta_deg": 0},
            "size": {"length_mm": 50, "width_mm": 50, "height_mm": 50},
            "mirror_id": FLAG,
        }
    ]
    return parse_arena(json.dumps(content).encode())


@pytest.fixture
def marks() -> Marks:
    return []


@pytest.fixture
def registry(marks: Marks) -> ActionRegistry:
    registry = ActionRegistry()

    async def mark(ctx: ActionContext, action: Action) -> ActionResult:
        marks.append((action.element_id or "", ctx.clock.now()))
        return ActionResult.done()

    async def stuck(ctx: ActionContext, action: Action) -> ActionResult:
        await ctx.clock.sleep(1000.0)
        return ActionResult.done()

    async def fail(ctx: ActionContext, action: Action) -> ActionResult:
        return ActionResult.failed("gripper blocked")

    async def build(ctx: ActionContext, action: Action) -> ActionResult:
        carried = ElementState(
            present=False, taken=True, placed_at=None, carried_by_us=True, confidence=1.0
        )
        ctx.report(ElementChange(FLAG, carried))
        ctx.report(Construction("wall", box(1.0, 1.0, 1.1, 1.1)))
        await ctx.clock.sleep(1000.0)
        return ActionResult.done()

    async def crash(ctx: ActionContext, action: Action) -> ActionResult:
        raise RuntimeError("bug in an action")

    for name, handler in [
        ("mark", mark),
        ("stuck", stuck),
        ("fail", fail),
        ("build", build),
        ("crash", crash),
    ]:
        registry.register(name, handler)
    return registry


@pytest.fixture
def play(
    clock: FakeClock,
    navigator: Navigator,
    registry: ActionRegistry,
    rules: MatchRules,
    world: WorldModel,
    fake_actuators: FakeActuators,
) -> Callable[..., StrategyExecutor]:
    def make(*steps: Step) -> StrategyExecutor:
        strategy = Strategy("test", "_template", Side.BLUE, end_reserve=5.0, steps=steps)
        return StrategyExecutor(
            strategy,
            navigator,
            registry,
            rules,
            world,
            fake_actuators,
            clock,
        )

    return make


def step(
    step_id: str,
    at: tuple[float, float],
    *actions: Action,
    not_before: float | None = None,
    timeout: float | None = None,
    on_timeout: OnTimeout = Skip(),  # noqa: B008 (frozen)
) -> Step:
    move = Move(Vec2(*at), None, SPEED, MoveMode.FORWARD, TOLERANCE)
    return Step(step_id, step_id, move, actions, not_before, timeout, on_timeout)


def act(type_name: str, label: str | None = None, points: int = 0) -> Action:
    return Action(type_name, 0.0, actuator_id=None, element_id=label, score_delta=points)


def mark(label: str, points: int = 0) -> Action:
    return act("mark", label, points)


async def start(
    clock: FakeClock, executor: StrategyExecutor, dt: float, match: MatchClock = MATCH
) -> asyncio.Task[None]:
    task = asyncio.create_task(executor.run(match))
    await clock.advance(dt)
    return task


async def cancel(task: asyncio.Task[None]) -> None:
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


def labels(marks: Marks) -> list[str]:
    return [label for label, _ in marks]


# Order of the steps (architecture, section 9.3)


async def test_steps_are_played_in_order(
    clock: FakeClock, play: Callable[..., StrategyExecutor], marks: Marks
) -> None:
    executor = play(
        step("A", (0.75, 0.25), mark("a", 3)),
        step("B", (0.75, 0.75), mark("b", 2), mark("b2")),
    )

    task = await start(clock, executor, 20.0)

    assert task.done() and task.result() is None
    assert labels(marks) == ["a", "b", "b2"]
    assert executor.status().get() == ExecutorStatus(None, progress=2, score_estimate=5)


async def test_the_status_tells_the_step_being_played(
    clock: FakeClock, play: Callable[..., StrategyExecutor]
) -> None:
    executor = play(step("A", HERE, mark("a", 3)), step("B", HERE, act("stuck")))

    task = await start(clock, executor, 10.0)

    assert executor.status().get() == ExecutorStatus("B", progress=1, score_estimate=3)
    await cancel(task)


async def test_the_actions_wait_for_not_before(
    clock: FakeClock, play: Callable[..., StrategyExecutor], marks: Marks
) -> None:
    await start(clock, play(step("A", HERE, mark("a"), not_before=5.0)), 20.0)

    assert marks == [("a", pytest.approx(5.0, abs=0.01))]


# Timeouts


async def test_a_wait_beyond_the_timeout_ends_the_step_at_its_timeout(
    clock: FakeClock, play: Callable[..., StrategyExecutor], marks: Marks
) -> None:
    executor = play(
        step("A", HERE, mark("a"), not_before=10.0, timeout=3.0), step("B", HERE, mark("b"))
    )

    await start(clock, executor, 20.0)

    assert marks == [("b", pytest.approx(3.0, abs=0.1))]


async def test_the_timeout_covers_the_actions(
    clock: FakeClock, play: Callable[..., StrategyExecutor], marks: Marks
) -> None:
    executor = play(step("A", HERE, act("stuck"), timeout=2.0), step("B", HERE, mark("b")))

    await start(clock, executor, 20.0)

    assert marks == [("b", pytest.approx(2.0, abs=0.1))]


async def test_the_timeout_covers_the_move(
    clock: FakeClock, play: Callable[..., StrategyExecutor], marks: Marks
) -> None:
    executor = play(step("A", (2.5, 1.5), mark("a"), timeout=1.0), step("B", HERE, mark("b")))

    await start(clock, executor, 20.0)

    assert labels(marks) == ["b"]


async def test_abort_ends_the_strategy(
    clock: FakeClock, play: Callable[..., StrategyExecutor], marks: Marks
) -> None:
    executor = play(
        step("A", HERE, act("stuck"), timeout=1.0, on_timeout=Abort()), step("B", HERE, mark("b"))
    )

    task = await start(clock, executor, 5.0)

    assert task.done() and marks == []


async def test_a_jump_is_taken_once_then_skips(
    clock: FakeClock, play: Callable[..., StrategyExecutor], marks: Marks
) -> None:
    # Architecture 9.4: once per jump, so that a strategy never loops
    executor = play(
        step("A", HERE, mark("a")),
        step("B", HERE, act("stuck"), timeout=1.0, on_timeout=GoTo("A")),
        step("C", HERE, mark("c")),
    )

    await start(clock, executor, 20.0)

    assert labels(marks) == ["a", "a", "c"]


@pytest.mark.parametrize(
    ("result", "is_a_timeout"),
    [
        (NavResult.TIMEOUT, True),
        (NavResult.BLOCKED_BY_OPPONENT, True),  # TODO 7.3
        (NavResult.NO_PATH, False),  # an impossible step is skipped (architecture 8.4)
        (NavResult.MOTION_FAULT, False),
    ],
)
async def test_a_step_the_navigator_does_not_end(
    clock: FakeClock,
    play: Callable[..., StrategyExecutor],
    marks: Marks,
    navigator: Navigator,
    monkeypatch: pytest.MonkeyPatch,
    result: NavResult,
    is_a_timeout: bool,
) -> None:
    async def go_to(target: Move, deadline: float) -> NavResult:
        return result if target.position.y > 0.5 else NavResult.ARRIVED

    monkeypatch.setattr(navigator, "go_to", go_to)
    executor = play(
        step("A", (0.25, 0.75), mark("a"), on_timeout=GoTo("C")),
        step("B", HERE, mark("b")),
        step("C", HERE, mark("c")),
    )

    await start(clock, executor, 20.0)

    assert labels(marks) == (["c"] if is_a_timeout else ["b", "c"])


async def test_the_end_of_the_match_ends_the_strategy(
    clock: FakeClock, play: Callable[..., StrategyExecutor], marks: Marks
) -> None:
    executor = play(step("A", HERE, act("stuck")), step("B", HERE, mark("b")))
    match = MatchClock(t0=0.0, duration=10.0, phase_starts={})

    task = await start(clock, executor, 9.9, match)
    assert not task.done()
    await clock.advance(0.2)

    assert task.done() and marks == []


# Actions


async def test_a_refused_action_skips_the_rest_of_its_step(
    clock: FakeClock,
    play: Callable[..., StrategyExecutor],
    marks: Marks,
    rules: Any,  # FakeRules of conftest.py
    caplog: pytest.LogCaptureFixture,
) -> None:
    rules.refused["stuck"] = "RJ X.1: not now"
    executor = play(
        step("A", HERE, act("stuck"), mark("a"), on_timeout=Abort()), step("B", HERE, mark("b"))
    )

    with caplog.at_level("INFO", logger="strategy.executor"):
        await start(clock, executor, 5.0)

    assert labels(marks) == ["b"]  # not a timeout: abort did not apply
    assert "RJ X.1: not now" in caplog.text


async def test_an_action_not_done_skips_the_rest_of_its_step(
    clock: FakeClock,
    play: Callable[..., StrategyExecutor],
    marks: Marks,
    caplog: pytest.LogCaptureFixture,
) -> None:
    executor = play(
        step("A", HERE, act("fail"), mark("a", 5), on_timeout=Abort()),
        step("B", HERE, mark("b", 1)),
    )

    with caplog.at_level("INFO", logger="strategy.executor"):
        await start(clock, executor, 5.0)

    assert labels(marks) == ["b"]
    assert executor.status().get() == ExecutorStatus(None, progress=2, score_estimate=1)
    assert "gripper blocked" in caplog.text


async def test_what_an_action_tells_goes_to_the_world_at_once(
    clock: FakeClock, play: Callable[..., StrategyExecutor], world: WorldModel
) -> None:
    # The action is cancelled at the timeout: what it did is known all the same (ADR 0017)
    await start(clock, play(step("A", HERE, act("build"), timeout=1.0)), 5.0)

    snapshot = world.snapshot(clock.now())
    assert snapshot.carrying == {FLAG}
    assert "wall" in snapshot.our_constructions


async def test_an_exception_of_an_action_goes_through(
    clock: FakeClock, play: Callable[..., StrategyExecutor]
) -> None:
    # The safety monitor makes it a FAULT (TODO 8.2)
    task = await start(clock, play(step("A", HERE, act("crash"))), 5.0)

    with pytest.raises(RuntimeError, match="bug in an action"):
        task.result()
