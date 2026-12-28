from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ai.baseline_agent import BaselineAgent
from src.engine_adapter.match_adapter import EngineSession, load_config_deck_lines
from ptcg.core.enums import PlayerId


def run_matchup(
    d1_lines: list[str],
    d2_lines: list[str],
    p1_level: str,
    p2_level: str,
    n_games: int,
    seed_offset: int,
    max_steps: int = 1200,
) -> dict:
    p1_wins = 0
    p2_wins = 0
    capped = 0
    total_steps = 0
    t0 = time.perf_counter()

    for g in range(n_games):
        seed = seed_offset + g
        a1 = BaselineAgent(level=p1_level, seed=seed * 3 + 1)
        a2 = BaselineAgent(level=p2_level, seed=seed * 3 + 2)
        session = EngineSession(d1_lines, d2_lines, seed=seed, mode="regular")
        steps = 0
        while not session.done and steps < max_steps:
            actor = session.acting_player
            obs = session.observe(actor)
            agent = a1 if actor == PlayerId.PLAYER1 else a2
            idx = agent.select_action_index(obs, session.last_info)
            session.step_index(idx)
            steps += 1
        total_steps += steps
        if session.winner == PlayerId.PLAYER1:
            p1_wins += 1
        elif session.winner == PlayerId.PLAYER2:
            p2_wins += 1
        else:
            capped += 1

    elapsed = time.perf_counter() - t0
    return {
        "n_games": n_games,
        "p1_wins": p1_wins,
        "p2_wins": p2_wins,
        "capped": capped,
        "gps": round(n_games / max(1e-6, elapsed), 2),
        "sps": round(total_steps / max(1e-6, elapsed), 1),
        "elapsed": round(elapsed, 2),
    }


def main() -> None:
    d_lucario, _ = load_config_deck_lines("mega_lucario_hariyama_las_vegas")
    d_pult, _ = load_config_deck_lines("dragapult_ex_las_vegas")

    proc = psutil.Process(os.getpid())
    ram_start = proc.memory_info().rss / (1024**2)

    print("=== Stage 2 Baseline AI Measured Benchmark (i3 CPU, Masked Legal Info Only) ===")

    r1 = run_matchup(d_lucario, d_pult, "strong", "random", n_games=50, seed_offset=10000)
    print(
        f"1. Strong Mega Lucario ex vs Random Dragapult ex ({r1['n_games']}g): "
        f"Strong={r1['p1_wins']} ({100*r1['p1_wins']/r1['n_games']:.1f}%) | "
        f"Random={r1['p2_wins']} | Cap={r1['capped']} | {r1['gps']} games/s ({r1['elapsed']}s)"
    )

    r2 = run_matchup(d_pult, d_lucario, "strong", "random", n_games=50, seed_offset=20000)
    print(
        f"2. Strong Dragapult ex vs Random Mega Lucario ex ({r2['n_games']}g): "
        f"Strong={r2['p1_wins']} ({100*r2['p1_wins']/r2['n_games']:.1f}%) | "
        f"Random={r2['p2_wins']} | Cap={r2['capped']} | {r2['gps']} games/s ({r2['elapsed']}s)"
    )

    r3 = run_matchup(d_lucario, d_pult, "strong", "strong", n_games=40, seed_offset=30000)
    print(
        f"3. Strong Mega Lucario ex vs Strong Dragapult ex ({r3['n_games']}g): "
        f"Lucario={r3['p1_wins']} ({100*r3['p1_wins']/r3['n_games']:.1f}%) | "
        f"Dragapult={r3['p2_wins']} ({100*r3['p2_wins']/r3['n_games']:.1f}%) | "
        f"Cap={r3['capped']} | {r3['gps']} games/s ({r3['elapsed']}s)"
    )

    ram_end = proc.memory_info().rss / (1024**2)
    print(f"RAM RSS: {ram_start:.1f} MB -> {ram_end:.1f} MB")


if __name__ == "__main__":
    main()
