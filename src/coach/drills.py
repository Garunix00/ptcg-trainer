from __future__ import annotations

import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent


def expand_deck(deck_path: Path, deck_key: str) -> list[str]:
    data = json.loads(deck_path.read_text(encoding="utf-8-sig"))[deck_key]
    cards: list[str] = []
    for qty, name, _set, _num in data["cards"]:
        cards.extend([name] * int(qty))
    return cards


def run_opening_hand_drill(deck_cards: list[str], seed: int = 1, trials: int = 500) -> dict:
    """Measure basic-free mulligan odds and sample a 7-card hand + 6 Prizes."""
    rng = random.Random(seed)
    mulligans = 0
    for _ in range(trials):
        shuffled = deck_cards[:]
        rng.shuffle(shuffled)
        hand = shuffled[:7]
        if not any(c in {"Dreepy", "Riolu", "N's Zorua", "Makuhita", "Solrock", "Lunatone", "Budew", "Dunsparce", "Munkidori", "Fezandipiti ex", "Meowth ex", "Shaymin", "Pecharunt ex", "Tatsugiri", "Yveltal", "N's Darumaka", "N's Reshiram", "N's Zekrom"} for c in hand):
            mulligans += 1

    # Single sample hand + prize cards for prize-checking practice
    sample = deck_cards[:]
    rng.shuffle(sample)
    hand = sample[:7]
    prizes = sample[7:13]
    return {
        "mulligan_rate_pct": round(100.0 * mulligans / max(1, trials), 1),
        "sample_hand": sorted(hand),
        "sample_prizes_hidden_check": sorted(prizes),
    }
