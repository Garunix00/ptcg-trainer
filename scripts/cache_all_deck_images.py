from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from src.cards.plugin_loader import register_trainer_cards
from src.cards.registry_bridge import normalize_engine_id
from ptcg.core.card_registry import registry

CACHE_DIR = ROOT / "data" / "tcgdex_cache"
INDEX_PATH = CACHE_DIR / "image_index.json"
SET_MAP_PATH = CACHE_DIR / "set_code_map.json"
OVERRIDES_PATH = ROOT / "config" / "formats" / "set_code_overrides.json"

DECK_FILES = [
    ROOT / "config" / "decks" / "stage2_matchup.json",
    ROOT / "config" / "decks" / "n_zoroark_ex.json",
    ROOT / "config" / "decks" / "stage4_batch2.json",
    ROOT / "config" / "decks" / "stage4_batch3.json",
    ROOT / "config" / "decks" / "stage4_batch4.json",
    ROOT / "config" / "decks" / "stage4_batch5.json",
    ROOT / "config" / "decks" / "stage4_batch6.json",
    ROOT / "config" / "decks" / "stage4_batch7.json",
]

HEADERS = {"User-Agent": "ptcg-trainer/1.0"}


def _fetch_json(url: str) -> dict | list | None:
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def _download_bytes(url: str) -> bytes | None:
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = resp.read()
            if data and len(data) > 512:
                return data
    except Exception:
        return None
    return None


def _download_card_image(tcgdex_id: str, image_base: str) -> str | None:
    if not image_base:
        return None
    base = image_base.rstrip("/")
    # Already cached on disk?
    for ext in ("webp", "png", "jpg"):
        existing = CACHE_DIR / f"{tcgdex_id}.{ext}"
        if existing.exists() and existing.stat().st_size > 512:
            return existing.name

    for suffix, ext in (
        ("/high.webp", "webp"),
        ("/low.webp", "webp"),
        ("/high.png", "png"),
        ("/low.png", "png"),
    ):
        raw = _download_bytes(base + suffix)
        if raw:
            fname = f"{tcgdex_id}.{ext}"
            (CACHE_DIR / fname).write_bytes(raw)
            return fname
    return None


def _load_prefix_map() -> dict[str, list[str]]:
    merged: dict[str, list[str]] = {}
    for p in (SET_MAP_PATH, OVERRIDES_PATH):
        if p.exists():
            try:
                merged.update(json.loads(p.read_text(encoding="utf-8")))
            except Exception:
                pass
    return {k.upper(): list(v) for k, v in merged.items() if isinstance(v, list)}


def _resolve_and_fetch(item: tuple[str, str, str], prefixes: dict[str, list[str]]) -> tuple[str, str, str, str | None]:
    name, sc, num = item
    sc_u = sc.upper()
    padded = num.zfill(3) if num.isdigit() else num
    unpadded = str(int(num)) if num.isdigit() else num

    # 1. Exact printing lookup via set prefix + number
    for pref in prefixes.get(sc_u, []):
        for cand_num in dict.fromkeys([padded, unpadded, num]):
            meta = _fetch_json(f"https://api.tcgdex.net/v2/en/cards/{pref}{cand_num}")
            if isinstance(meta, dict) and meta.get("image"):
                fname = _download_card_image(str(meta.get("id", f"{pref}{cand_num}")), str(meta["image"]))
                if fname:
                    return name, sc_u, padded, fname

    # 2. Fallback: search TCGdex by card name (handles reprints / new promos / Basic Energy)
    name_queries = [name]
    if name.lower().startswith("basic ") and name.lower().endswith(" energy"):
        name_queries.append(name[6:])
    for q_name in name_queries:
        hits = _fetch_json(f"https://api.tcgdex.net/v2/en/cards?name={urllib.parse.quote(q_name)}")
        if not isinstance(hits, list):
            continue
        exact_hits = [
            h for h in hits
            if isinstance(h, dict)
            and str(h.get("name", "")).strip().lower() == q_name.strip().lower()
            and h.get("image")
        ]
        # Prefer matching localId or newer sv/me sets
        def _rank(h: dict) -> tuple[int, int, str]:
            cid = str(h.get("id", ""))
            loc_match = 0 if str(h.get("localId", "")).lstrip("0") == unpadded.lstrip("0") else 1
            modern = 0 if (cid.startswith("me") or cid.startswith("sv")) else 1
            return (loc_match, modern, cid)

        for h in sorted(exact_hits, key=_rank)[:6]:
            fname = _download_card_image(str(h["id"]), str(h["image"]))
            if fname:
                return name, sc_u, padded, fname

    return name, sc_u, padded, None


