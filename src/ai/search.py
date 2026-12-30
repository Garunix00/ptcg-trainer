from __future__ import annotations

import math
import random
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from ptcg.core.enums import PlayerId

from src.ai.archetype_policies import (
    ActionPriorPolicy,
    StrategicChoicePolicy,
    StrategicRolloutPolicy,
    estimate_action_attack_damage,
)
from src.ai.evaluator import (
    NumPyValueNet,
    ValueWeights,
    load_active_value_net,
    score_features,
)
from src.engine_adapter.determinizer import (
    _card_key,
    action_signature,
    board_and_flags_signature,
    build_belief_world,
    clone_sim_env,
    close_sim_env,
    match_action_index,
)
from src.engine_adapter.match_adapter import enrich_obs_from_gamestate


@dataclass
class CandidateAction:
    name: str
    feature_deltas: dict[str, float]


def select_best_action(
    base_features: dict[str, float],
    candidates: list[CandidateAction],
    weights: ValueWeights,
    time_budget_seconds: float = 20.0,
    max_determinizations: int = 200,
    seed: int = 42,
) -> tuple[CandidateAction, dict]:
    """
    Hidden-information determinized search:
    Samples plausible hidden opponent states (gust/spread/disruption noise)
    within `time_budget_seconds` and picks the highest average-scoring move.
    """
    if not candidates:
        raise ValueError("No candidate actions provided.")

    rng = random.Random(seed)
    t_start = time.perf_counter()
    scores = {c.name: 0.0 for c in candidates}
    samples_run = 0

    for _ in range(max_determinizations):
        if (time.perf_counter() - t_start) >= time_budget_seconds:
            break
        hidden_gust_noise = rng.uniform(-0.15, 0.25)
        hidden_spread_noise = rng.uniform(-0.10, 0.20)
        for cand in candidates:
            sim_feats = dict(base_features)
            for k, v in cand.feature_deltas.items():
                sim_feats[k] = sim_feats.get(k, 0.0) + v
            sim_feats["gust_threat"] = max(0.0, min(1.0, sim_feats.get("gust_threat", 0.0) + hidden_gust_noise))
            sim_feats["low_hp_bench_risk"] = max(0.0, sim_feats.get("low_hp_bench_risk", 0.0) + hidden_spread_noise)
            scores[cand.name] += score_features(sim_feats, weights)
        samples_run += 1

    avg_scores = {k: round(v / max(1, samples_run), 4) for k, v in scores.items()}
    best = max(candidates, key=lambda c: avg_scores[c.name])
    elapsed = time.perf_counter() - t_start
    return best, {
        "samples_run": samples_run,
        "elapsed_ms": round(elapsed * 1000, 2),
        "avg_scores": avg_scores,
        "reliability": "HEURISTIC DETERMINIZATION (will improve as card engine + self-play data grow)",
    }


_DRAW_OR_RANDOM_TRAINERS = frozenset(
    {
        "lillie's determination",
        "professor's research",
        "judge",
        "unfair stamp",
        "iono",
        "team rocket's archer",
        "team rocket's ariana",
        "team rocket's factory",
        "crushing hammer",
        "pokégear 3.0",
        "pokegear 3.0",
        "bug catching set",
        "ciphermaniac's codebreaking",
    }
)

_DRAW_OR_RANDOM_ABILITIES = frozenset(
    {
        "trade",
        "recon directive",
        "lunar cycle",
        "flip the script",
        "run away draw",
        "run errand",
        "teal dance",
        "team rocket's factory",
        "ruler's roar",
        "metal maker",
        "data scan",
        "adventurous discovery",
    }
)

_DRAW_OR_RANDOM_ATTACKS = frozenset(
    {
        "seek inspiration",
        "rapid-fire combo",
        "double kick",
        "whirlpool",
        "tumbling attack",
        "rapid draw",
        "corkscrew dive",
        "allure",
        "collect",
        "greedy fang",
    }
)


def _is_draw_or_random_action(action: Any) -> bool:
    cls_name = type(action).__name__
    src = getattr(action, "source", None)
    src_name = str(getattr(src, "name", "")).strip().lower()
    if cls_name in ("UseItemAction", "UseSupporterAction", "PutStadiumAction"):
        return src_name in _DRAW_OR_RANDOM_TRAINERS
    if cls_name == "UseAbilityAction":
        ab_name = str(getattr(getattr(action, "ability", None), "name", "")).strip().lower()
        return ab_name in _DRAW_OR_RANDOM_ABILITIES
    if cls_name == "AttackAction":
        atk_name = str(getattr(getattr(action, "attack", None), "name", "")).strip().lower()
        return atk_name in _DRAW_OR_RANDOM_ATTACKS
    return False


def sorted_hand_signature(obs: dict[str, Any]) -> tuple[tuple[str, str, str], ...]:
    hand = (obs.get("self") or {}).get("hand") or []
    return tuple(sorted(_card_key(c) for c in hand))


