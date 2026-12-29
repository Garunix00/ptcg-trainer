from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
CACHE_DIR = ROOT / "data" / "tcgdex_cache"
INDEX_PATH = CACHE_DIR / "image_index.json"
OVERRIDES_PATH = ROOT / "config" / "formats" / "set_code_overrides.json"
SET_MAP_PATH = CACHE_DIR / "set_code_map.json"
TODO_CARDS_PATH = CACHE_DIR / "stage2_todo_cards.json"

_PREFIX_MAP_CACHE: dict[str, list[str]] | None = None
_NAME_ID_CACHE: dict[str, str] | None = None
_INDEX_CACHE: dict[str, Any] | None = None
_INDEX_MTIME: float | None = None


def _load_prefix_map() -> dict[str, list[str]]:
    global _PREFIX_MAP_CACHE
    if _PREFIX_MAP_CACHE is not None:
        return _PREFIX_MAP_CACHE
    merged: dict[str, list[str]] = {}
    if SET_MAP_PATH.exists():
        try:
            merged.update(json.loads(SET_MAP_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    if OVERRIDES_PATH.exists():
        try:
            merged.update(json.loads(OVERRIDES_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    _PREFIX_MAP_CACHE = {k.upper(): list(v) for k, v in merged.items() if isinstance(v, list)}
    return _PREFIX_MAP_CACHE


def _load_name_ids() -> dict[str, str]:
    global _NAME_ID_CACHE
    if _NAME_ID_CACHE is not None:
        return _NAME_ID_CACHE
    mapping: dict[str, str] = {}
    if TODO_CARDS_PATH.exists():
        try:
            raw = json.loads(TODO_CARDS_PATH.read_text(encoding="utf-8"))
            for name, rec in raw.items():
                if isinstance(rec, dict) and rec.get("id"):
                    mapping[name.strip().lower()] = str(rec["id"])
        except Exception:
            pass
    _NAME_ID_CACHE = mapping
    return _NAME_ID_CACHE


def _load_index() -> dict[str, Any]:
    global _INDEX_CACHE, _INDEX_MTIME
    if INDEX_PATH.exists():
        mtime = INDEX_PATH.stat().st_mtime
        if _INDEX_CACHE is not None and _INDEX_MTIME == mtime:
            return _INDEX_CACHE
        try:
            _INDEX_CACHE = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
            _INDEX_MTIME = mtime
            return _INDEX_CACHE
        except Exception:
            pass
    _INDEX_CACHE = {"by_id": {}, "by_name": {}}
    _INDEX_MTIME = None
    return _INDEX_CACHE


def reload_art_cache() -> None:
    global _INDEX_CACHE, _INDEX_MTIME, _PREFIX_MAP_CACHE
    _INDEX_CACHE = None
    _INDEX_MTIME = None
    _PREFIX_MAP_CACHE = None


def resolve_card_image_url(
    name: str,
    set_code: str = "",
    number: str = "",
) -> str | None:
    """Return local /cards-img/<file>.webp if cached on disk, else None."""
    if not CACHE_DIR.exists():
        return None

    idx = _load_index()
    sc = (set_code or "").strip().upper()
    num = (number or "").strip()
    norm_num = num.zfill(3) if num.isdigit() else num
    unpadded_num = str(int(num)) if num.isdigit() else num
    key_id = f"{sc}-{norm_num}" if sc and norm_num else ""

    if key_id and key_id in idx.get("by_id", {}):
        fname = idx["by_id"][key_id]
        if (CACHE_DIR / fname).exists():
            return f"/cards-img/{fname}"

    low_name = (name or "").strip().lower()
    name_variants = []
    if low_name:
        name_variants.append(low_name)
        if low_name.startswith("basic "):
            name_variants.append(low_name.removeprefix("basic ").strip())
        elif low_name.endswith(" energy"):
            name_variants.append(f"basic {low_name}")

    for variant in name_variants:
        if variant in idx.get("by_name", {}):
            fname = idx["by_name"][variant]
            if (CACHE_DIR / fname).exists():
                return f"/cards-img/{fname}"

    if sc and num:
        for prefix in _load_prefix_map().get(sc, []):
            for candidate_num in dict.fromkeys([norm_num, unpadded_num, num]):
                for ext in ("webp", "png", "jpg"):
                    fname = f"{prefix}{candidate_num}.{ext}"
                    if (CACHE_DIR / fname).exists():
                        return f"/cards-img/{fname}"

    for variant in name_variants:
        todo_id = _load_name_ids().get(variant)
        if todo_id:
            fname = f"{todo_id}.webp"
            if (CACHE_DIR / fname).exists():
                return f"/cards-img/{fname}"

    return None


def count_cached_images() -> int:
    if not CACHE_DIR.exists():
        return 0
    return sum(len(list(CACHE_DIR.glob(f"*.{ext}"))) for ext in ("webp", "png", "jpg"))
