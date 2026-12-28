from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data" / "tcgdex_cache"
DECK_FILE = ROOT / "config" / "decks" / "stage2_matchup.json"
OVERRIDES_PATH = ROOT / "config" / "formats" / "set_code_overrides.json"
SET_MAP_PATH = CACHE_DIR / "set_code_map.json"
TODO_PATH = CACHE_DIR / "stage2_todo_cards.json"
INDEX_PATH = CACHE_DIR / "image_index.json"


def _fetch_json(url: str) -> dict | None:
    req = urllib.request.Request(url, headers={"User-Agent": "ptcg-trainer/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def _download_bytes(url: str) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": "ptcg-trainer/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            return resp.read()
    except Exception:
        return None


def main() -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    decks = json.loads(DECK_FILE.read_text(encoding="utf-8"))
    prefixes: dict[str, list[str]] = {}
    if SET_MAP_PATH.exists():
        prefixes.update(json.loads(SET_MAP_PATH.read_text(encoding="utf-8")))
    if OVERRIDES_PATH.exists():
        prefixes.update(json.loads(OVERRIDES_PATH.read_text(encoding="utf-8")))
    todo_cards = json.loads(TODO_PATH.read_text(encoding="utf-8")) if TODO_PATH.exists() else {}

    index = json.loads(INDEX_PATH.read_text(encoding="utf-8")) if INDEX_PATH.exists() else {"by_id": {}, "by_name": {}}
    seen: dict[tuple[str, str], str] = {}
    for dk in ("mega_lucario_hariyama_las_vegas", "dragapult_ex_las_vegas"):
        for _qty, name, sc, num in decks[dk]["cards"]:
            key = (sc.upper(), str(num).zfill(3) if str(num).isdigit() else str(num))
            seen[key] = name

    downloaded = 0
    skipped = 0
    failed = []

    for (sc, norm_num), name in sorted(seen.items()):
        id_key = f"{sc}-{norm_num}"
        low_name = name.strip().lower()
        existing = index["by_id"].get(id_key) or index["by_name"].get(low_name)
        if existing and (CACHE_DIR / existing).exists():
            index["by_id"][id_key] = existing
            index["by_name"][low_name] = existing
            skipped += 1
            continue

        candidate_ids = []
        if name in todo_cards and todo_cards[name].get("id"):
            candidate_ids.append(todo_cards[name]["id"])
        unpadded = str(int(norm_num)) if norm_num.isdigit() else norm_num
        for pref in prefixes.get(sc, []):
            candidate_ids.append(f"{pref}{norm_num}")
            candidate_ids.append(f"{pref}{unpadded}")

        saved_fname = None
        for tid in dict.fromkeys(candidate_ids):
            meta = _fetch_json(f"https://api.tcgdex.net/v2/en/cards/{tid}")
            if not meta or not meta.get("image"):
                continue
            img_bytes = _download_bytes(meta["image"].rstrip("/") + "/low.webp")
            if img_bytes:
                fname = f"{tid}.webp"
                (CACHE_DIR / fname).write_bytes(img_bytes)
                saved_fname = fname
                downloaded += 1
                print(f"[OK] {name} ({id_key}) -> {fname}")
                break

        if saved_fname:
            index["by_id"][id_key] = saved_fname
            index["by_name"][low_name] = saved_fname
        else:
            failed.append(f"{name} ({id_key})")

    INDEX_PATH.write_text(json.dumps(index, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Done: downloaded={downloaded}, already_cached={skipped}, missed={len(failed)}")
    if failed:
        print("Fallback tile will be used for:", ", ".join(failed))


if __name__ == "__main__":
    main()