def plan_state_key(obs: dict[str, Any]) -> tuple[int, tuple[tuple[str, str, str], ...], tuple[Any, ...]]:
    """Key `(turn_number, sorted_hand_signature, board_and_flags_signature)` for intra-turn plan reuse."""
    return (
        int(obs.get("turn_number", 0)),
        sorted_hand_signature(obs),
        board_and_flags_signature(obs),
    )


def _obs_for_sim(env, viewer_id: PlayerId) -> dict[str, Any]:
    """Build masked observation from a simulated PokemonTCG matching EngineSession.observe."""
    obs = env.observe(viewer_id)
    return enrich_obs_from_gamestate(obs, env.gamestate, viewer_id)


def _sim_acting_player(env) -> PlayerId:
    avail = getattr(env, "cur_available_actions", None) or []
    if avail and hasattr(avail[0], "playerId"):
        return avail[0].playerId
    return env.gamestate.turn or PlayerId.PLAYER1


def _describe_action_simple(action: Any) -> str:
    cls_name = type(action).__name__
    if cls_name == "PassTurn":
        return "Pass Turn"
    if hasattr(action, "to_nl"):
        try:
            return str(action.to_nl())
        except Exception:
            pass
    src = getattr(action, "source", None)
    return f"{cls_name}: {getattr(src, 'name', '')}"


def _step_and_resolve_subchoices(
    env,
    action: Any,
    self_id: PlayerId,
    choice_cache: list[tuple[str, tuple[Any, ...]]] | None = None,
    max_subchoices: int = 8,
) -> tuple[bool, PlayerId | None]:
    """Execute `action` on `env` and resolve any immediate ChooseCardAction sub-prompts."""
    _obs, _rew, done, info = env.step(action)
    try:
        setattr(env, "_last_sim_info", info)
    except Exception:
        pass
    if done:
        return True, info.get("winner")

    steps = 0
    while info.get("is_choosing_card") and not done and steps < max_subchoices:
        avail = info.get("raw_available_actions") or []
        if not avail:
            break
        actor = _sim_acting_player(env)
        obs_cur = _obs_for_sim(env, actor)
        c_idx = StrategicChoicePolicy.select_index(
            avail, obs_cur, str(getattr(info.get("prompt"), "tips", "") or "")
        )
        chosen_act = avail[c_idx]
        if choice_cache is not None and actor == self_id:
            tips = str(getattr(info.get("prompt"), "tips", "") or "")
            choice_cache.append((tips, action_signature(chosen_act, env.gamestate)))
        _obs, _rew, done, info = env.step(chosen_act)
        try:
            setattr(env, "_last_sim_info", info)
        except Exception:
            pass
        steps += 1
        if done:
            return True, info.get("winner")
    return bool(done), info.get("winner")


def _finish_self_turn_greedily(
    env,
    self_id: PlayerId,
    max_steps: int = 14,
) -> tuple[bool, PlayerId | None, list[str]]:
    """Greedily complete the rest of `self_id`'s current turn using StrategicRolloutPolicy."""
    notes: list[str] = []
    done = False
    winner = None
    steps = 0
    turn_ended = False
    while not done and _sim_acting_player(env) == self_id and steps < max_steps:
        avail = env.cur_available_actions
        if not avail:
            break
        obs_cur = _obs_for_sim(env, self_id)
        last_info = getattr(env, "_last_sim_info", None)
        cur_prompt = (
            last_info.get("prompt")
            if isinstance(last_info, dict) and env.gamestate.is_choosing_card
            else None
        )
        info_cur = {
            "is_choosing_card": env.gamestate.is_choosing_card,
            "raw_available_actions": avail,
            "prompt": cur_prompt,
        }
        idx = StrategicRolloutPolicy.select_action_index(obs_cur, info_cur)
        act = avail[idx]
        notes.append(_describe_action_simple(act))
        _obs, _rew, done, info = env.step(act)
        try:
            setattr(env, "_last_sim_info", info)
        except Exception:
            pass
        steps += 1
        if done:
            winner = info.get("winner")
            break
        # Resolve subchoices immediately
        sub_steps = 0
        while info.get("is_choosing_card") and not done and sub_steps < 8:
            sub_avail = info.get("raw_available_actions") or []
            if not sub_avail:
                break
            actor = _sim_acting_player(env)
            sub_obs = _obs_for_sim(env, actor)
            c_idx = StrategicChoicePolicy.select_index(
                sub_avail, sub_obs, str(getattr(info.get("prompt"), "tips", "") or "")
            )
            _obs, _rew, done, info = env.step(sub_avail[c_idx])
            try:
                setattr(env, "_last_sim_info", info)
            except Exception:
                pass
            sub_steps += 1
            if done:
                winner = info.get("winner")
                break
        if done:
            break
        if type(act).__name__ in ("AttackAction", "PassTurn"):
            turn_ended = True
            break

    # Guarantee self turn terminates cleanly so opponent 1-ply counter-turn always executes
    if not done and not turn_ended and _sim_acting_player(env) == self_id:
        avail = env.cur_available_actions or []
        if avail:
            obs_cur = _obs_for_sim(env, self_id)
            atk_cands = [
                (i, ActionPriorPolicy.score_action(a, obs_cur, avail), a)
                for i, a in enumerate(avail)
                if type(a).__name__ == "AttackAction"
            ]
            if atk_cands:
                atk_cands.sort(key=lambda x: -x[1])
                fin_act = atk_cands[0][2]
            else:
                fin_act = next(
                    (a for a in avail if type(a).__name__ == "PassTurn"),
                    avail[0],
                )
            notes.append(_describe_action_simple(fin_act))
            done, winner = _step_and_resolve_subchoices(env, fin_act, self_id)

    return done, winner, notes


