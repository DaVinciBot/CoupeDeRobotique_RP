"""Plays a strategy, step by step (TODO 7.3, ADR 0017; architecture, sections 9.3 and 9.4).

A step goes to its move, waits for not_before, then does its actions in order. Its timeout covers
the three, and on_timeout says what comes next. The order of the steps never changes: the
executor goes round an opponent (navigator), waits, or skips a step it cannot do, and logs each
gap with its reason. The end of the match comes first: the endgame (TODO 7.4) cancels run, which
stops the robot (ADR 0010).
"""

import logging
from dataclasses import dataclass

from dvb_brain.domain.actions import ActionOutcome, ActionResult, ElementChange
from dvb_brain.domain.match_clock import MatchClock
from dvb_brain.domain.match_rules import MatchRules
from dvb_brain.domain.strategy_model import Abort, Action, GoTo, Skip, Step, Strategy
from dvb_brain.domain.world import Construction, Source, WorldModel
from dvb_brain.ports.actuators import ActuatorPort
from dvb_brain.ports.clock import Clock
from dvb_brain.ports.deadline import until
from dvb_brain.ports.watch import Watch
from dvb_brain.services.actions import ActionContext, ActionRegistry, WorldChange
from dvb_brain.services.navigator import Navigator, NavResult

_log = logging.getLogger("strategy.executor")


@dataclass(frozen=True, slots=True)
class ExecutorStatus:
    current_step: str | None  # id of the step being played; None before and after
    progress: int  # steps ended, played or not
    score_estimate: int  # score_delta of the actions done, for display only (ADR 0005)


@dataclass(frozen=True, slots=True)
class _Ending:
    """How a step ended: on its timeout or not, and the points of its actions done."""

    timed_out: bool = False
    points: int = 0
    reason: str = ""  # of the timeout


class StrategyExecutor:
    def __init__(
        self,
        strategy: Strategy,
        navigator: Navigator,
        registry: ActionRegistry,
        rules: MatchRules,
        world: WorldModel,
        actuators: ActuatorPort,
        clock: Clock,
    ) -> None:
        self._strategy = strategy
        self._navigator = navigator
        self._registry = registry
        self._rules = rules
        self._world = world
        self._actuators = actuators
        self._clock = clock
        self._status = Watch[ExecutorStatus](clock)
        self._status.set(ExecutorStatus(None, progress=0, score_estimate=0))

    def status(self) -> Watch[ExecutorStatus]:
        return self._status

    async def run(self, match: MatchClock) -> None:
        """Play the steps until the last one, an abort, or the end of the match."""
        steps = self._strategy.steps
        index = {step.id: i for i, step in enumerate(steps)}
        jumps: set[tuple[str, str]] = set()  # (from, to) of the jumps taken
        progress = score = 0
        i = 0
        while i < len(steps) and match.remaining(self._clock.now()) > 0.0:
            step = steps[i]
            self._status.set(ExecutorStatus(step.id, progress, score))
            _log.info("step_start step=%s label=%s", step.id, step.label)
            ending = await self._play(step, match)
            progress += 1
            score += ending.points
            i += 1
            if not ending.timed_out:
                continue
            match step.on_timeout:
                case Skip():
                    _log.info("step_timeout step=%s then=skip reason=%s", step.id, ending.reason)
                case Abort():
                    _log.info("step_timeout step=%s then=abort reason=%s", step.id, ending.reason)
                    break
                case GoTo(step_id=target) if (step.id, target) not in jumps:
                    _log.info("step_timeout step=%s then=goto:%s", step.id, target)
                    jumps.add((step.id, target))
                    i = index[target]
                case GoTo(step_id=target):
                    _log.info("step_timeout step=%s then=skip jump_taken=%s", step.id, target)
        self._status.set(ExecutorStatus(None, progress, score))
        _log.info("strategy_end steps=%d score_estimate=%d", progress, score)

    async def _play(self, step: Step, match: MatchClock) -> _Ending:
        match_end = match.t0 + match.duration
        deadline = match_end
        if step.timeout is not None:
            deadline = min(match_end, self._clock.now() + step.timeout)
        result = await self._navigator.go_to(step.move, deadline)
        match result:
            case NavResult.ARRIVED:
                pass
            case NavResult.TIMEOUT | NavResult.BLOCKED_BY_OPPONENT:
                return _Ending(timed_out=True, reason=result)
            case NavResult.NO_PATH | NavResult.MOTION_FAULT:
                _log.info("step_skipped step=%s reason=%s", step.id, result)
                return _Ending()
        if step.not_before is not None:
            start = match.t0 + step.not_before
            if start > deadline:
                await self._clock.sleep_until(deadline)
                return _Ending(timed_out=True, reason="not_before after the deadline")
            await self._clock.sleep_until(start)
        points = 0
        for action in step.actions:
            result = await self._act(action, match, deadline)
            if result is None:
                return _Ending(timed_out=True, points=points, reason=f"{action.type} not over")
            if result.outcome is not ActionOutcome.DONE:
                _log.info(
                    "action_%s step=%s action=%s reason=%s",
                    result.outcome,
                    step.id,
                    action.type,
                    result.reason,
                )
                return _Ending(points=points)
            points += action.score_delta
        return _Ending(points=points)

    async def _act(self, action: Action, match: MatchClock, deadline: float) -> ActionResult | None:
        """Do one action, unless the rules refuse it; None at the deadline."""
        now = self._clock.now()
        side = self._strategy.side
        snapshot = self._world.snapshot(now)
        refusal = self._rules.action_refusal(side, action, snapshot, match.elapsed(now))
        if refusal is not None:
            return ActionResult.skipped(refusal)
        ctx = ActionContext(
            actuators=self._actuators,
            navigator=self._navigator,
            clock=self._clock,
            side=side,
            deadline=deadline,
            snapshot=lambda: self._world.snapshot(self._clock.now()),
            report=self._report,
        )
        return await until(self._clock, self._registry.get(action.type)(ctx, action), deadline)

    def _report(self, change: WorldChange) -> None:
        """Write a change an action tells in the world model, at once (ADR 0012, 0017)."""
        now = self._clock.now()
        match change:
            case ElementChange():
                self._world.mark_element(change.element_id, change.state, now, Source.STRATEGY)
            case Construction():
                self._world.add_construction(change, now)
