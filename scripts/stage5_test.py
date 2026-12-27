import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ai.evaluator import ValueWeights
from src.ai.search import CandidateAction, select_best_action
from src.ai.trainer import evaluate_and_promote, run_resumable_training

def main() -> None:
    print("=== 1. HIDDEN-INFORMATION SEARCH TEST (20s cap) ===")
    base = {
        "prize_diff": -1.0,
        "mega_lethal_risk": 1.0,
        "low_hp_bench_risk": 1.0,
        "active_hp_ratio": 0.8,
        "opp_active_hp_ratio": 0.65,
        "gust_threat": 0.44,
        "board_advantage": 0.0,
    }
    candidates = [
        CandidateAction("Attack greedily leaving Mega exposed", {"opp_active_hp_ratio": -0.4}),
        CandidateAction("Wally's Compassion + retreat behind single-prizer", {"mega_lethal_risk": -1.0, "active_hp_ratio": 0.2}),
    ]
    champ = ValueWeights(version="v0_heuristic")
    best, meta = select_best_action(base, candidates, champ, time_budget_seconds=5.0, max_determinizations=200)
    print(f"Chosen move: {best.name}")
    print(f"Search info: {meta}")

    print("\n=== 2. RESUMABLE TRAINING TEST ===")
    res = run_resumable_training(games_this_session=200)
    print(f"Total games checkpointed: {res['total_games']}")

    print("\n=== 3. BENCHMARK PROMOTION GATE ===")
    promo = evaluate_and_promote(champ, res["weights"], n_games=400)
    print(f"Promotion result: {promo}")

if __name__ == "__main__":
    main()
