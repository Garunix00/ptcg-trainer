import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.deck_io.importer import DeckEntry, check_entries_legality

meta = json.loads((ROOT / "config" / "decks" / "stage4_top10_meta.json").read_text(encoding="utf-8-sig"))
print(f"Loaded {len(meta['decks'])} matchups in Stage 4 Meta Registry:")
for k, v in meta["decks"].items():
    print(f"  - [{v['tier']:6s}] {v['name']} ({v['meta_share_pct']}% share)")

zoro = json.loads((ROOT / "config" / "decks" / "n_zoroark_ex.json").read_text(encoding="utf-8-sig"))["n_zoroark_ex"]
entries = [DeckEntry(int(c[0]), c[1], c[2], c[3]) for c in zoro["cards"]]
checked = check_entries_legality(entries, ROOT / "config" / "formats" / "standard_2026_27.json")

counts = {}
for e in checked:
    counts[e.status] = counts.get(e.status, 0) + 1

print(f"\nN's Zoroark ex ({sum(e.qty for e in checked)} cards) status breakdown: {counts}")
missing = [f"{e.qty}x {e.name}" for e in checked if e.status == "UNVERIFIED"]
print(f"Cards needing implementation ({len(missing)}): {', '.join(missing)}")
