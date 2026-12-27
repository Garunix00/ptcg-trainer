import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE_FILE = ROOT / "data" / "tcgdex_cache" / "stage2_todo_cards.json"
MANIFEST_FILE = ROOT / "src" / "cards" / "stage2_manifest.json"

data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))

manifest = {}
for name, rec in sorted(data.items()):
    manifest[name] = {
        "tcgdex_id": rec.get("id"),
        "category": rec.get("category"),
        "regulation_mark": rec.get("regulationMark"),
        "hp": rec.get("hp"),
        "stage": rec.get("stage"),
        "evolve_from": rec.get("evolveFrom"),
        "retreat": rec.get("retreat"),
        "implemented_in_engine": False,
        "verified_by_unit_test": False,
    }
    print(f"[{rec.get('regulationMark')}] {name} ({rec.get('id')}) - {rec.get('category')}")
    if rec.get("effect"):
        print("   Effect:", rec["effect"])
    for ab in rec.get("abilities") or []:
        print(f"   Ability [{ab.get('type')}]: {ab.get('name')} -> {ab.get('effect')}")
    for atk in rec.get("attacks") or []:
        print(f"   Attack: {atk.get('name')} ({atk.get('damage')}) -> {atk.get('effect')}")

MANIFEST_FILE.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
print(f"\nWrote manifest for {len(manifest)} cards to {MANIFEST_FILE}")
