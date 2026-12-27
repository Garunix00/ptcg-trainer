import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from ptcg.core.card_registry import CardRegistry


def main() -> None:
    registry = CardRegistry()
    registry._ensure_loaded()
    implemented_names = set()
    for cid in getattr(registry, "_cards", {}):
        implemented_names.add(cid)

    decks = json.loads((ROOT / "config" / "decks" / "stage2_matchup.json").read_text(encoding="utf-8-sig"))
    for key, deck in decks.items():
        total_qty = sum(int(c[0]) for c in deck["cards"])
        print(f"\n=== {deck['archetype']} ({total_qty} cards) ===")
        print(f"Reference: {deck['reference']}")
        present, missing = [], []
        for qty, name, set_code, num in deck["cards"]:
            engine_id = f"{set_code}-{num.zfill(3)}"
            if engine_id in implemented_names or any(name.lower() in k.lower() for k in implemented_names):
                present.append(f"  [OK]   {qty}x {name} ({set_code} {num})")
            else:
                missing.append(f"  [TODO] {qty}x {name} ({set_code} {num})")
        print(f"Already in engine (exact ID or name match): {len(present)} | Needs implementation: {len(missing)}")
        for line in missing:
            print(line)


if __name__ == "__main__":
    main()