def _run_opponent_counter_turn(
    env,
    self_id: PlayerId,
    max_opp_steps: int = 16,
) -> tuple[bool, PlayerId | None, list[str]]:
    """Run 1-ply opponent counter-turn rollout until turn returns to `self_id` or game ends."""
    opp_id = PlayerId.PLAYER2 if self_id == PlayerId.PLAYER1 else PlayerId.PLAYER1
    opp_actions: list[str] = []
    done = False
    winner = None
    steps = 0

    while not done and _sim_acting_player(env) == opp_id and steps < max_opp_steps:
        avail = env.cur_available_actions
        if not avail:
            break
        obs_opp = _obs_for_sim(env, opp_id)
        last_info = getattr(env, "_last_sim_info", None)
        cur_prompt = (
            last_info.get("prompt")
            if isinstance(last_info, dict) and env.gamestate.is_choosing_card
            else None
        )
        info_opp = {
            "is_choosing_card": env.gamestate.is_choosing_card,
            "raw_available_actions": avail,
            "prompt": cur_prompt,
        }
        idx = StrategicRolloutPolicy.select_action_index(obs_opp, info_opp)
        act = avail[idx]
        cls_name = type(act).__name__
        if cls_name in ("AttackAction", "UseSupporterAction", "UseAbilityAction", "UseItemAction"):
            opp_actions.append(_describe_action_simple(act))
        _obs, _rew, done, info = env.step(act)
        try:
            setattr(env, "_last_sim_info", info)
        except Exception:
            pass
        steps += 1
        if done:
            winner = info.get("winner")
            break
        # Resolve any prompt (including self Active promotion if opponent KO'd our Active!)
        sub_steps = 0
        while info.get("is_choosing_card") and not done and sub_steps < 8:
            sub_avail = info.get("raw_available_actions") or []
            if not sub_avail:
                break
            actor = _sim_acting_player(env)
            sub_obs = _obs_for_sim(env, actor)
            c_idx = StrategicChoicePolicy.select_index(
                sub_avail, sub_obs, str(getattr(info.get("prompt"), "tips", "") or "")
            )
            _obs, _rew, done, info = env.step(sub_avail[c_idx])
            try:
                setattr(env, "_last_sim_info", info)
            except Exception:
                pass
            sub_steps += 1
            if done:
                winner = info.get("winner")
                break
        if done:
            break
        if cls_name in ("AttackAction", "PassTurn"):
            break

    # If self needs to promote a replacement Active after opponent attack KO, resolve cleanly
    promote_guard = 0
    while not done and env.gamestate.is_choosing_card and _sim_acting_player(env) == self_id and promote_guard < 4:
        sub_avail = env.cur_available_actions
        if not sub_avail:
            break
        sub_obs = _obs_for_sim(env, self_id)
        last_info = getattr(env, "_last_sim_info", None)
        tips_txt = (
            str(getattr(last_info.get("prompt"), "tips", "") or "")
            if isinstance(last_info, dict)
            else ""
        )
        c_idx = StrategicChoicePolicy.select_index(sub_avail, sub_obs, tips_txt or "knocked out")
        _obs, _rew, done, info = env.step(sub_avail[c_idx])
        try:
            setattr(env, "_last_sim_info", info)
        except Exception:
            pass
        promote_guard += 1
        if done:
            winner = info.get("winner")
            break

    return done, winner, opp_actions


@dataclass
class SearchLine:
    action_index: int
    action_sig: tuple[Any, ...]
    action_label: str
    win_prob: float
    eval_score: float
    samples_run: int
    turn_plan_labels: list[str] = field(default_factory=list)
    turn_plan_sigs: list[tuple[Any, ...]] = field(default_factory=list)
    expected_post_sigs: list[tuple[Any, ...]] = field(default_factory=list)
    choice_cache: list[tuple[str, tuple[Any, ...]]] = field(default_factory=list)
    counterplay_summary: str = ""


@dataclass
class SearchResult:
    best_index: int
    best_line: SearchLine
    top_lines: list[SearchLine]
    opponent_counterplay: list[dict[str, Any]]
    samples_run: int
    elapsed_ms: float
    fast_path: bool = False
    reliability: str = "DETERMINIZED BEAM + 1-PLY OPPONENT COUNTER-TURN"


