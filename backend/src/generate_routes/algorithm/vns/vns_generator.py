import logging

from src.generate_routes.algorithm.evaluator import RouteEvaluator
from src.generate_routes.algorithm.evaluator_params import EvaluationBreakdown
from src.generate_routes.algorithm.vns.detour_sampler import DetourSampler
from src.generate_routes.algorithm.vns.neighborhoods import NeighborhoodOperator
from src.generate_routes.algorithm.vns.route_smoother import RouteSmoother
from src.generate_routes.algorithm.vns.stage_connector import StageConnector
from src.generate_routes.algorithm.vns.vns_params import VNSParams
from src.generate_routes.data.map import Map

logger = logging.getLogger(__name__)

# Maps stagnation-ladder index k (1..15) to neighborhood operator id (1..4)
OPERATOR_SCHEDULE: dict[int, int] = {
    **{k: 1 for k in range(1, 5)},
    **{k: 2 for k in range(5, 9)},
    **{k: 3 for k in range(9, 13)},
    **{k: 4 for k in range(13, 16)},
}


class VNSLoopGenerator:
    """Coordinates Variable Neighborhood Search over segmented stage graphs."""

    def __init__(
        self,
        params: VNSParams,
        checkpoints: list[int],
        stage_graphs: list[Map],
        evaluator: RouteEvaluator,
    ) -> None:
        self.params = params
        self.checkpoints = list(checkpoints)
        self.stage_graphs = stage_graphs
        self.evaluator = evaluator
        self.num_stages = len(checkpoints)

        # Coordinate cache shared with evaluator
        self.node_coord_cache: dict[int, tuple[float, float]] = dict(self.evaluator.node_coord_cache)

        # Sub-modules initialization with granular parameter objects
        self.connector = StageConnector(
            stage_graphs=self.stage_graphs,
            evaluator=self.evaluator,
        )
        self.sampler = DetourSampler(
            params=self.params.sampler_params,
            node_coord_cache=self.node_coord_cache,
        )
        self.neighborhoods = NeighborhoodOperator(
            params=self.params.neighborhood_params,
            sampler=self.sampler,
            stage_graphs=self.stage_graphs,
            checkpoints=self.checkpoints,
            target_distance=self.params.target_distance,
        )
        ref_graph = getattr(self.evaluator, "graph", self.stage_graphs[0])
        self.smoother = RouteSmoother(
            params=self.params.smoother_params,
            evaluator=self.evaluator,
            sampler=self.sampler,
            reference_graph=ref_graph,
            target_distance=self.params.target_distance,
        )

    def _sample_initial_solutions(
        self,
        baseline_wps: list[list[int]],
        best_dist: float,
        best_fitness: float,
    ) -> tuple[list[list[int]], list[int], float, float]:
        """Explores initial detours across stages to seed baseline solution."""
        current_wps = [list(stage) for stage in baseline_wps]
        best_path: list[int] = []

        for _ in range(self.params.num_initial_samples - 1):
            sample_wps = [list(stage) for stage in current_wps]
            for s_idx in range(self.num_stages):
                s_nodes = self.neighborhoods._stage_nodes_cache[s_idx]
                g_s = self.stage_graphs[s_idx]
                s_existing = set(sample_wps[s_idx])
                s_allowed = [
                    n
                    for n in s_nodes
                    if not self.sampler.is_in_terminal_zone(n, sample_wps[s_idx][0], sample_wps[s_idx][-1], g_s)
                    and n not in s_existing
                ]
                if s_allowed:
                    cand = self.sampler.select_biased_candidate(
                        s_allowed,
                        sample_wps[s_idx][0],
                        sample_wps[s_idx][-1],
                        g_s,
                        (self.params.target_distance - best_dist) / self.num_stages,
                    )
                    sample_wps[s_idx].insert(1, cand)

            s_path, s_dist, s_fitness = self.connector.evaluate_candidate_stages(sample_wps)
            if s_path and s_fitness > best_fitness:
                best_fitness = s_fitness
                best_path = s_path
                best_dist = s_dist
                current_wps = [list(s) for s in sample_wps]

        return current_wps, best_path, best_dist, best_fitness

    def _advance_stagnation(
        self,
        k: int,
        max_k: int,
        stagnation_counter: int,
    ) -> tuple[int, int, bool]:
        """Advances stagnation counter and neighborhood index; returns (k, stagnation, should_stop)."""
        stagnation_counter += 1
        if k < max_k:
            k += 1
        return k, stagnation_counter, stagnation_counter >= self.params.max_stagnation_iterations

    def _run_vns_loop(
        self,
        current_stage_wps: list[list[int]],
        current_checkpoints: list[int],
        best_path: list[int],
        best_dist: float,
        best_fitness: float,
    ) -> tuple[list[int], float, float]:
        """Runs the main VNS shaking and acceptance loop."""
        current_dist = best_dist
        k = 1
        iteration = 0
        stagnation_counter = 0
        max_k = max(OPERATOR_SCHEDULE)

        while iteration < self.params.max_iterations:
            iteration += 1

            if best_fitness >= self.params.target_fitness:
                logger.info(f"Target fitness reached ({best_fitness:.4f}) at iteration {iteration}. Halting.")
                break

            op_id = OPERATOR_SCHEDULE[k]
            cand_wps, cand_checkpoints = self.neighborhoods.shake(
                current_stage_wps,
                op_id,
                current_dist,
                current_checkpoints=current_checkpoints,
            )
            cand_path, cand_dist, cand_fitness = self.connector.evaluate_candidate_stages(cand_wps)

            if cand_path and cand_fitness > best_fitness:
                self.neighborhoods.record_improvement(op_id)
                best_path, best_dist, best_fitness = cand_path, cand_dist, cand_fitness
                current_stage_wps = [list(s) for s in cand_wps]
                current_checkpoints = list(cand_checkpoints)
                self.checkpoints[:] = current_checkpoints
                self.neighborhoods.checkpoints[:] = current_checkpoints
                current_dist = cand_dist
                k = 1
                stagnation_counter = 0
                continue

            k, stagnation_counter, should_stop = self._advance_stagnation(k, max_k, stagnation_counter)
            if should_stop:
                logger.info(
                    f"Stagnation triggered ({stagnation_counter} iterations without improvement). Stopping VNS."
                )
                break

        return best_path, best_dist, best_fitness

    def generate_route(self) -> tuple[list[int], float]:
        """Executes the main VNS exploration loop, shaking, and post-smoothing."""
        current_checkpoints = list(self.checkpoints)
        current_stage_wps: list[list[int]] = [
            [current_checkpoints[i], current_checkpoints[(i + 1) % self.num_stages]] for i in range(self.num_stages)
        ]

        best_path, best_dist, best_fitness = self.connector.evaluate_candidate_stages(current_stage_wps)

        current_stage_wps, init_path, init_dist, init_fitness = self._sample_initial_solutions(
            current_stage_wps, best_dist, best_fitness
        )
        if init_path:
            best_path, best_dist, best_fitness = init_path, init_dist, init_fitness

        if not best_path:
            return [], -1.0

        best_path, best_dist, best_fitness = self._run_vns_loop(
            current_stage_wps,
            current_checkpoints,
            best_path,
            best_dist,
            best_fitness,
        )

        self.neighborhoods.log_operator_stats()

        if best_path:
            best_path, best_dist = self.smoother.smooth(best_path)
            best_fitness = self.evaluator.evaluate(best_path, total_distance=best_dist)

            breakdown: EvaluationBreakdown = self.evaluator.evaluate_with_breakdown(best_path, best_dist)
            breakdown.log_summary("Best Found VNS Loop (Smoothed)")

        return best_path, best_fitness
