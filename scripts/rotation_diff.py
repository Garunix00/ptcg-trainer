from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

def main() -> None:
    fmt_now = json.loads((ROOT / "config" / "formats" / "standard_2026_27.json").read_text(encoding="utf-8-sig"))
    fmt_next = json.loads((ROOT / "config" / "formats" / "forecast_post_h_2027.json").read_text(encoding="utf-8-sig"))
    manifest = json.loads((ROOT / "src" / "cards" / "stage2_manifest.json").read_text(encoding="utf-8"))

    now_marks = set(fmt_now["legal_regulation_marks"])
    next_marks = set(fmt_next["legal_regulation_marks"])
    leaving_marks = sorted(now_marks - next_marks)

    print(f"Current ({fmt_now['status']}): {fmt_now['name']} -> {sorted(now_marks)}")
    print(f"Preview ({fmt_next['status']}): {fmt_next['name']} -> {sorted(next_marks)}")
    print(f"Marks projected to rotate: {leaving_marks}")

    rotating = [name for name, rec in manifest.items() if rec.get("regulation_mark") in leaving_marks]
    print(f"Manifest cards affected by projected rotation ({len(rotating)}): {rotating}")
    print("NOTE: Key H-mark cards outside the 20-card manifest (such as Dragapult ex TWM) are also projected to rotate unless reprinted with I/J.")

if __name__ == "__main__":
    main()
