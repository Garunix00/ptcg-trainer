from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ai.archetype_policies import StrategicChoicePolicy, StrategicRolloutPolicy
from src.ai.evaluator import NumPyValueNet, load_active_value_net
from src.ai.search import DeterminizedTurnSearch, SearchResult, plan_state_key
from src.engine_adapter.determinizer import match_action_index
from src.engine_adapter.match_adapter import load_config_deck_lines


class MasterAgent:
    """Stage 5B Master AI combining obs-only determinized beam search + NumPyValueNet."""

    def __init__(
        self,
        self_deck_lines: list[str] | None = None,
        opp_deck_lines: list[str] | None = None,
        seed: int = 42,
        time_budget_seconds: float = 0.65,
        max_determinizations: int = 3,
        beam_width: int = 2,
        max_beam_depth: int = 3,
        branch_factor: int = 3,
        value_net: NumPyValueNet | None = None,
        fast_rollout_only: bool = False,
        deck_key: str | None = None,
        opp_deck_key: str | None = None,
    ) -> None:
        self.seed = int(seed)
        self.fast_rollout_only = bool(fast_rollout_only)
        self.value_net = value_net if value_net is not None else load_active_value_net()

        if self_deck_lines is None and deck_key:
            self_deck_lines = load_config_deck_lines(deck_key)[0]
        if opp_deck_lines is None and opp_deck_key:
            opp_deck_lines = load_config_deck_lines(opp_deck_key)[0]

        self.self_deck_lines: list[str] = list(self_deck_lines or [])
        self.opp_deck_lines: list[str] = list(opp_deck_lines or [])
        self.searcher = DeterminizedTurnSearch(
            value_net=self.value_net,
            time_budget_seconds=time_budget_seconds,
            max_determinizations=max_determinizations,
            beam_width=beam_width,
            max_beam_depth=max_beam_depth,
            branch_factor=branch_factor,
        )

        self._decision_seq: int = 0
        self._cached_turn: int | None = None
        self._plan_queue: list[tuple[tuple[Any, ...], tuple[Any, ...]]] = []
        self._choice_cache: list[tuple[str, tuple[Any, ...]]] = []
        self.last_search_result: SearchResult | None = None

    def set_deck_lines(self, self_deck_lines: list[str], opp_deck_lines: list[str]) -> None:
        self.self_deck_lines = list(self_deck_lines)
        self.opp_deck_lines = list(opp_deck_lines)
        self.clear_plan_cache()

    def clear_plan_cache(self) -> None:
        self._cached_turn = None
        self._plan_queue.clear()
        self._choice_cache.clear()

    def select_action_index(self, obs: dict[str, Any], info: dict[str, Any]) -> int:
        avail = info.get("raw_available_actions") or []
        cur_turn = int(obs.get("turn_number", 0))
        if self._cached_turn is not None and self._cached_turn != cur_turn:
            self.clear_plan_cache()

        self._decision_seq += 1

        # 1. Sub-choice prompts: check intra-turn choice cache BEFORE len(avail) <= 1 early return
        if info.get("is_choosing_card"):
            tips = str(getattr(info.get("prompt"), "tips", "") or "")
            if self._cached_turn == cur_turn and self._choice_cache:
                cached_tips, cached_sig = self._choice_cache[0]
                if cached_tips == tips:
                    idx = match_action_index(cached_sig, avail)
                    if idx is not None:
                        self._choice_cache.pop(0)
                        return idx
            # Any uncached choice or cache miss clears BOTH caches cleanly
            self.clear_plan_cache()
            if len(avail) <= 1:
                return 0
            return StrategicChoicePolicy.select_index(avail, obs, tips)

        if len(avail) <= 1:
            self.clear_plan_cache()
            return 0

        # 2. Fast-rollout fallback if decklists aren't supplied or rollout-only mode enabled
        if self.fast_rollout_only or not self.self_deck_lines or not self.opp_deck_lines:
            self.clear_plan_cache()
            return StrategicRolloutPolicy.select_action_index(obs, info)

        # 3. Check intra-turn plan cache keyed by (turn_number, sorted_hand_signature, board_and_flags_signature)
        cur_key = plan_state_key(obs)
        if self._cached_turn == cur_turn and self._plan_queue:
            expected_key, next_sig = self._plan_queue[0]
            if cur_key == expected_key:
                idx = match_action_index(next_sig, avail)
                if idx is not None:
                    self._plan_queue.pop(0)
                    return idx
        # Cache miss or state diverged -> invalidate immediately!
        self.clear_plan_cache()

        # 4. Run obs-only determinized beam search
        res = self.searcher.search(
            obs=obs,
            info=info,
            self_deck_lines=self.self_deck_lines,
            opp_deck_lines=self.opp_deck_lines,
            seed=self.seed + self._decision_seq * 37,
            top_k=3,
        )
        self.last_search_result = res

        best = res.best_line
        if (not res.fast_path) and len(best.turn_plan_sigs) > 1 and best.expected_post_sigs:
            paired: list[tuple[tuple[Any, ...], tuple[Any, ...]]] = []
            for i in range(min(len(best.expected_post_sigs), len(best.turn_plan_sigs) - 1)):
                paired.append((best.expected_post_sigs[i], best.turn_plan_sigs[i + 1]))
            if paired:
                self._cached_turn = cur_turn
                self._plan_queue = paired
                self._choice_cache = list(best.choice_cache)

        return res.best_index

    def analyze_top_lines(
        self,
        obs: dict[str, Any],
        info: dict[str, Any],
        top_k: int = 3,
        seed_offset: int = 0,
    ) -> SearchResult:
        """Non-mutating search used by Live Coach to rank top candidate lines & opponent counterplay."""
        if not self.self_deck_lines or not self.opp_deck_lines:
            return self.searcher.prior_fallback_result(obs, info, top_k=top_k)
        return self.searcher.search(
            obs=obs,
            info=info,
            self_deck_lines=self.self_deck_lines,
            opp_deck_lines=self.opp_deck_lines,
            seed=self.seed + seed_offset,
            top_k=top_k,
        )
