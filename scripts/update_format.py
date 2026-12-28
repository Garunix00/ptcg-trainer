from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.cards.registry_bridge import build_coverage_report


def run_step(script_rel: str) -> None:
    print(f"\n>>> Running {script_rel}...")
    res = subprocess.run([sys.executable, str(ROOT / script_rel)], cwd=str(ROOT))
    if res.returncode != 0:
        raise SystemExit(f"Step failed: {script_rel} (exit {res.returncode})")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="One-command format/set sync and card implementation coverage report."
    )
    parser.add_argument(
        "--skip-fetch",
        action="store_true",
        help="Skip online TCGdex downloads and only compute offline coverage reports.",
    )
    args = parser.parse_args()

    if not args.skip_fetch:
        run_step("scripts/build_legal_pool.py")
        run_step("scripts/build_set_code_map.py")

    fmt_path = ROOT / "config" / "formats" / "standard_2026_27.json"
    fmt = json.loads(fmt_path.read_text(encoding="utf-8"))
    print(f"\n=== FORMAT: {fmt['name']} ({fmt['status']}) ===")
    print(f"Legal Regulation Marks: {fmt['legal_regulation_marks']}")

    targets = [
        (ROOT / "config" / "decks" / "stage2_matchup.json", "dragapult_ex_las_vegas"),
        (ROOT / "config" / "decks" / "stage2_matchup.json", "mega_lucario_hariyama_las_vegas"),
        (ROOT / "config" / "decks" / "n_zoroark_ex.json", "n_zoroark_ex"),
    ]
    reports = []
    for deck_file, deck_key in targets:
        rep = build_coverage_report(deck_key, format_path=fmt_path, deck_file=deck_file)
        reports.append(rep.__dict__)
        print(
            f"\n[{rep.deck_name}] in_engine={rep.resolved_entries} | "
            f"engine_verified={rep.engine_verified_entries} | "
            f"needs_audit={len(rep.unverified_engine_entries)} | "
            f"needs_coding={len(rep.todo_entries)} | legal_to_play={rep.legal_to_play}"
        )
        if rep.unverified_engine_entries:
            print("  Needs rule audit & unit test:", ", ".join(rep.unverified_engine_entries))
        if rep.todo_entries:
            print("  Needs ptcg-engine implementation:", ", ".join(rep.todo_entries))

    out_path = ROOT / "data" / "coverage_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(reports, indent=2) + "\n", encoding="utf-8")
    print(f"\nSaved updated coverage report -> {out_path}")


if __name__ == "__main__":
    main()
