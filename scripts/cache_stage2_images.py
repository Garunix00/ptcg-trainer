from __future__ import annotations

import json
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data" / "tcgdex_cache"
DECK_FILE = ROOT / "config" / "decks" / "stage2_matchup.json"
OVERRIDES_PATH = ROOT / "config" / "formats" / "set_code_overrides.json"
SET_MAP_PATH = CACHE_DIR / "set_code_map.json"
TODO_PATH = CACHE_DIR / "stage2_todo_cards.json"
INDEX_PATH = CACHE_DIR / "image_index.json"

BASIC_ENERGIES = [
    ("Grass Energy", "001"),
    ("Fire Energy", "002"),
    ("Water Energy", "003"),
    ("Lightning Energy", "004"),
    ("Psychic Energy", "005"),
    ("Fighting Energy", "006"),
    ("Darkness Energy", "007"),
    ("Metal Energy", "008"),
]


def _fetch_json(url: str):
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


def _try_download_tcgdex_id(tid: str) -> str | None:
    fname = f"{tid}.webp"
    if (CACHE_DIR / fname).exists():
        return fname
    meta = _fetch_json(f"https://api.tcgdex.net/v2/en/cards/{tid}")
    if not isinstance(meta, dict) or not meta.get("image"):
        return None
    img_bytes = _download_bytes(meta["image"].rstrip("/") + "/low.webp")
    if not img_bytes:
        return None
    (CACHE_DIR / fname).write_bytes(img_bytes)
    return fname


def _cache_basic_energies(index: dict) -> tuple[int, int]:
    downloaded = 0
    skipped = 0
    for short_name, num in BASIC_ENERGIES:
        unpadded = str(int(num))
        low_short = short_name.lower()
        low_basic = f"basic {low_short}"

        existing = index["by_name"].get(low_short) or index["by_name"].get(low_basic)
        if existing and (CACHE_DIR / existing).exists():
            for k in (f"SVE-{num}", f"MEE-{num}"):
                index["by_id"][k] = existing
            index["by_name"][low_short] = existing
            index["by_name"][low_basic] = existing
            skipped += 1
            continue

        saved = None
        for tid in (f"sve-{num}", f"sve-{unpadded}"):
            saved = _try_download_tcgdex_id(tid)
            if saved:
                break

        if not saved:
            for query_name in (f"Basic {short_name}", short_name):
                q = urllib.parse.quote(query_name)
                results = _fetch_json(f"https://api.tcgdex.net/v2/en/cards?name={q}")
                if not isinstance(results, list):
                    continue
                for rec in reversed(results):
                    img_base = rec.get("image")
                    rid = rec.get("id")
                    if not img_base or not rid:
                        continue
                    img_bytes = _download_bytes(img_base.rstrip("/") + "/low.webp")
                    if img_bytes:
                        saved = f"{rid}.webp"
                        (CACHE_DIR / saved).write_bytes(img_bytes)
                        break
                if saved:
                    break

        if saved:
            for k in (f"SVE-{num}", f"MEE-{num}"):
                index["by_id"][k] = saved
            index["by_name"][low_short] = saved
            index["by_name"][low_basic] = saved
            downloaded += 1
            print(f"[OK] {short_name} (SVE-{num}) -> {saved}")
        else:
            print(f"[MISS] {short_name} (SVE-{num})")

    return downloaded, skipped


def main() -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    decks = json.loads(DECK_FILE.read_text(encoding="utf-8"))
    prefixes: dict[str, list[str]] = {}
    if SET_MAP_PATH.exists():
        prefixes.update(json.loads(SET_MAP_PATH.read_text(encoding="utf-8")))
    if OVERRIDES_PATH.exists():
        prefixes.update(json.loads(OVERRIDES_PATH.read_text(encoding="utf-8")))
    todo_cards = json.loads(TODO_PATH.read_text(encoding="utf-8")) if TODO_PATH.exists() else {}

    index = (
        json.loads(INDEX_PATH.read_text(encoding="utf-8"))
        if INDEX_PATH.exists()
        else {"by_id": {}, "by_name": {}}
    )

    e_dl, e_skip = _cache_basic_energies(index)

    seen: dict[tuple[str, str], str] = {}
    for dk in ("mega_lucario_hariyama_las_vegas", "dragapult_ex_las_vegas"):
        for _qty, name, sc, num in decks[dk]["cards"]:
            if sc.upper() in ("MEE", "SVE"):
                continue
            key = (sc.upper(), str(num).zfill(3) if str(num).isdigit() else str(num))
            seen[key] = name

    downloaded = e_dl
    skipped = e_skip
    failed = []

    for (sc, norm_num), name in sorted(seen.items()):
        id_key = f"{sc}-{norm_num}"
        low_name = name.strip().lower()
        unpadded = str(int(norm_num)) if norm_num.isdigit() else norm_num

        # Prefer exact regular printing from the decklist (e.g. MEG 077 -> me01-077, not gold me01-188)
        regular_ids = []
        for pref in prefixes.get(sc, []):
            regular_ids.append(f"{pref}{norm_num}")
            regular_ids.append(f"{pref}{unpadded}")

        existing = index["by_id"].get(id_key)
        expected_fnames = {f"{tid}.webp" for tid in regular_ids}
        if existing and (CACHE_DIR / existing).exists() and (not expected_fnames or existing in expected_fnames):
            index["by_id"][id_key] = existing
            index["by_name"][low_name] = existing
            skipped += 1
            continue

        candidate_ids = list(regular_ids)
        if name in todo_cards and todo_cards[name].get("id"):
            candidate_ids.append(todo_cards[name]["id"])

        saved_fname = None
        for tid in dict.fromkeys(candidate_ids):
            saved_fname = _try_download_tcgdex_id(tid)
            if saved_fname:
                downloaded += 1
                print(f"[OK] {name} ({id_key}) -> {saved_fname}")
                break

        if saved_fname:
            index["by_id"][id_key] = saved_fname
            index["by_name"][low_name] = saved_fname
        elif existing and (CACHE_DIR / existing).exists():
            skipped += 1
        else:
            failed.append(f"{name} ({id_key})")

    INDEX_PATH.write_text(json.dumps(index, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Done: downloaded/updated={downloaded}, already_cached={skipped}, missed={len(failed)}")
    if failed:
        print("Fallback tile will be used for:", ", ".join(failed))


if __name__ == "__main__":
    main()
