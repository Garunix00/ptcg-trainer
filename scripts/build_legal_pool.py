from __future__ import annotations

import json
import sys
from pathlib import Path

from tcgdexsdk import Query, TCGdex

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT_FILE = ROOT / "data" / "tcgdex_cache" / "legal_pool_hij.json"
LEGAL_MARKS = ("H", "I", "J")


def main() -> None:
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    sdk = TCGdex("en")

    by_id: dict[str, dict] = {}
    legal_names: dict[str, list[str]] = {}  # lower_name -> list of legal tcgdex_ids

    for mark in LEGAL_MARKS:
        print(f"Fetching Regulation Mark {mark} cards from TCGdex...")
        hits = sdk.card.listSync(Query().equal("regulationMark", mark))
        print(f"  Found {len(hits)} cards for mark {mark}. Fetching metadata...")

        for idx, h in enumerate(hits, start=1):
            try:
                c = sdk.card.getSync(h.id)
                name = getattr(c, "name", "") or ""
                if not name:
                    continue
                rec = {
                    "id": getattr(c, "id", h.id),
                    "name": name,
                    "regulation_mark": getattr(c, "regulationMark", mark),
                    "category": getattr(c, "category", None),
                    "stage": getattr(c, "stage", None),
                    "hp": getattr(c, "hp", None),
                    "retreat": getattr(c, "retreat", None),
                }
                by_id[rec["id"]] = rec
                legal_names.setdefault(name.lower(), []).append(rec["id"])
            except Exception as exc:
                print(f"    [WARN] Skipped {h.id}: {exc}")

            if idx % 100 == 0:
                print(f"    ... {idx}/{len(hits)} processed")

    payload = {
        "legal_marks": list(LEGAL_MARKS),
        "total_printings": len(by_id),
        "unique_legal_names": len(legal_names),
        "by_id": by_id,
        "legal_names": legal_names,
    }
    OUT_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(
        f"\nSaved {len(by_id)} printings ({len(legal_names)} unique legal names) -> {OUT_FILE}"
    )


if __name__ == "__main__":
    main()
