from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import sys
from pathlib import Path

for _env_var in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
):
    os.environ.setdefault(_env_var, "1")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ai.evaluator import MODELS_DIR
from src.ai.trainer import (
    eval_vs_baseline,
    list_models_v5b,
    rollback_champion,
    run_stage5b_training_loop,
)

PRESETS = {
    "quick": {
        "iterations": 2,
        "games_per_iter": 6,
        "eval_games": 4,
        "workers": 1,
        "fast_rollout_only": True,
    },
    "overnight": {
        "iterations": 16,
        "games_per_iter": 24,
        "eval_games": 16,
        "workers": 2,
        "fast_rollout_only": False,
    },
}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Stage 5B Master AI self-play trainer & evaluator")
    p.add_argument("--preset", choices=("quick", "overnight"), default="quick")
    p.add_argument("--hours", type=float, default=None, help="Wall-clock time budget in hours")
    p.add_argument("--iterations", type=int, default=None)
    p.add_argument("--games-per-iter", type=int, default=None)
    p.add_argument("--eval-games", type=int, default=None)
    p.add_argument("--workers", type=int, default=None, help="1..2 worker processes")
    p.add_argument("--models-dir", type=Path, default=MODELS_DIR)
    p.add_argument("--seed", type=int, default=2027)
    p.add_argument("--fresh", action="store_true", help="Reset trajectory/trainer state")
    p.add_argument("--list-models", action="store_true")
    p.add_argument("--rollback", action="store_true")
    p.add_argument("--eval-vs-baseline", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    models_dir = Path(args.models_dir)

    if args.list_models:
        print(json.dumps(list_models_v5b(models_dir), indent=2))
        return 0

    if args.rollback:
        res = rollback_champion(models_dir)
        print(json.dumps({"rolled_back": True, "champion": res}, indent=2))
        return 0

    if args.eval_vs_baseline:
        n = args.eval_games if args.eval_games is not None else 8
        w = max(1, min(2, args.workers if args.workers is not None else 1))
        res = eval_vs_baseline(models_dir=models_dir, n_games=n, seed=args.seed, workers=w)
        print(json.dumps(res, indent=2))
        return 0

    cfg = dict(PRESETS[args.preset])
    if args.iterations is not None:
        cfg["iterations"] = args.iterations
    if args.games_per_iter is not None:
        cfg["games_per_iter"] = args.games_per_iter
    if args.eval_games is not None:
        cfg["eval_games"] = args.eval_games
    if args.workers is not None:
        cfg["workers"] = max(1, min(2, args.workers))

    summary = run_stage5b_training_loop(
        models_dir=models_dir,
        iterations=int(cfg["iterations"]),
        games_per_iter=int(cfg["games_per_iter"]),
        eval_games=int(cfg["eval_games"]),
        workers=int(cfg["workers"]),
        hours_budget=args.hours,
        fresh=bool(args.fresh),
        seed=int(args.seed),
        fast_rollout_only=bool(cfg["fast_rollout_only"]),
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
