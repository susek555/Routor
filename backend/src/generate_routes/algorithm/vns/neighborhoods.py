import logging
import random
from abc import ABC, abstractmethod
from dataclasses import dataclass

from src.generate_routes.algorithm.common_utils import AreaDistanceCalculator
from src.generate_routes.algorithm.vns.detour_sampler import DetourSampler
from src.generate_routes.algorithm.vns.vns_params import NeighborhoodParams
from src.generate_routes.data.map import Map

logger = logging.getLogger(__name__)


@dataclass
class OperatorStats:
    """Tracks invocation count and success rate for a neighborhood operator."""

    calls: int = 0
    improvements: int = 0

    @property
    def hit_rate(self) -> float:
        return (self.improvements / self.calls * 100.0) if self.calls > 0 else 0.0


@dataclass(frozen=True)
class MoveContext:
    """Shared read-only context passed to neighborhood operators during shaking."""

    params: NeighborhoodParams
    sampler: DetourSampler
    stage_graphs: list[Map]
    stage_nodes_cache: list[list[int]]
    dist_calc: AreaDistanceCalculator
    target_distance: float
    num_stages: int

    def get_allowed_candidates(
        self,
        stage_idx: int,
        start_cp: int,
        dest_cp: int,
        existing_wps: set[int],
    ) -> list[int]:
        """Filters nodes outside the protected terminal zone and currently used waypoints."""
        stage_nodes = self.stage_nodes_cache[stage_idx]
        graph = self.stage_graphs[stage_idx]

        allowed = [
            n
            for n in stage_nodes
            if not self.sampler.is_in_terminal_zone(n, start_cp, dest_cp, graph) and n not in existing_wps
        ]
        return allowed if allowed else [n for n in stage_nodes if n not in existing_wps]


@dataclass
class MoveState:
    """Mutable candidate state passed to a neighborhood operator during shaking."""

    wps: list[list[int]]
    checkpoints: list[int]
    stage_idx: int
    needed_dist: float
    allowed_cands: list[int]


class BaseNeighborhoodMove(ABC):
    """Abstract base class for a VNS neighborhood perturbation operator."""

    op_id: int
    name: str

    @abstractmethod
    def apply(self, state: MoveState, ctx: MoveContext) -> None:
        """Mutates candidate state (waypoints and optionally checkpoints) in-place."""


class BiasedDetourMove(BaseNeighborhoodMove):
    """op_id = 1: Insert or replace a single detour waypoint in a stage."""

    op_id = 1
    name = "Biased Detour (Insert/Replace)"

    def apply(self, state: MoveState, ctx: MoveContext) -> None:
        max_allowed = ctx.params.max_detours_per_stage + 2
        graph = ctx.stage_graphs[state.stage_idx]
        stage_wps = state.wps[state.stage_idx]

        if state.needed_dist > 0.0 and len(stage_wps) < max_allowed and state.allowed_cands:
            insert_pos = random.randint(1, len(stage_wps) - 1)  # noqa: S311
            cand = ctx.sampler.select_biased_candidate(
                state.allowed_cands, stage_wps[insert_pos - 1], stage_wps[insert_pos], graph, state.needed_dist
            )
            stage_wps.insert(insert_pos, cand)
        elif len(stage_wps) > 2 and state.allowed_cands:  # noqa: PLR2004
            idx = random.randint(1, len(stage_wps) - 2)  # noqa: S311
            stage_wps[idx] = ctx.sampler.select_biased_candidate(
                state.allowed_cands, stage_wps[idx - 1], stage_wps[idx + 1], graph, state.needed_dist
            )


class MultiStageExpansionMove(BaseNeighborhoodMove):
    """op_id = 2: Stretch two consecutive stages simultaneously."""

    op_id = 2
    name = "Multi-Stage Expansion"

    def apply(self, state: MoveState, ctx: MoveContext) -> None:
        max_allowed = ctx.params.max_detours_per_stage + 2
        for offset in (0, 1):
            s_idx = (state.stage_idx + offset) % ctx.num_stages
            stage_wps = state.wps[s_idx]
            s_allowed = ctx.get_allowed_candidates(s_idx, stage_wps[0], stage_wps[-1], set(stage_wps))
            if s_allowed and len(stage_wps) < max_allowed:
                ins_pos = random.randint(1, len(stage_wps) - 1)  # noqa: S311
                cand = ctx.sampler.select_biased_candidate(
                    s_allowed,
                    stage_wps[ins_pos - 1],
                    stage_wps[ins_pos],
                    ctx.stage_graphs[s_idx],
                    state.needed_dist / 2.0,
                )
                stage_wps.insert(ins_pos, cand)


class RuinAndRecreateMove(BaseNeighborhoodMove):
    """op_id = 3: Reset a stage to its chord and insert a fresh detour."""

    op_id = 3
    name = "Ruin and Recreate"

    def apply(self, state: MoveState, ctx: MoveContext) -> None:
        start_cp, dest_cp = state.wps[state.stage_idx][0], state.wps[state.stage_idx][-1]
        state.wps[state.stage_idx] = [start_cp, dest_cp]
        clean_allowed = [n for n in state.allowed_cands if n not in (start_cp, dest_cp)]
        if state.needed_dist > 0.0 and clean_allowed:
            fresh_cand = ctx.sampler.select_biased_candidate(
                clean_allowed, start_cp, dest_cp, ctx.stage_graphs[state.stage_idx], state.needed_dist
            )
            state.wps[state.stage_idx].insert(1, fresh_cand)


