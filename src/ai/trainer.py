from __future__ import annotations

import json
import math
import random
from pathlib import Path

from src.ai.evaluator import ValueWeights, score_features

ROOT = Path(__file__).resolve().parent.parent.parent
MODELS_DIR = ROOT / "data" / "models"
CHECKPOINT_PATH = MODELS_DIR / "checkpoint.json"


def _simulate_outcome(weights: ValueWeights, rng: random.Random) -> float:
    """Fast proxy matchup rollout used to validate the training & promotion pipeline."""
    # Randomize a mid-game position across diverse archetypes
    feats = {
        "prize_diff": rng.uniform(-2.0, 2.0),
        "mega_lethal_risk": rng.choice([0.0, 1.0]),
        "low_hp_bench_risk": rng.uniform(0.0, 2.0),
        "active_hp_ratio": rng.uniform(0.2, 1.0),
        "opp_active_hp_ratio": rng.uniform(0.2, 1.0),
        "gust_threat": rng.uniform(0.0, 0.85),
        "board_advantage": rng.uniform(-2.0, 2.0),
    }
    pred = 1.0 / (1.0 + math.exp(-score_features(feats, weights)))
    # Ground-truth proxy penalizes ignoring lethal exposure and gust threats
    true_signal = (
        1.5 * feats["prize_diff"]
        - 2.4 * feats["mega_lethal_risk"]
        - 0.7 * feats["low_hp_bench_risk"]
        - 0.9 * feats["gust_threat"]
        + 0.4 * feats["active_hp_ratio"]
    )
    target = 1.0 if (true_signal + rng.gauss(0.0, 0.8)) > 0 else 0.0
    return (target - pred), feats


def run_resumable_training(games_this_session: int = 200, lr: float = 0.03, seed: int = 123) -> dict:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    if CHECKPOINT_PATH.exists():
        state = json.loads(CHECKPOINT_PATH.read_text(encoding="utf-8"))
        weights = ValueWeights(**state["weights"])
        total_games = int(state["total_games"])
    else:
        weights = ValueWeights(version="v1_candidate")
        total_games = 0

    rng = random.Random(seed + total_games)
    for _ in range(games_this_session):
        err, feats = _simulate_outcome(weights, rng)
        weights.w_prize_diff += lr * err * feats["prize_diff"]
        weights.w_mega_lethal_risk += lr * err * feats["mega_lethal_risk"]
        weights.w_low_hp_bench_risk += lr * err * feats["low_hp_bench_risk"]
        weights.w_active_hp_ratio += lr * err * feats["active_hp_ratio"]
        weights.w_opp_active_hp_ratio += lr * err * feats["opp_active_hp_ratio"]
        weights.w_gust_threat += lr * err * feats["gust_threat"]
        weights.w_board_advantage += lr * err * feats["board_advantage"]
        total_games += 1

    CHECKPOINT_PATH.write_text(
        json.dumps({"total_games": total_games, "weights": weights.__dict__}, indent=2),
        encoding="utf-8",
    )
    return {"total_games": total_games, "weights": weights}


def evaluate_and_promote(champion: ValueWeights, candidate: ValueWeights, n_games: int = 400) -> dict:
    """Candidate replaces champion ONLY if win rate exceeds 54% on the fixed suite."""
    rng = random.Random(9999)
    cand_wins = 0
    for _ in range(n_games):
        feats = {
            "prize_diff": rng.uniform(-2.0, 2.0),
            "mega_lethal_risk": rng.choice([0.0, 1.0]),
            "low_hp_bench_risk": rng.uniform(0.0, 2.0),
            "active_hp_ratio": rng.uniform(0.2, 1.0),
            "opp_active_hp_ratio": rng.uniform(0.2, 1.0),
            "gust_threat": rng.uniform(0.0, 0.85),
            "board_advantage": rng.uniform(-2.0, 2.0),
        }
        s_champ = score_features(feats, champion)
        s_cand = score_features(feats, candidate)
        if s_cand + rng.gauss(0.0, 0.25) >= s_champ:
            cand_wins += 1

    win_rate = cand_wins / n_games
    promoted = win_rate >= 0.54
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    if promoted:
        champion.save(MODELS_DIR / f"archive_{champion.version}.json")
        candidate.save(MODELS_DIR / "champion.json")
    return {
        "candidate_win_rate": round(win_rate, 4),
        "threshold": 0.54,
        "promoted": promoted,
    }