def main() -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    register_trainer_cards()
    prefixes = _load_prefix_map()

    idx = {"by_id": {}, "by_name": {}}
    if INDEX_PATH.exists():
        try:
            loaded = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                idx["by_id"] = dict(loaded.get("by_id", {}))
                idx["by_name"] = dict(loaded.get("by_name", {}))
        except Exception:
            pass

    unique_cards: dict[tuple[str, str, str], tuple[str, str, str]] = {}
    for df in DECK_FILES:
        if not df.exists():
            continue
        raw = json.loads(df.read_text(encoding="utf-8"))
        for deck_obj in raw.values():
            for _qty, name, sc, num in deck_obj.get("cards", []):
                sc_u = str(sc).strip().upper()
                num_s = str(num).strip()
                padded = num_s.zfill(3) if num_s.isdigit() else num_s
                key = (name, sc_u, padded)
                unique_cards[key] = (name, sc_u, num_s)

    to_fetch: list[tuple[str, str, str]] = []
    for (name, sc_u, padded), raw_item in sorted(unique_cards.items()):
        key_id = f"{sc_u}-{padded}"
        cached_fname = idx["by_id"].get(key_id)
        if cached_fname and (CACHE_DIR / cached_fname).exists() and (CACHE_DIR / cached_fname).stat().st_size > 512:
            continue
        to_fetch.append(raw_item)

    print(f"Total unique deck cards across all 21 decks: {len(unique_cards)} | Need fetch: {len(to_fetch)}")

    missing: list[str] = []
    downloaded = 0

    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(_resolve_and_fetch, item, prefixes) for item in to_fetch]
        for fut in as_completed(futs):
            name, sc_u, padded, fname = fut.result()
            key_id = f"{sc_u}-{padded}"
            if fname:
                downloaded += 1
                idx["by_id"][key_id] = fname
                low = name.strip().lower()
                idx["by_name"].setdefault(low, fname)
                if low.startswith("basic ") and low.endswith(" energy"):
                    idx["by_name"].setdefault(low.removeprefix("basic ").strip(), fname)
                # Also index the engine's canonical card ID (handles aliases like MEE->SVE, MEG-114->PAL-172)
                norm_id = normalize_engine_id(sc_u, padded)
                cls = registry._cards.get(norm_id)
                if cls is not None:
                    try:
                        inst = cls()
                        eng_id = f"{str(inst.set_name).upper()}-{str(inst.number).zfill(3)}"
                        idx["by_id"].setdefault(eng_id, fname)
                    except Exception:
                        pass
            else:
                missing.append(f"{name} ({sc_u} {padded})")

    # Backfill canonical engine IDs for already-cached cards too
    for (name, sc_u, padded) in unique_cards:
        key_id = f"{sc_u}-{padded}"
        fname = idx["by_id"].get(key_id)
        if not fname:
            continue
        norm_id = normalize_engine_id(sc_u, padded)
        cls = registry._cards.get(norm_id)
        if cls is not None:
            try:
                inst = cls()
                eng_id = f"{str(inst.set_name).upper()}-{str(inst.number).zfill(3)}"
                idx["by_id"].setdefault(eng_id, fname)
            except Exception:
                pass

    INDEX_PATH.write_text(json.dumps(idx, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    total_files = sum(len(list(CACHE_DIR.glob(f"*.{e}"))) for e in ("webp", "png", "jpg"))
    print(f"Done! Newly resolved: {downloaded} | Total cached image files: {total_files}")
    if missing:
        print(f"No TCGdex art available yet for {len(missing)} card(s):")
        for m in sorted(missing):
            print(f"  - {m}")


if __name__ == "__main__":
    main()
