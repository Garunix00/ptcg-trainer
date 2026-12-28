from __future__ import annotations

import json
import sys
from pathlib import Path

from tcgdexsdk import TCGdex

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT_FILE = ROOT / "data" / "tcgdex_cache" / "set_code_map.json"


def main() -> None:
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    sdk = TCGdex("en")

    print("Fetching set list from TCGdex...")
    sets = sdk.set.listSync()
    code_map: dict[str, list[str]] = {}

    for s in sets:
        set_id = getattr(s, "id", None)
        if not set_id:
            continue
        try:
            full = sdk.set.getSync(set_id)
            abbr = getattr(full, "tcgOnline", None)
            if abbr:
                key = str(abbr).strip().upper()
                code_map.setdefault(key, []).append(f"{set_id}-")
        except Exception:
            continue

    OUT_FILE.write_text(json.dumps(code_map, indent=2, sort_keys=True), encoding="utf-8")
    print(f"Saved {len(code_map)} TCG Live set-code mappings -> {OUT_FILE}")
    for sample in ("TEF", "TWM", "SCR", "SSP", "PRE", "JTG", "DRI", "MEG", "POR", "ASC", "DLR"):
        print(f"  {sample}: {code_map.get(sample, 'NOT FOUND')}")


if __name__ == "__main__":
    main()
