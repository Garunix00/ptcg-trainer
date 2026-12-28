import math
import sys
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ai.baseline_agent import BaselineAgent
from src.coach.live_coach import analyze_live_position
from src.coach.threat_estimator import hypergeom_all_in_zone, hypergeom_at_least_one
from src.engine_adapter.match_adapter import (
    BestOfThreeMatch,
    EngineSession,
    load_config_deck_lines,
)
from ptcg.core.enums import PlayerId


def test_hypergeometric_math_exactness() -> None:
    # 10 unseen cards, 1 target, draw 1 -> 10%
    assert abs(hypergeom_at_least_one(10, 1, 1) - 0.1) < 1e-9
    # 50 unseen cards, 4 copies, draw 7 -> exact 1 - C(46,7)/C(50,7) = 0.4641337386...
    p_open = hypergeom_at_least_one(50, 4, 7)
    expected_open = 1.0 - (math.comb(46, 7) / math.comb(50, 7))
    assert abs(p_open - expected_open) < 1e-12
    # All 2 copies prized out of 60 cards in 6 prizes -> C(6,2)/C(60,2) = 15/1770
    assert abs(hypergeom_all_in_zone(60, 2, 6) - (15 / 1770)) < 1e-9


def test_engine_session_masked_obs_coaching_undo_and_replay_roundtrip() -> None:
    d_luc, _ = load_config_deck_lines("mega_lucario_hariyama_las_vegas")
    d_pult, _ = load_config_deck_lines("dragapult_ex_las_vegas")

    # Regular mode blocks undo
    reg = EngineSession(d_luc, d_pult, seed=77, mode="regular")
    reg.step_index(0, elapsed_seconds=10)
    with pytest.raises(PermissionError):
        reg.undo_last()

    # Coaching mode allows exact deterministic undo + replay export/load
    coach = EngineSession(d_luc, d_pult, seed=77, mode="coaching")
    obs_p1 = coach.observe(PlayerId.PLAYER1)
    assert obs_p1["opponent"]["hand"] is None  # Strictly masked!
    assert isinstance(obs_p1["self"]["hand"], list)

    # Complete both players' initial Active choices, then take 3 more actions
    coach.step_index(0, elapsed_seconds=5)
    coach.step_index(0, elapsed_seconds=5)
    snap_before = coach.observe(PlayerId.PLAYER1)

    coach.step_index(0, elapsed_seconds=12)
    coach.step_index(0, elapsed_seconds=8)
    assert len(coach.history) == 4

    coach.undo_last(steps=2)
    assert len(coach.history) == 2
    snap_after = coach.observe(PlayerId.PLAYER1)
    assert snap_after == snap_before

    # Replay export/load restores exact identical state
    payload = coach.export_replay()
    reloaded = EngineSession.load_replay(payload)
    assert reloaded.observe(PlayerId.PLAYER1) == snap_after
    assert reloaded.clock.p1_spent_seconds == coach.clock.p1_spent_seconds


def test_live_coach_analyzes_real_masked_obs_and_respects_hide_odds() -> None:
    d_luc, c_luc = load_config_deck_lines("mega_lucario_hariyama_las_vegas")
    d_pult, c_pult = load_config_deck_lines("dragapult_ex_las_vegas")

    session = EngineSession(d_luc, d_pult, seed=55, mode="coaching")
    # Pick initial actives
    session.step_index(0)
    session.step_index(0)
    obs = session.observe(PlayerId.PLAYER1)

    snap_visible = analyze_live_position(
        obs, your_deck_counts=c_luc, opp_deck_counts=c_pult, opp_archetype="Dragapult ex", hide_odds=False
    )
    assert snap_visible["your_easiest_map"]
    assert snap_visible["opponent_easiest_map"]
    assert "EXACT HYPERGEOMETRIC" in snap_visible["threat_reliability"]
    assert "win_prob_pct" in snap_visible
    assert "draw_and_prize_odds" in snap_visible

    snap_hidden = analyze_live_position(
        obs, your_deck_counts=c_luc, opp_deck_counts=c_pult, opp_archetype="Dragapult ex", hide_odds=True
    )
    assert snap_hidden.get("odds_hidden") is True
    assert "win_prob_pct" not in snap_hidden


def test_strong_baseline_ai_beats_random_and_bo3_match_runs() -> None:
    d_luc, _ = load_config_deck_lines("mega_lucario_hariyama_las_vegas")
    d_pult, _ = load_config_deck_lines("dragapult_ex_las_vegas")

    strong_wins = 0
    for g in range(20):
        # Alternate which deck the Strong AI pilots (10 as Mega Lucario, 10 as Dragapult)
        d1, d2 = (d_luc, d_pult) if g < 10 else (d_pult, d_luc)
        a_strong = BaselineAgent(level="strong", seed=100 + g)
        a_rand = BaselineAgent(level="random", seed=200 + g)
        s = EngineSession(d1, d2, seed=300 + g, mode="regular")
        steps = 0
        while not s.done and steps < 1000:
            actor = s.acting_player
            agent = a_strong if actor == PlayerId.PLAYER1 else a_rand
            idx = agent.select_action_index(s.observe(actor), s.last_info)
            s.step_index(idx)
            steps += 1
        if s.winner == PlayerId.PLAYER1:
            strong_wins += 1
    assert strong_wins >= 15, f"Expected strong AI to dominate random (>=15/20), got {strong_wins}/20"

    # Bo3 match wrapper sanity check
    bo3 = BestOfThreeMatch(d_luc, d_pult, base_seed=500, mode="regular")
    g1 = bo3.start_next_game()
    assert bo3.game_number == 1
    g1.winner = PlayerId.PLAYER1
    bo3.record_game_result(g1)
    assert bo3.p1_wins == 1 and not bo3.is_match_over