class CheckpointShiftMove(BaseNeighborhoodMove):
    """op_id = 4: Reposition a checkpoint node on the candidate copy."""

    op_id = 4
    name = "Checkpoint Shift / Retract"

    def apply(self, state: MoveState, ctx: MoveContext) -> None:
        if ctx.num_stages <= 1:
            return

        cp_idx = random.randint(1, ctx.num_stages - 1)  # noqa: S311
        curr_cp = state.checkpoints[cp_idx]
        g_curr = ctx.stage_graphs[cp_idx]
        c_cp = ctx.sampler.get_coord(curr_cp, g_curr)
        other_cps = {state.checkpoints[i] for i in range(ctx.num_stages) if i != cp_idx}

        local_candidates = [
            n
            for n in ctx.stage_nodes_cache[cp_idx]
            if ctx.params.checkpoint_min_shift_distance_meters
            <= ctx.dist_calc.distance(ctx.sampler.get_coord(n, g_curr), c_cp)
            <= ctx.params.checkpoint_shift_radius_meters
            and n not in other_cps
        ]

        if local_candidates:
            replacement_cp = random.choice(local_candidates)  # noqa: S311
            state.checkpoints[cp_idx] = replacement_cp
            state.wps[(cp_idx - 1) % ctx.num_stages][-1] = replacement_cp
            state.wps[cp_idx][0] = replacement_cp


class NeighborhoodOperator:
    """Executes shaking operators across configured neighborhood structures."""

    def __init__(  # noqa: PLR0913
        self,
        params: NeighborhoodParams,
        sampler: DetourSampler,
        stage_graphs: list[Map],
        checkpoints: list[int],
        target_distance: float,
        operators: list[BaseNeighborhoodMove] | None = None,
    ) -> None:
        self.params = params
        self.sampler = sampler
        self.stage_graphs = stage_graphs
        self.checkpoints = list(checkpoints)
        self.target_distance = target_distance
        self.num_stages = len(checkpoints)

        self._ctx = MoveContext(
            params=params,
            sampler=sampler,
            stage_graphs=stage_graphs,
            stage_nodes_cache=[list(g.nodes()) for g in stage_graphs],
            dist_calc=AreaDistanceCalculator.get_instance(),
            target_distance=target_distance,
            num_stages=self.num_stages,
        )
        # Zachowane dla kompatybilności z _sample_initial_solutions w VNSLoopGenerator
        self._stage_nodes_cache = self._ctx.stage_nodes_cache

        moves = operators or [
            BiasedDetourMove(),
            MultiStageExpansionMove(),
            RuinAndRecreateMove(),
            CheckpointShiftMove(),
        ]
        self._operators: dict[int, BaseNeighborhoodMove] = {move.op_id: move for move in moves}
        self.stats: dict[int, OperatorStats] = {op_id: OperatorStats() for op_id in self._operators}

    def record_improvement(self, op_id: int) -> None:
        """Increments successful improvement counter for operator op_id."""
        self.stats[op_id].improvements += 1

    def shake(
        self,
        current_stage_wps: list[list[int]],
        op_id: int,
        current_dist: float,
        current_checkpoints: list[int] | None = None,
    ) -> tuple[list[list[int]], list[int]]:
        """Applies neighborhood perturbation op_id and returns candidate waypoints + checkpoints."""
        self.stats[op_id].calls += 1
        new_wps = [list(stage) for stage in current_stage_wps]
        base_checkpoints = current_checkpoints if current_checkpoints is not None else self.checkpoints
        new_checkpoints = list(base_checkpoints)
        needed_dist = max(0.0, self.target_distance - current_dist)

        stage_idx = random.randint(0, self.num_stages - 1)  # noqa: S311
        if not self._ctx.stage_nodes_cache[stage_idx]:
            return new_wps, new_checkpoints

        start_cp, dest_cp = new_wps[stage_idx][0], new_wps[stage_idx][-1]
        allowed_candidates = self._ctx.get_allowed_candidates(stage_idx, start_cp, dest_cp, set(new_wps[stage_idx]))

        operator = self._operators.get(op_id)
        if operator:
            state = MoveState(
                wps=new_wps,
                checkpoints=new_checkpoints,
                stage_idx=stage_idx,
                needed_dist=needed_dist,
                allowed_cands=allowed_candidates,
            )
            operator.apply(state, self._ctx)

        return new_wps, new_checkpoints

    def log_operator_stats(self) -> None:
        """Logs diagnostic summary of neighborhood operator invocations and success rates."""
        header_border = "=" * 70
        divider = "-" * 70

        lines = [
            f"\n{header_border}",
            "NEIGHBORHOOD OPERATOR PERFORMANCE SUMMARY (VNS)",
            header_border,
            f"{'op':<3} | {'Operator Name':<32} | {'Calls':<10} | {'Success':<8} | {'Hit Rate':<8}",
            divider,
        ]

        for op_id in sorted(self._operators):
            op = self._operators[op_id]
            st = self.stats[op_id]
            lines.append(f"{op_id:<3} | {op.name:<32} | {st.calls:<10} | {st.improvements:<8} | {st.hit_rate:>6.1f}%")

        lines.append(f"{header_border}\n")
        logger.info("\n".join(lines))
