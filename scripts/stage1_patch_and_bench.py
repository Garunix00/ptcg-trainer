import copy
import os
import pickle
import random
import re
import subprocess
import sys
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent.parent
ENGINE_DIR = ROOT / "external" / "ptcg-engine"


def hr(title: str) -> None:
    print("\n" + "=" * 60)
    print(f" {title}")
    print("=" * 60)


def patch_windows_import_bug() -> bool:
    hr("1. LOCATE & PATCH WINDOWS CARD-IMPORT BUG")
    src_root = ENGINE_DIR / "src" / "ptcg"
    target_file = None
    for py_file in src_root.rglob("*.py"):
        text = py_file.read_text(encoding="utf-8", errors="replace")
        if "Could not import" in text:
            target_file = py_file
            break

    if not target_file:
        print("Could not locate 'Could not import' in src/ptcg.")
        return False

    print(f"Found loader in: {target_file.relative_to(ENGINE_DIR)}")
    original = target_file.read_text(encoding="utf-8")

    # Show context around 'Could not import'
    lines = original.splitlines()
    for idx, line in enumerate(lines):
        if "Could not import" in line:
            start = max(0, idx - 12)
            end = min(len(lines), idx + 4)
            print("--- Before ---")
            for n in range(start, end):
                print(f"{n + 1:4d}: {lines[n]}")
            break

    patched = original
    # Handle common path-to-module patterns on Windows
    if '.replace("/", ".")' in patched and '.replace("\\\\", ".")' not in patched:
        patched = patched.replace('.replace("/", ".")', '.replace("/", ".").replace("\\\\", ".")')
    elif ".replace('/', '.')" in patched and ".replace('\\\\', '.')" not in patched:
        patched = patched.replace(".replace('/', '.')", ".replace('/', '.').replace('\\\\', '.')")
    else:
        # Fallback: normalize backslashes right inside importlib.import_module(...)
        patched = re.sub(
            r"importlib\.import_module\(([^)]+)\)",
            r'importlib.import_module((\1).replace("\\\\", "."))',
            patched,
        )

    if patched == original:
        print("Already patched (or pattern not matched).")
    else:
        target_file.write_text(patched, encoding="utf-8")
        diff = subprocess.run(
            ["git", "diff"], cwd=str(ENGINE_DIR), capture_output=True, text=True
        )
        print("\n--- Applied local patch (git diff) ---")
        print(diff.stdout)
    return True


def run_engine_tests() -> None:
    hr("2. FULL PTCG-ENGINE TEST SUITE AFTER FIX")
    t0 = time.perf_counter()
    res = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--tb=short", "--maxfail=5"],
        cwd=str(ENGINE_DIR),
        capture_output=True,
        text=True,
        timeout=180,
    )
    elapsed = time.perf_counter() - t0
    print(res.stdout[-2500:] if res.stdout else "(no stdout)")
    if res.stderr:
        print("STDERR:", res.stderr[-800:])
    print(f"Exit code: {res.returncode} (total test time: {elapsed:.2f}s)")


def inspect_core_architecture() -> None:
    hr("3. CORE STATE / RECORDER / DRAGAPULT PRESET CHECK")
    for rel in ["src/ptcg/core/state.py", "src/ptcg/core/recorder.py", "src/ptcg/core/envs.py"]:
        p = ENGINE_DIR / rel
        if p.exists():
            defs = [
                line.strip()
                for line in p.read_text(encoding="utf-8", errors="replace").splitlines()
                if line.lstrip().startswith(("class ", "def "))
            ]
            print(f"\n{rel} ({len(defs)} classes/methods, first 25):")
            for d in defs[:25]:
                print("  ", d)

    dp = ENGINE_DIR / "src/ptcg/decks/dragapult_ex.txt"
    if dp.exists():
        print("\n--- src/ptcg/decks/dragapult_ex.txt ---")
        print(dp.read_text(encoding="utf-8", errors="replace"))


def run_speed_and_clone_benchmark() -> None:
    hr("4. SPEED, STATE-CLONE & RAM BENCHMARK (ON YOUR i3)")
    sys.path.insert(0, str(ENGINE_DIR / "src"))
    from ptcg.core.envs import PokemonTCG

    num_games = 30
    max_steps = 1500
    completed = 0
    capped = 0
    errors = 0
    total_steps = 0
    sample_state = None
    sample_env = None

    proc = psutil.Process(os.getpid())
    ram_before = proc.memory_info().rss / (1024**2)

    t0 = time.perf_counter()
    for g in range(num_games):
        rng = random.Random(1000 + g)
        try:
            env = PokemonTCG(seed=1000 + g, deck1="dragapult_ex", deck2="dragapult_ex")
            _obs, _reward, done, info = env.reset()
            steps = 0
            while not done and steps < max_steps:
                actions = info.get("raw_available_actions", [])
                if not actions:
                    break
                action = rng.choice(actions)
                _obs, _reward, done, info = env.step(action)
                steps += 1
                if sample_state is None and steps == 40:
                    sample_state = copy.deepcopy(env.gamestate)
                    sample_env = env
            total_steps += steps
            if done:
                completed += 1
            else:
                capped += 1
        except Exception as exc:
            errors += 1
            if errors <= 3:
                print(f"  Game {g} error: {type(exc).__name__}: {exc}")

    elapsed = time.perf_counter() - t0
    ram_after = proc.memory_info().rss / (1024**2)

    gps = num_games / elapsed if elapsed > 0 else 0
    sps = total_steps / elapsed if elapsed > 0 else 0
    avg_steps = total_steps / max(1, num_games - errors)
    ms_per_step = (elapsed * 1000) / max(1, total_steps)

    print(f"Games simulated:   {num_games} (completed: {completed}, hit {max_steps}-step cap: {capped}, errors: {errors})")
    print(f"Total time:        {elapsed:.2f}s")
    print(f"Games / sec (GPS): {gps:.2f}")
    print(f"Steps / sec (SPS): {sps:.1f} ({ms_per_step:.3f} ms/step, avg {avg_steps:.1f} steps/game)")
    print(f"RAM usage (RSS):   {ram_before:.1f} MB -> {ram_after:.1f} MB")

    # Clone & serialization benchmark (needed for IS-MCTS search + Coaching undo)
    if sample_state is not None:
        n_clones = 200
        tc0 = time.perf_counter()
        for _ in range(n_clones):
            _ = copy.deepcopy(sample_state)
        t_deep = (time.perf_counter() - tc0) * 1000 / n_clones
        print(f"gamestate deepcopy: {t_deep:.3f} ms/clone ({1000 / t_deep:.0f} clones/sec)")

        try:
            tp0 = time.perf_counter()
            for _ in range(n_clones):
                blob = pickle.dumps(sample_state)
                _ = pickle.loads(blob)
            t_pick = (time.perf_counter() - tp0) * 1000 / n_clones
            print(f"gamestate pickle:   {t_pick:.3f} ms/roundtrip ({len(blob) / 1024:.1f} KB snapshot)")
        except Exception as exc:
            print(f"gamestate pickle FAILED: {type(exc).__name__}: {exc}")

    if sample_env is not None:
        try:
            te0 = time.perf_counter()
            for _ in range(50):
                _ = copy.deepcopy(sample_env)
            t_env = (time.perf_counter() - te0) * 1000 / 50
            print(f"full env deepcopy:  {t_env:.3f} ms/clone ({1000 / t_env:.0f} clones/sec)")
        except Exception as exc:
            print(f"full env deepcopy FAILED: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    if patch_windows_import_bug():
        run_engine_tests()
        inspect_core_architecture()
        run_speed_and_clone_benchmark()
