from __future__ import annotations

import argparse
import multiprocessing
import sys
from pathlib import Path
from typing import Sequence

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ai.benchmark_matrix import (
    BENCHMARKS_DIR,
    CORE_FOCUS_DECKS,
    MAX_WORKERS,
    VALID_AI_LEVELS,
    VALID_FOCUS_MODES,
    BenchmarkCorruptError,
    BenchmarkValidationError,
    play_single_game,
    run_benchmark_matrix,
)
from src.engine_adapter.match_adapter import PLAYABLE_DECKS, resolve_deck_key_from_name


def _parse_csv_arg(raw: str | None) -> list[str] | None:
    if not raw:
        return None
    items = [part.strip() for part in raw.split(",") if part.strip()]
    return items or None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Stage 5A Matchup Matrix Benchmark Runner (21-deck masked self-play).",
    )
    parser.add_argument(
        "--focus",
        "--mode",
        dest="focus",
        choices=VALID_FOCUS_MODES,
        default="full",
        help="Matchup scope: full (231 pairs), core (60 Core-3 pairs), or custom (--decks/--opponents).",
    )
    parser.add_argument(
        "--decks",
        type=str,
        default=None,
        help="Comma-separated deck keys or names for custom focus.",
    )
    parser.add_argument(
        "--opponents",
        type=str,
        default=None,
        help="Optional comma-separated opponent deck keys or names for custom focus.",
    )
    parser.add_argument(
        "--games-per-pairing",
        "--games",
        dest="games_per_pairing",
        type=int,
        default=4,
        help="Games per canonical pairing (default: 4; even numbers balance P1/P2 seats).",
    )
    parser.add_argument(
        "--seed",
        "--base-seed",
        dest="base_seed",
        type=int,
        default=2028,
        help="Base seed for deterministic BLAKE2b per-game seeding (default: 2028).",
    )
    parser.add_argument(
        "--ai-level",
        choices=VALID_AI_LEVELS,
        default="strong",
        help="Agent tier for Deck A (or both seats if --opp-ai-level omitted; default: strong).",
    )
    parser.add_argument(
        "--opp-ai-level",
        choices=VALID_AI_LEVELS,
        default=None,
        help="Optional opponent AI tier (defaults to --ai-level).",
    )
    parser.add_argument(
        "--p1-ai",
        choices=VALID_AI_LEVELS,
        default=None,
        help="Repro mode only: explicit Player 1 AI tier override.",
    )
    parser.add_argument(
        "--p2-ai",
        choices=VALID_AI_LEVELS,
        default=None,
        help="Repro mode only: explicit Player 2 AI tier override.",
    )
    parser.add_argument(
        "--move-budget",
        type=float,
        default=0.5,
        help="Per-move search budget in seconds when using 'master' AI (0.05..20.0, default: 0.5).",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=1200,
        help="Maximum steps per game before classifying as step_cap (default: 1200).",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help=f"Worker processes (1..{MAX_WORKERS}, default: 1).",
    )
    parser.add_argument(
        "--run-id",
        type=str,
        default=None,
        help="Explicit run_id directory name (validated strictly).",
    )
    parser.add_argument(
        "--resume",
        type=str,
        default=None,
        help="Resume an existing run_id or 'latest' from checkpoint.json.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help=f"Output benchmarks root directory (default: {BENCHMARKS_DIR}).",
    )
    parser.add_argument(
        "--list-decks",
        action="store_true",
        help="Print all 21 playable deck keys (marking Core-3 Worlds Focus) and exit.",
    )
    parser.add_argument(
        "--repro-p1",
        type=str,
        default=None,
        help="Reproduce a single game with this exact Player 1 deck key/name.",
    )
    parser.add_argument(
        "--repro-p2",
        type=str,
        default=None,
        help="Reproduce a single game with this exact Player 2 deck key/name.",
    )
    parser.add_argument(
        "--repro-seed",
        type=int,
        default=None,
        help="Exact game seed to reproduce with --repro-p1 and --repro-p2.",
    )
    return parser


