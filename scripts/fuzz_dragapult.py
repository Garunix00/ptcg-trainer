from __future__ import annotations

import json
import os
import random
import sys
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from src.cards.plugin_loader import register_trainer_cards

register_trainer_cards()

from ptcg.core.envs import PokemonTCG


def main(num_games: int = 100, max_steps: int = 1500) -> None:
    decks = json.loads((ROOT / "config" / "decks" / "stage2_matchup.json").read_text(encoding="utf-8"))
    lines = [f"{qty} {name} {sc} {num}" for qty, name, sc, num in decks["dragapult_ex_las_vegas"]["cards"]]

    proc = psutil.Process(os.getpid())
    ram_before = proc.memory_info().rss / (1024**2)

    completed = 0
    capped = 0
    errors = 0
    total_steps = 0
    t0 = time.perf_counter()

    for g in range(num_games):
        seed = 5000 + g
        rng = random.Random(seed)
        try:
            env = PokemonTCG(seed=seed, deck1=lines, deck2=lines, record_game=False)
            _obs, _r, done, info = env.reset()
            steps = 0
            while not done and steps < max_steps:
                avail = info["raw_available_actions"]
                if not avail:
                    raise RuntimeError("No legal actions available")
                _obs, _r, done, info = env.step(rng.choice(avail))
                steps += 1
            total_steps += steps
            if done:
                completed += 1
            else:
                capped += 1
        except Exception as exc:
            errors += 1
            if errors <= 5:
                print(f"[FAIL] Game {g} (seed={seed}): {type(exc).__name__}: {exc}")

    elapsed = time.perf_counter() - t0
    ram_after = proc.memory_info().rss / (1024**2)

    print(f"=== Dragapult ex (Las Vegas H-I-J) Mirror Fuzz Test ({num_games} games) ===")
    print(f"Completed: {completed} | Hit {max_steps}-step cap: {capped} | Crashes/Errors: {errors}")
    print(f"Speed:     {num_games / elapsed:.2f} games/sec | {total_steps / elapsed:.1f} steps/sec ({elapsed:.2f}s total)")
    print(f"RAM RSS:   {ram_before:.1f} MB -> {ram_after:.1f} MB")
    if errors > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
