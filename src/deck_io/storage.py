from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
GAMES_DIR = ROOT / "data" / "saved_games"
POS_DIR = ROOT / "data" / "positions"


def _safe_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", name.strip())
    return cleaned[:60] or "snapshot"


def save_game_replay(name: str, payload: dict) -> Path:
    GAMES_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    path = GAMES_DIR / f"{stamp}_{_safe_name(name)}.json"
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def save_confirmed_deck(name: str, cards: list[dict], format_id: str = "standard_2026_27") -> Path:
    """Write a user-confirmed decklist JSON file into data/saved_games."""
    GAMES_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    total_qty = sum(int(c.get("qty", 0)) for c in cards)
    payload = {
        "deck_name": name.strip() or "confirmed_deck",
        "format_id": format_id,
        "saved_at_utc": stamp,
        "total_cards": total_qty,
        "cards": cards,
    }
    path = GAMES_DIR / f"{stamp}_deck_{_safe_name(name)}.json"
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def list_saved_decks() -> list[str]:
    if not GAMES_DIR.exists():
        return []
    return sorted(p.name for p in GAMES_DIR.glob("*_deck_*.json"))


def save_board_position(name: str, position: dict) -> Path:
    POS_DIR.mkdir(parents=True, exist_ok=True)
    path = POS_DIR / f"{_safe_name(name)}.json"
    path.write_text(json.dumps(position, indent=2), encoding="utf-8")
    return path


def list_positions() -> list[str]:
    if not POS_DIR.exists():
        return []
    return sorted(p.stem for p in POS_DIR.glob("*.json"))


def load_board_position(name: str) -> dict:
    path = POS_DIR / f"{_safe_name(name)}.json"
    if not path.exists():
        raise FileNotFoundError(f"Saved position '{name}' not found.")
    return json.loads(path.read_text(encoding="utf-8"))
