from __future__ import annotations

import random
import time
from dataclasses import dataclass

from src.ai.evaluator import ValueWeights, score_features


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
        # Sample hidden opponent hand/outs variance legally (no peeking at true hand)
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
