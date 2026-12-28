from __future__ import annotations

import json
import random
from functools import lru_cache
from pathlib import Path

from src.cards.legal_pool import load_legal_pool

ROOT = Path(__file__).resolve().parent.parent.parent

FALLBACK_BASIC_NAMES = {
    "dreepy", "riolu", "n's zorua", "makuhita", "solrock", "lunatone",
    "budew", "dunsparce", "munkidori", "fezandipiti ex", "meowth ex",
    "shaymin", "pecharunt ex", "tatsugiri", "yveltal", "n's darumaka",
    "n's reshiram", "n's zekrom",
}


@lru_cache(maxsize=1)
def _load_basic_pokemon_names() -> set[str]:
    pool = load_legal_pool()
    by_id = pool.get("by_id", {})
    basics = {
        str(rec["name"]).lower()
        for rec in by_id.values()
        if str(rec.get("category", "")).lower() == "pokemon"
        and str(rec.get("stage", "")).lower() == "basic"
        and rec.get("name")
    }
    return basics or FALLBACK_BASIC_NAMES


def expand_deck(deck_path: Path, deck_key: str) -> list[str]:
    data = json.loads(deck_path.read_text(encoding="utf-8"))[deck_key]
    cards: list[str] = []
    for qty, name, _set, _num in data["cards"]:
        cards.extend([name] * int(qty))
    return cards


def run_opening_hand_drill(deck_cards: list[str], seed: int = 1, trials: int = 500) -> dict:
    """Measure basic-free mulligan odds and sample a 7-card hand + 6 Prizes."""
    rng = random.Random(seed)
    basic_names = _load_basic_pokemon_names()
    mulligans = 0
    for _ in range(trials):
        shuffled = deck_cards[:]
        rng.shuffle(shuffled)
        hand = shuffled[:7]
        if not any(c.lower() in basic_names for c in hand):
            mulligans += 1

    sample = deck_cards[:]
    rng.shuffle(sample)
    hand = sample[:7]
    prizes = sample[7:13]
    return {
        "mulligan_rate_pct": round(100.0 * mulligans / max(1, trials), 1),
        "sample_hand": sorted(hand),
        "sample_prizes_hidden_check": sorted(prizes),
    }
