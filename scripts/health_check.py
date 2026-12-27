import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

def hr(title: str) -> None:
    print(f"\n=== {title} ===")

def main() -> None:
    failures = 0

    hr("1. REQUIRED FILES & FOLDERS")
    required = [
        "PROGRESS.md",
        "config/formats/standard_2026_27.json",
        "config/formats/forecast_post_h_2027.json",
        "config/formats/unreleased_flowing_fists.json",
        "config/decks/stage2_matchup.json",
        "config/decks/stage4_top10_meta.json",
        "config/decks/n_zoroark_ex.json",
        "config/experts_registry.json",
        "src/cards/registry_bridge.py",
        "src/cards/stage2_manifest.json",
        "src/engine_adapter/match_adapter.py",
        "src/coach/prize_map.py",
        "src/coach/threat_estimator.py",
        "src/coach/drills.py",
        "src/deck_io/importer.py",
        "src/deck_io/storage.py",
        "src/web/app.py",
        "src/ai/evaluator.py",
        "src/ai/search.py",
        "src/ai/trainer.py",
        "tests/test_stage2_gates.py",
        "data/tcgdex_cache/stage2_todo_cards.json",
    ]
    for rel in required:
        ok = (ROOT / rel).exists()
        status = "OK" if ok else "MISSING"
        if not ok:
            failures += 1
        print(f"  [{status:7s}] {rel}")

    hr("2. STAGE 2-6 MODULE IMPORTS & JSON CHECKS")
    for rel in [
        "config/formats/standard_2026_27.json",
        "config/formats/forecast_post_h_2027.json",
        "config/formats/unreleased_flowing_fists.json",
        "config/decks/stage2_matchup.json",
        "config/decks/stage4_top10_meta.json",
        "config/decks/n_zoroark_ex.json",
    ]:
        p = ROOT / rel
        if p.exists():
            try:
                json.loads(p.read_text(encoding="utf-8-sig"))
                print(f"  [OK     ] JSON valid: {rel}")
            except Exception as exc:
                failures += 1
                print(f"  [FAIL   ] JSON error in {rel}: {exc}")

    hr("3. PYTEST: OUR PROJECT GATES")
    res = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests"], cwd=str(ROOT), capture_output=True, text=True)
    print(res.stdout.strip() or "(no stdout)")
    if res.returncode != 0:
        failures += 1
        if res.stderr:
            print(res.stderr.strip())

    hr("4. CONFIRMED DECKS & SAVED DATA")
    saved_dir = ROOT / "data" / "saved_games"
    decks = sorted(p.name for p in saved_dir.glob("*_deck_*.json")) if saved_dir.exists() else []
    print(f"  Confirmed decks saved: {len(decks)}")
    for d in decks:
        print(f"    - {d}")

    hr("5. REPRINT & TODO REALITY CHECK")
    from src.cards.registry_bridge import build_coverage_report
    for key in ["dragapult_ex_las_vegas", "mega_lucario_hariyama_las_vegas"]:
        rep = build_coverage_report(key, ROOT / "config" / "formats" / "standard_2026_27.json")
        print(f"  {rep.deck_name}: resolved={rep.resolved_entries}, todo={len(rep.todo_entries)}, legal_to_play={rep.legal_to_play}")

    hr("SUMMARY")
    if failures == 0:
        print("ALL STRUCTURAL CHECKS PASSED. Safe to proceed to Stage 2 card implementations.")
    else:
        print(f"FOUND {failures} ISSUE(S). Fix those above before implementing card effects.")

if __name__ == "__main__":
    main()