class DeterminizedTurnSearch:
    """CPU-budgeted obs-only determinized intra-turn beam search + 1-ply opponent reply."""

    def __init__(
        self,
        value_net: NumPyValueNet | None = None,
        time_budget_seconds: float = 0.8,
        max_determinizations: int = 4,
        beam_width: int = 2,
        max_beam_depth: int = 3,
        branch_factor: int = 3,
    ) -> None:
        if isinstance(time_budget_seconds, bool):
            raise ValueError(f"time_budget_seconds must be finite float, got {time_budget_seconds!r}")
        tb = float(time_budget_seconds)
        if not math.isfinite(tb):
            raise ValueError(f"time_budget_seconds must be finite, got {time_budget_seconds!r}")
        self.value_net = value_net if value_net is not None else load_active_value_net()
        self.time_budget_seconds = max(0.05, min(20.0, tb))
        self.max_determinizations = max(1, min(64, int(max_determinizations)))
        self.beam_width = max(1, min(16, int(beam_width)))
        self.max_beam_depth = max(1, min(6, int(max_beam_depth)))
        self.branch_factor = max(2, min(16, int(branch_factor)))

    def _eval_terminal_or_obs(
        self,
        env,
        self_id: PlayerId,
        done: bool,
        winner: PlayerId | None,
    ) -> float:
        if done:
            if winner == self_id:
                return 0.999
            if winner is None:
                return 0.50
            return 0.001
        obs_after = _obs_for_sim(env, self_id)
        return self.value_net.evaluate_obs(obs_after)

    def _fast_path_check(
        self,
        obs: dict[str, Any],
        avail: list[Any],
        info: dict[str, Any],
    ) -> SearchResult | None:
        if not avail:
            raise ValueError("No available actions.")
        if len(avail) == 1:
            sig = action_signature(avail[0])
            lbl = _describe_action_simple(avail[0])
            line = SearchLine(
                action_index=0,
                action_sig=sig,
                action_label=lbl,
                win_prob=self.value_net.evaluate_obs(obs),
                eval_score=1.0,
                samples_run=1,
                turn_plan_labels=[lbl],
                turn_plan_sigs=[sig],
            )
            return SearchResult(
                best_index=0,
                best_line=line,
                top_lines=[line],
                opponent_counterplay=[],
                samples_run=1,
                elapsed_ms=0.1,
                fast_path=True,
            )

        if info.get("is_choosing_card"):
            tips = str(getattr(info.get("prompt"), "tips", "") or "")
            idx = StrategicChoicePolicy.select_index(avail, obs, tips)
            sig = action_signature(avail[idx])
            lbl = _describe_action_simple(avail[idx])
            line = SearchLine(
                action_index=idx,
                action_sig=sig,
                action_label=lbl,
                win_prob=self.value_net.evaluate_obs(obs),
                eval_score=1.0,
                samples_run=1,
                turn_plan_labels=[lbl],
                turn_plan_sigs=[sig],
            )
            return SearchResult(
                best_index=idx,
                best_line=line,
                top_lines=[line],
                opponent_counterplay=[],
                samples_run=1,
                elapsed_ms=0.5,
                fast_path=True,
            )

        # Immediate lethal attack fast path
        self_obs = obs.get("self") or {}
        opp_obs = obs.get("opponent") or {}
        self_prizes = int(self_obs.get("prize_count", 6))
        opp_active = (opp_obs.get("active") or [None])[0]
        if opp_active is not None:
            opp_hp = int(opp_active.get("hp", 999))
            opp_name = str(opp_active.get("name", ""))
            opp_prz = 3 if (opp_name.startswith("Mega ") and opp_name.endswith(" ex")) else (2 if opp_name.endswith(" ex") else 1)
            if opp_prz >= self_prizes:
                for idx, act in enumerate(avail):
                    if type(act).__name__ == "AttackAction":
                        dmg, _spread, _ename = estimate_action_attack_damage(act, obs)
                        if dmg >= opp_hp and dmg > 0:
                            sig = action_signature(act)
                            lbl = _describe_action_simple(act)
                            line = SearchLine(
                                action_index=idx,
                                action_sig=sig,
                                action_label=lbl,
                                win_prob=0.999,
                                eval_score=100.0,
                                samples_run=1,
                                turn_plan_labels=[lbl],
                                turn_plan_sigs=[sig],
                                counterplay_summary="Immediate winning KO!",
                            )
                            return SearchResult(
                                best_index=idx,
                                best_line=line,
                                top_lines=[line],
                                opponent_counterplay=[],
                                samples_run=1,
                                elapsed_ms=0.5,
                                fast_path=True,
                            )
        return None

    def _dedup_ranked_actions(
        self,
        avail: list[Any],
        obs: dict[str, Any],
        gamestate: Any,
        limit: int,
    ) -> list[tuple[int, tuple[Any, ...], float]]:
        seen_sigs: set[tuple[Any, ...]] = set()
        scored: list[tuple[int, tuple[Any, ...], float]] = []
        for idx, act in enumerate(avail):
            sig = action_signature(act, gamestate)
            if sig in seen_sigs:
                continue
            seen_sigs.add(sig)
            prior = ActionPriorPolicy.score_action(act, obs, avail)
            scored.append((idx, sig, prior))
        scored.sort(key=lambda item: -item[2])
        return scored[:limit]

    def _select_diverse_root_candidates(
        self,
        avail: list[Any],
        obs: dict[str, Any],
        gamestate: Any,
        limit: int,
    ) -> list[tuple[int, tuple[Any, ...], float]]:
        seen_sigs: set[tuple[Any, ...]] = set()
        scored: list[tuple[int, tuple[Any, ...], float, str]] = []
        for idx, act in enumerate(avail):
            sig = action_signature(act, gamestate)
            if sig in seen_sigs:
                continue
            seen_sigs.add(sig)
            prior = ActionPriorPolicy.score_action(act, obs, avail)
            scored.append((idx, sig, prior, type(act).__name__))
        scored.sort(key=lambda item: -item[2])

        has_pos_attack = any(
            cls_n == "AttackAction" and prior > 0.0 for _i, _s, prior, cls_n in scored
        )
        chosen: list[tuple[int, tuple[Any, ...], float]] = []
        chosen_sigs: set[tuple[Any, ...]] = set()

        major_classes = (
            "AttackAction",
            "EvolvePokemonAction",
            "AttachEnergyAction",
            "UseSupporterAction",
            "UseItemAction",
            "UseAbilityAction",
            "RetreatAction",
            "PlayPokemonAction",
        )
        # Ensure best positive-prior candidate per major legal category is included
        for cls_target in major_classes:
            if len(chosen) >= limit:
                break
            for idx, sig, prior, cls_n in scored:
                if cls_n == cls_target and sig not in chosen_sigs and prior > 0.0:
                    chosen.append((idx, sig, prior))
                    chosen_sigs.add(sig)
                    break

        for idx, sig, prior, cls_n in scored:
            if len(chosen) >= limit:
                break
            if sig in chosen_sigs:
                continue
            if has_pos_attack and cls_n == "PassTurn":
                continue
            if prior <= -10.0 and len(chosen) >= 1:
                continue
            chosen.append((idx, sig, prior))
            chosen_sigs.add(sig)

        if not chosen and scored:
            chosen.append((scored[0][0], scored[0][1], scored[0][2]))

        chosen.sort(key=lambda item: -item[2])
        return chosen[:limit]

    def _evaluate_leaf(
        self,
        leaf_env,
        self_id: PlayerId,
        done: bool,
        winner: PlayerId | None,
    ) -> tuple[float, list[str]]:
        if not done and _sim_acting_player(leaf_env) == self_id:
            done, winner, _tail = _finish_self_turn_greedily(leaf_env, self_id)
        opp_events: list[str] = []
        if not done:
            done, winner, opp_events = _run_opponent_counter_turn(leaf_env, self_id)
        val_after_opp = self._eval_terminal_or_obs(leaf_env, self_id, done, winner)
        if not done and _sim_acting_player(leaf_env) == self_id:
            done_rev, win_rev, _rev_notes = _finish_self_turn_greedily(leaf_env, self_id, max_steps=10)
            val_after_rev = self._eval_terminal_or_obs(leaf_env, self_id, done_rev, win_rev)
            return 0.58 * val_after_opp + 0.42 * val_after_rev, opp_events
        return val_after_opp, opp_events

    def prior_fallback_result(
        self,
        obs: dict[str, Any],
        info: dict[str, Any],
        top_k: int = 3,
    ) -> SearchResult:
        """Pure obs + ActionPriorPolicy fallback when decklists are unavailable."""
        t_start = time.perf_counter()
        avail = info.get("raw_available_actions") or []
        fast = self._fast_path_check(obs, avail, info)
        if fast is not None:
            return fast

        base_wp = float(self.value_net.evaluate_obs(obs))
        cands = self._select_diverse_root_candidates(avail, obs, None, max(1, int(top_k)))
        lines: list[SearchLine] = []
        for idx, sig, prior in cands:
            lbl = _describe_action_simple(avail[idx])
            wp = max(0.01, min(0.99, base_wp + max(-0.12, min(0.12, prior / 2000.0))))
            eval_sc = round(wp + 2e-5 * prior, 5)
            lines.append(
                SearchLine(
                    action_index=idx,
                    action_sig=sig,
                    action_label=lbl,
                    win_prob=round(wp, 4),
                    eval_score=eval_sc,
                    samples_run=1,
                    turn_plan_labels=[lbl],
                    turn_plan_sigs=[sig],
                )
            )
        lines.sort(key=lambda ln: -ln.eval_score)
        best_line = lines[0]
        elapsed_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        return SearchResult(
            best_index=best_line.action_index,
            best_line=best_line,
            top_lines=lines[: max(1, int(top_k))],
            opponent_counterplay=[],
            samples_run=1,
            elapsed_ms=elapsed_ms,
            fast_path=True,
            reliability="PRIOR FALLBACK (missing decklist)",
        )

    def evaluate_action(
        self,
        obs: dict[str, Any],
        info: dict[str, Any],
        action_idx: int,
        self_deck_lines: list[str],
        opp_deck_lines: list[str],
        seed: int = 771,
    ) -> float | None:
        """Evaluate a specific legal action index across belief worlds with subchoice resolution."""
        avail = info.get("raw_available_actions") or []
        if (
            info.get("is_choosing_card")
            or action_idx < 0
            or action_idx >= len(avail)
            or not self_deck_lines
            or not opp_deck_lines
        ):
            return None

        viewer_is_p1 = str(obs.get("viewer", "player1")).lower() != "player2"
        self_id = PlayerId.PLAYER1 if viewer_is_p1 else PlayerId.PLAYER2
        chosen_sig = action_signature(avail[action_idx])

        t_start = time.perf_counter()
        soft_deadline = t_start + self.time_budget_seconds * 0.90
        vals: list[float] = []

        for det_i in range(self.max_determinizations):
            if det_i > 0 and time.perf_counter() >= soft_deadline:
                break
            base_env = None
            sim_env = None
            try:
                base_env = build_belief_world(
                    obs, self_deck_lines, opp_deck_lines, seed=seed + det_i * 997
                )
                sim_env = clone_sim_env(base_env, seed=seed + det_i * 997 + 13)
                sim_avail = list(sim_env.cur_available_actions)
                m_idx = match_action_index(chosen_sig, sim_avail, sim_env.gamestate)
                if m_idx is None:
                    continue
                chosen_act = sim_avail[m_idx]
                done, winner = _step_and_resolve_subchoices(
                    sim_env, chosen_act, self_id, max_subchoices=16
                )
                if not done and getattr(sim_env.gamestate, "is_choosing_card", False):
                    continue
                val, _evs = self._evaluate_leaf(sim_env, self_id, done, winner)
                vals.append(float(val))
            finally:
                if sim_env is not None:
                    close_sim_env(sim_env)
                if base_env is not None:
                    close_sim_env(base_env)

        if not vals:
            return None
        return round(sum(vals) / len(vals), 4)

    def search(
        self,
        obs: dict[str, Any],
        info: dict[str, Any],
        self_deck_lines: list[str],
        opp_deck_lines: list[str],
        seed: int = 42,
        top_k: int = 3,
    ) -> SearchResult:
        t_start = time.perf_counter()
        avail = info.get("raw_available_actions") or []
        fast = self._fast_path_check(obs, avail, info)
        if fast is not None:
            return fast

        viewer_is_p1 = str(obs.get("viewer", "player1")).lower() != "player2"
        self_id = PlayerId.PLAYER1 if viewer_is_p1 else PlayerId.PLAYER2

        fast_mode = self.time_budget_seconds <= 0.85
        root_limit = 6 if fast_mode else 8
        eff_depth = 1 if fast_mode else min(self.max_beam_depth, 2)
        eff_branch = min(self.branch_factor, 3)

        soft_deadline = t_start + self.time_budget_seconds * 0.90

        # Collect diverse root candidates (guaranteed Attack/Energy/Evolve/Trainer/Retreat coverage)
        root_cands = self._select_diverse_root_candidates(avail, obs, None, root_limit)
        root_idx_by_sig: dict[tuple[Any, ...], int] = {}
        root_label_by_sig: dict[tuple[Any, ...], str] = {}
        root_prior_by_sig: dict[tuple[Any, ...], float] = {}
        for idx, sig, prior in root_cands:
            root_idx_by_sig[sig] = idx
            root_label_by_sig[sig] = _describe_action_simple(avail[idx])
            root_prior_by_sig[sig] = prior

        scores_by_sig: dict[tuple[Any, ...], list[float]] = defaultdict(list)
        best_plan_by_sig: dict[tuple[Any, ...], tuple[float, list[str], list[tuple[Any, ...]], list[tuple[Any, ...]], list[tuple[str, tuple[Any, ...]]]]] = {}
        opp_threat_counts: dict[str, int] = defaultdict(int)
        samples_run = 0

        for det_i in range(self.max_determinizations):
            if det_i > 0 and time.perf_counter() >= soft_deadline:
                break

            base_env = None
            round_scores: dict[tuple[Any, ...], float] = {}
            round_plans: dict[tuple[Any, ...], tuple[float, list[str], list[tuple[Any, ...]], list[tuple[Any, ...]], list[tuple[str, tuple[Any, ...]]]]] = {}
            round_opp_evs: set[str] = set()
            round_aborted = False
            try:
                base_env = build_belief_world(obs, self_deck_lines, opp_deck_lines, seed=seed + det_i * 997)
                sim_avail = list(base_env.cur_available_actions)
                if not sim_avail:
                    continue

                for _cand_pos, (_r_idx, r_sig, _r_prior) in enumerate(root_cands):
                    # NEVER abort det_i == 0 mid-root so ZERO root lines remain unsampled
                    if det_i > 0 and time.perf_counter() >= soft_deadline:
                        round_aborted = True
                        break
                    sim_match = match_action_index(r_sig, sim_avail, base_env.gamestate)
                    if sim_match is None:
                        continue

                    best_val = -1.0
                    best_labels: list[str] = [root_label_by_sig[r_sig]]
                    best_sigs: list[tuple[Any, ...]] = [r_sig]
                    best_posts: list[tuple[Any, ...]] = []
                    best_choices: list[tuple[str, tuple[Any, ...]]] = []
                    best_opp_evs: list[str] = []

                    # CRN replay on det_i >= 1 when a multi-step plan exists
                    known_plan = best_plan_by_sig.get(r_sig)
                    if det_i >= 1 and known_plan is not None and len(known_plan[2]) > 1:
                        replay_clone = None
                        try:
                            replay_clone = clone_sim_env(base_env, seed=seed + det_i * 997 + 13)
                            rep_lbls: list[str] = []
                            rep_sigs: list[tuple[Any, ...]] = []
                            rep_posts: list[tuple[Any, ...]] = []
                            rep_choices: list[tuple[str, tuple[Any, ...]]] = []
                            done, winner = False, None
                            for step_sig in known_plan[2]:
                                if done or _sim_acting_player(replay_clone) != self_id:
                                    break
                                cur_av = replay_clone.cur_available_actions
                                m_i = match_action_index(step_sig, cur_av, replay_clone.gamestate)
                                if m_i is None:
                                    break
                                step_act = cur_av[m_i]
                                is_rand = _is_draw_or_random_action(step_act)
                                done, winner = _step_and_resolve_subchoices(
                                    replay_clone, step_act, self_id, choice_cache=rep_choices
                                )
                                rep_lbls.append(_describe_action_simple(step_act))
                                rep_sigs.append(step_sig)
                                if not done and _sim_acting_player(replay_clone) == self_id:
                                    rep_posts.append(plan_state_key(_obs_for_sim(replay_clone, self_id)))
                                if is_rand:
                                    break
                            val, opp_evs = self._evaluate_leaf(replay_clone, self_id, done, winner)
                            best_val = val
                            best_labels = rep_lbls or best_labels
                            best_sigs = rep_sigs or best_sigs
                            best_posts = rep_posts
                            best_choices = rep_choices
                            best_opp_evs = opp_evs
                        finally:
                            if replay_clone is not None:
                                close_sim_env(replay_clone)
                    else:
                        # Clean 1-step rollout completion across ALL root_cands (zero unsampled lines on det_i == 0!)
                        root_clone = None
                        try:
                            root_clone = clone_sim_env(base_env, seed=seed + det_i * 997 + 13)
                            c_avail = root_clone.cur_available_actions
                            c_idx = match_action_index(r_sig, c_avail, root_clone.gamestate)
                            if c_idx is None:
                                close_sim_env(root_clone)
                                root_clone = None
                                continue
                            chosen_act = c_avail[c_idx]
                            is_rand = _is_draw_or_random_action(chosen_act)
                            local_choices: list[tuple[str, tuple[Any, ...]]] = []
                            done, winner = _step_and_resolve_subchoices(
                                root_clone, chosen_act, self_id, choice_cache=local_choices
                            )
                            post_sigs: list[tuple[Any, ...]] = []
                            if not done and _sim_acting_player(root_clone) == self_id:
                                post_sigs.append(plan_state_key(_obs_for_sim(root_clone, self_id)))

                            # Always ground root line via immediate 1-step greedy completion + opponent counter-turn first
                            rollout_clone = clone_sim_env(root_clone, seed=seed + det_i * 997 + 29) if (eff_depth > 1 and not done and _sim_acting_player(root_clone) == self_id and not is_rand) else None
                            if rollout_clone is not None:
                                try:
                                    val, opp_evs = self._evaluate_leaf(rollout_clone, self_id, done, winner)
                                finally:
                                    close_sim_env(rollout_clone)
                            else:
                                val, opp_evs = self._evaluate_leaf(root_clone, self_id, done, winner)
                                close_sim_env(root_clone)
                                root_clone = None

                            best_val = val
                            best_posts = post_sigs
                            best_choices = local_choices
                            best_opp_evs = opp_evs

                            if root_clone is not None:
                                # Optional depth-2 refinement on non-random, non-fast budget when time remains
                                try:
                                    if time.perf_counter() < soft_deadline:
                                        b_avail = list(root_clone.cur_available_actions)
                                        if b_avail:
                                            b_obs = _obs_for_sim(root_clone, self_id)
                                            cands = self._dedup_ranked_actions(
                                                b_avail, b_obs, root_clone.gamestate, min(2, eff_branch)
                                            )
                                            for c_i, c_sig, _c_prior in cands:
                                                if time.perf_counter() >= soft_deadline:
                                                    break
                                                child = None
                                                try:
                                                    child = clone_sim_env(root_clone, seed=seed + det_i * 313 + c_i)
                                                    ch_avail = child.cur_available_actions
                                                    ch_match = match_action_index(c_sig, ch_avail, child.gamestate)
                                                    if ch_match is None:
                                                        continue
                                                    ch_act = ch_avail[ch_match]
                                                    ch_choices = list(local_choices)
                                                    ch_done, ch_winner = _step_and_resolve_subchoices(
                                                        child, ch_act, self_id, choice_cache=ch_choices
                                                    )
                                                    ch_lbls = [root_label_by_sig[r_sig], _describe_action_simple(ch_act)]
                                                    ch_sigs = [r_sig, c_sig]
                                                    ch_posts = list(post_sigs)
                                                    if not ch_done and _sim_acting_player(child) == self_id:
                                                        ch_posts.append(plan_state_key(_obs_for_sim(child, self_id)))
                                                    c_val, c_opp = self._evaluate_leaf(child, self_id, ch_done, ch_winner)
                                                    if c_val > best_val:
                                                        best_val, best_labels, best_sigs, best_posts, best_choices, best_opp_evs = (
                                                            c_val, ch_lbls, ch_sigs, ch_posts, ch_choices, c_opp
                                                        )
                                                finally:
                                                    if child is not None:
                                                        close_sim_env(child)
                                finally:
                                    close_sim_env(root_clone)
                                    root_clone = None
                        finally:
                            if root_clone is not None:
                                close_sim_env(root_clone)

                    if best_val >= 0.0:
                        round_scores[r_sig] = best_val
                        round_opp_evs.update(best_opp_evs[:2])
                        round_plans[r_sig] = (
                            best_val,
                            best_labels,
                            best_sigs,
                            best_posts,
                            best_choices,
                        )

                if not round_aborted and round_scores:
                    for r_sig, val in round_scores.items():
                        scores_by_sig[r_sig].append(val)
                        prev_best = best_plan_by_sig.get(r_sig)
                        cand_plan = round_plans[r_sig]
                        if prev_best is None or cand_plan[0] > prev_best[0]:
                            best_plan_by_sig[r_sig] = cand_plan
                    for oe in round_opp_evs:
                        opp_threat_counts[oe] += 1
                    samples_run += 1
            finally:
                if base_env is not None:
                    close_sim_env(base_env)

        # Aggregate lines cleanly; simulated lines strictly rank above any unsampled candidate
        lines: list[SearchLine] = []
        for idx, sig, prior in root_cands:
            vals = scores_by_sig.get(sig)
            if vals:
                avg_wp = float(sum(vals) / len(vals))
                plan_info = best_plan_by_sig.get(sig)
                plan_lbls = plan_info[1] if plan_info else [root_label_by_sig[sig]]
                plan_sigs = plan_info[2] if plan_info else [sig]
                post_sigs = plan_info[3] if plan_info else []
                choices = plan_info[4] if plan_info else []
                # Tiny tie-breaker only (max ~0.007), never overrides real search win_prob deltas
                eval_sc = avg_wp + 2e-5 * prior
                cnt = len(vals)
            else:
                avg_wp = self.value_net.evaluate_obs(obs)
                plan_lbls = [root_label_by_sig[sig]]
                plan_sigs = [sig]
                post_sigs = []
                choices = []
                eval_sc = -1.0 + 1e-5 * prior
                cnt = 0

            lines.append(
                SearchLine(
                    action_index=idx,
                    action_sig=sig,
                    action_label=root_label_by_sig[sig],
                    win_prob=round(avg_wp, 4),
                    eval_score=round(eval_sc, 5),
                    samples_run=cnt,
                    turn_plan_labels=plan_lbls,
                    turn_plan_sigs=plan_sigs,
                    expected_post_sigs=post_sigs,
                    choice_cache=choices,
                )
            )

        lines.sort(key=lambda ln: -ln.eval_score)
        best_line = lines[0]

        counterplay: list[dict[str, Any]] = []
        for ev_label, count in sorted(opp_threat_counts.items(), key=lambda x: -x[1])[:4]:
            counterplay.append(
                {
                    "action": ev_label,
                    "frequency_pct": round(100.0 * count / max(1, samples_run), 1),
                    "description": f"Opponent counter-turn simulation played {ev_label}.",
                }
            )
        if counterplay:
            best_line.counterplay_summary = f"Top opponent reply: {counterplay[0]['action']}"

        elapsed_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        return SearchResult(
            best_index=best_line.action_index,
            best_line=best_line,
            top_lines=lines[: max(1, top_k)],
            opponent_counterplay=counterplay,
            samples_run=samples_run,
            elapsed_ms=elapsed_ms,
            fast_path=False,
        )