def _print_decks() -> int:
    print("Playable Decks (21):")
    for idx, (key, meta) in enumerate(PLAYABLE_DECKS.items(), start=1):
        core_mark = " [CORE-3]" if key in CORE_FOCUS_DECKS else ""
        print(f"  {idx:2d}. {key:<34} {meta['label']}{core_mark}")
    return 0


def _run_repro(args: argparse.Namespace) -> int:
    if not args.repro_p1 or not args.repro_p2 or args.repro_seed is None:
        print(
            "Error: --repro-p1, --repro-p2, and --repro-seed must all be provided together.",
            file=sys.stderr,
        )
        return 2
    try:
        p1_key = resolve_deck_key_from_name(args.repro_p1, fallback=None)
        p2_key = resolve_deck_key_from_name(args.repro_p2, fallback=None)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    try:
        res = play_single_game(
            p1_key,
            p2_key,
            game_index=0,
            base_seed=args.base_seed,
            ai_level=args.ai_level,
            opp_ai_level=args.opp_ai_level,
            move_budget=args.move_budget,
            max_steps=args.max_steps,
            explicit_seed=args.repro_seed,
            force_seat_order=(p1_key, p2_key),
            p1_ai=args.p1_ai,
            p2_ai=args.p2_ai,
        )
    except BenchmarkValidationError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(
        f"=== Repro Game Result (seed={res['seed']}, p1_ai={res['p1_ai']}, "
        f"p2_ai={res['p2_ai']}, budget={res['move_budget']}s, max_steps={args.max_steps}) ==="
    )
    print(f"P1: {res['seat_p1']} vs P2: {res['seat_p2']}")
    print(
        f"Outcome: {res['outcome']} | Winner: {res['winner_deck']} (seat={res['seat_winner']}) | "
        f"Steps: {res['steps']} | Turns: {res['turns']} | Elapsed: {res['elapsed_seconds']}s"
    )
    if res.get("crash_kind"):
        print(f"Crash Kind: {res['crash_kind']}")
    if res.get("error_message"):
        print(f"Error: {res['error_message']}")
    if res.get("last_actions"):
        print("Last Actions:")
        for act in res["last_actions"]:
            print(f"  - {act}")
    if res.get("traceback_tail"):
        print("Traceback Tail:")
        print(res["traceback_tail"])
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list_decks:
        return _print_decks()

    if args.repro_p1 is not None or args.repro_p2 is not None or args.repro_seed is not None:
        return _run_repro(args)

    decks = _parse_csv_arg(args.decks)
    opponents = _parse_csv_arg(args.opponents)
    focus = args.focus
    if (decks or opponents) and focus != "custom" and args.resume is None:
        focus = "custom"

    def _on_progress(info: dict) -> None:
        p = info["pairing"]
        done_n = info["completed_pairings"]
        tot_n = info["total_pairings"]
        print(
            f"[{done_n}/{tot_n}] {info['pair_key']}: "
            f"A={p['a_wins']} B={p['b_wins']} D={p['engine_draws']} "
            f"Cap={p['step_caps']} Crash={p['crashes']} ({p['games']}g)"
        )

    try:
        summary = run_benchmark_matrix(
            focus=focus,
            decks=decks,
            opponents=opponents,
            games_per_pairing=args.games_per_pairing,
            ai_level=args.ai_level,
            opp_ai_level=args.opp_ai_level,
            move_budget=args.move_budget,
            base_seed=args.base_seed,
            max_steps=args.max_steps,
            workers=args.workers,
            run_id=args.run_id,
            resume=args.resume,
            benchmarks_dir=args.out_dir,
            progress_cb=_on_progress,
        )
    except (BenchmarkValidationError, BenchmarkCorruptError, FileNotFoundError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    totals = summary["totals"]
    out_base = args.out_dir if args.out_dir is not None else BENCHMARKS_DIR
    run_dir = out_base / summary["run_id"]
    print("")
    print(f"Run complete: {summary['run_id']}")
    print(
        f"Games: {totals['games']} | Decided: {totals['decided_games']} | "
        f"Draws: {totals['engine_draws']} | Caps: {totals['step_caps']} | Crashes: {totals['crashes']}"
    )
    print(f"Artifacts: {run_dir}")
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
