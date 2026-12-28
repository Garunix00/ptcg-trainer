from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class ValueWeights:
    version: str = "v0_heuristic"
    w_prize_diff: float = 1.60          # (opp_prizes_left - your_prizes_left)
    w_mega_lethal_risk: float = -2.20   # 3-prize Mega exposed when opp needs <= 3 prizes
    w_low_hp_bench_risk: float = -0.65  # benched Pokemon vulnerable to Phantom Dive spread
    w_active_hp_ratio: float = 0.55     # your active remaining HP / max HP
    w_opp_active_hp_ratio: float = -0.45
    w_gust_threat: float = -0.75        # estimated Boss/gust probability
    w_board_advantage: float = 0.25     # (your_board_count - opp_board_count)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "ValueWeights":
        return cls(**json.loads(path.read_text(encoding="utf-8")))


def score_features(features: dict[str, float], w: ValueWeights) -> float:
    return (
        w.w_prize_diff * features.get("prize_diff", 0.0)
        + w.w_mega_lethal_risk * features.get("mega_lethal_risk", 0.0)
        + w.w_low_hp_bench_risk * features.get("low_hp_bench_risk", 0.0)
        + w.w_active_hp_ratio * features.get("active_hp_ratio", 0.5)
        + w.w_opp_active_hp_ratio * features.get("opp_active_hp_ratio", 0.5)
        + w.w_gust_threat * features.get("gust_threat", 0.0)
        + w.w_board_advantage * features.get("board_advantage", 0.0)
    )
