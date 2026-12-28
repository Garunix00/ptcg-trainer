import json
import sys
from pathlib import Path
from tcgdexsdk import TCGdex, Query

ROOT = Path(__file__).resolve().parent.parent
ENGINE_CARDS = ROOT / "external" / "ptcg-engine" / "src" / "ptcg" / "cards"
OUT_FILE = ROOT / "data" / "tcgdex_cache" / "stage2_todo_cards.json"
OUT_FILE.parent.mkdir(parents=True, exist_ok=True)

UNIQUE_TODO_NAMES = [
    "Judge",
    "Meowth ex",
    "Rosa's Encouragement",
    "Shaymin",
    "Switch",
    "Wally's Compassion",
    "Gravity Mountain",
    "Hariyama",
    "Lunatone",
    "Makuhita",
    "Risky Ruins",
    "Air Balloon",
    "Mega Lucario ex",
    "Riolu",
    "Solrock",
    "Crushing Hammer",
    "Fighting Gong",
    "Lillie's Determination",
    "Poké Pad",
    "Premium Power Pro",
]

def main() -> None:
    print("=== 1. EXISTING PTCG-ENGINE CARD TEMPLATES ===")
    for rel in [
        "TWM/dragapult_ex.py",
        "PAF/ultra_ball.py",
        "PAL/boss_orders.py",
        "TWM/jamming_tower.py",
    ]:
        p = ENGINE_CARDS / rel
        print(f"\n--- {rel} ---")
        if p.exists():
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            print("\n".join(lines[:35]))
        else:
            print("(not found at exact path)")

    print("\n=== 2. FETCHING VERIFIED ENGLISH CARD TEXT FROM TCGDEX ===")
    sdk = TCGdex("en")
    results = {}
    for name in UNIQUE_TODO_NAMES:
        try:
            hits = sdk.card.listSync(Query().equal("name", name))
            if not hits:
                print(f"  [MISS] {name}")
                continue
            # Prefer the newest/last matching entry or first with regulationMark H/I/J
            chosen = None
            for h in reversed(hits):
                full = sdk.card.getSync(h.id)
                if getattr(full, "regulationMark", None) in ("H", "I", "J"):
                    chosen = full
                    break
            if chosen is None:
                chosen = sdk.card.getSync(hits[-1].id)
            rec = {
                "id": getattr(chosen, "id", None),
                "name": getattr(chosen, "name", None),
                "category": getattr(chosen, "category", None),
                "hp": getattr(chosen, "hp", None),
                "types": getattr(chosen, "types", None),
                "stage": getattr(chosen, "stage", None),
                "evolveFrom": getattr(chosen, "evolveFrom", None),
                "regulationMark": getattr(chosen, "regulationMark", None),
                "retreat": getattr(chosen, "retreat", None),
                "effect": getattr(chosen, "effect", None),
                "abilities": [
                    {"name": getattr(a, "name", None), "effect": getattr(a, "effect", None), "type": getattr(a, "type", None)}
                    for a in (getattr(chosen, "abilities", None) or [])
                ],
                "attacks": [
                    {"name": getattr(a, "name", None), "cost": getattr(a, "cost", None), "damage": getattr(a, "damage", None), "effect": getattr(a, "effect", None)}
                    for a in (getattr(chosen, "attacks", None) or [])
                ],
            }
            results[name] = rec
            print(f"  [OK]   {name} -> {rec['id']} (mark={rec['regulationMark']}, category={rec['category']})")
        except Exception as exc:
            print(f"  [ERR]  {name}: {exc}")

    OUT_FILE.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nSaved {len(results)}/{len(UNIQUE_TODO_NAMES)} verified cards to {OUT_FILE}")


if __name__ == "__main__":
    main()
