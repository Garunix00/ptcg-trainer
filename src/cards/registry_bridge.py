from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from ptcg.core.card_registry import CardRegistry

REPRINT_ALIASES: dict[str, list[str]] = {
    "Dragapult ex": ["TWM-200", "TWM-130"],
    "Budew": ["PRE-004", "ASC-016"],
    "Fezandipiti ex": ["SFA-092", "ASC-142"],
    "Boss's Orders": ["PAL-265", "MEG-114"],
    "Ultra Ball": ["PAF-091", "MEG-131"],
    "Night Stretcher": ["SFA-061", "ASC-196"],
    "Judge": ["SVI-176", "POR-076"],
    "Lillie's Determination": ["MEG-119"],
    "Basic Fire Energy": ["SVE-002", "MEE-010"],
    "Basic Psychic Energy": ["SVE-005", "MEE-013"],
    "Basic Darkness Energy": ["SVE-007", "MEE-015"],
    "Basic Fighting Energy": ["SVE-006", "MEE-014"],
}


@dataclass
class CoverageReport:
    deck_name: str
    total_cards: int
    resolved_entries: int
    todo_entries: list[str]
    legal_to_play: bool


def build_coverage_report(deck_key: str, format_path: Path | None = None) -> CoverageReport:
    registry = CardRegistry()
    registry._ensure_loaded()
    known_ids = set(getattr(registry, "_cards", {}).keys())
    known_lower = {k.lower() for k in known_ids}

    decks = json.loads(
        (ROOT / "config" / "decks" / "stage2_matchup.json").read_text(encoding="utf-8-sig")
    )
    deck = decks[deck_key]
    total_cards = sum(int(c[0]) for c in deck["cards"])

    resolved = 0
    todos: list[str] = []
    for qty, name, set_code, num in deck["cards"]:
        candidates = [f"{set_code}-{num.zfill(3)}"] + REPRINT_ALIASES.get(name, [])
        matched = any(
            c.lower() in known_lower or name.lower() in k
            for c in candidates
            for k in [c.lower()] + list(known_lower)
        )
        if matched:
            resolved += 1
        else:
            todos.append(f"{qty}x {name} ({set_code} {num})")

    format_ok = True
    if format_path is not None:
        fmt = json.loads(format_path.read_text(encoding="utf-8-sig"))
        format_ok = fmt.get("status") == "OFFICIAL"

    return CoverageReport(
        deck_name=deck["archetype"],
        total_cards=total_cards,
        resolved_entries=resolved,
        todo_entries=todos,
        legal_to_play=format_ok and len(todos) == 0,
    )
