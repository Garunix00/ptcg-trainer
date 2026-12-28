from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from ptcg.core.card import EnergyCard, PokemonCard, TrainerCard
from ptcg.core.card_registry import CardRegistry

# Exact H/I/J printing aliases where the card text is 100% identical to an implemented engine ID.
# Never put different Pok?mon printings here; only confirmed same-text alt-arts/reprints.
SAME_TEXT_PRINTING_ALIASES: dict[str, list[str]] = {
    "TWM-130": ["TWM-200"],   # Dragapult ex
    "ASC-016": ["PRE-004"],   # Budew
    "ASC-142": ["SFA-092"],   # Fezandipiti ex
    "MEG-119": ["ASC-192"],   # Lillie's Determination
}

# Trainers & Basic Energies where exact-name reprints across sets share identical rules text.
REPRINT_ALIASES: dict[str, list[str]] = {
    "Boss's Orders": ["PAL-265", "MEG-114"],
    "Ultra Ball": ["PAF-091", "MEG-131"],
    "Night Stretcher": ["SFA-061", "ASC-196"],
    "Switch": ["SVI-194", "MEG-130"],
    "Energy Switch": ["SVI-173", "MEG-115"],
    "Basic Fire Energy": ["SVE-002", "MEE-010"],
    "Basic Psychic Energy": ["SVE-005", "MEE-013"],
    "Basic Darkness Energy": ["SVE-007", "MEE-015"],
    "Basic Fighting Energy": ["SVE-006", "MEE-014"],
    "Basic Grass Energy": ["SVE-001", "MEE-009"],
    "Basic Water Energy": ["SVE-003", "MEE-011"],
    "Basic Lightning Energy": ["SVE-004", "MEE-012"],
    "Basic Metal Energy": ["SVE-008", "MEE-016"],
}


def normalize_engine_id(set_code: str, number: str) -> str:
    code = set_code.strip().upper()
    num = number.strip()
    if not code or not num:
        return ""
    padded = num.zfill(3) if num.isdigit() else num.upper()
    return f"{code}-{padded}"


def normalize_energy_name(name: str) -> str:
    low = name.strip().lower()
    if low.endswith(" energy") and not low.startswith("basic "):
        return f"basic {low}"
    return low


@lru_cache(maxsize=1)
def load_engine_catalog() -> tuple[set[str], set[str], dict[str, str]]:
    """Return (engine_ids_upper, trainer_and_energy_names_lower, id_to_category)."""
    ids_upper: set[str] = set()
    trainer_energy_names: set[str] = set()
    id_to_category: dict[str, str] = {}

    from src.cards.plugin_loader import register_trainer_cards

    register_trainer_cards()
    reg = CardRegistry()
    reg._ensure_loaded()
    for key, card_cls_or_obj in getattr(reg, "_cards", {}).items():
        cid = str(key).strip().upper()
        ids_upper.add(cid)
        try:
            obj = card_cls_or_obj() if isinstance(card_cls_or_obj, type) else card_cls_or_obj
        except Exception:
            continue
        card_name = str(getattr(obj, "name", "") or "").strip()
        if isinstance(obj, PokemonCard):
            id_to_category[cid] = "pokemon"
        elif isinstance(obj, TrainerCard):
            id_to_category[cid] = "trainer"
            if card_name:
                trainer_energy_names.add(card_name.lower())
        elif isinstance(obj, EnergyCard):
            id_to_category[cid] = "energy"
            if card_name:
                trainer_energy_names.add(normalize_energy_name(card_name))
                trainer_energy_names.add(card_name.lower())

    return ids_upper, trainer_energy_names, id_to_category


def card_exists_in_engine(name: str, set_code: str = "", number: str = "", category: str = "") -> bool:
    """Exact lookup into ptcg-engine without substring guessing."""
    ids_upper, trainer_energy_names, _ = load_engine_catalog()
    norm_id = normalize_engine_id(set_code, number)

    # 1. Exact ID match or confirmed same-text printing alias
    if norm_id:
        candidates = [norm_id] + SAME_TEXT_PRINTING_ALIASES.get(norm_id, [])
        if any(c.upper() in ids_upper for c in candidates):
            return True

    # 2. For Trainers and Basic Energies only, allow exact-name reprint lookup
    cat_low = category.strip().lower()
    low = name.strip().lower()
    norm_energy = normalize_energy_name(name)
    if cat_low != "pokemon":
        if low in trainer_energy_names or norm_energy in trainer_energy_names:
            return True
        for alias_name, alias_ids in REPRINT_ALIASES.items():
            if alias_name.lower() in (low, norm_energy):
                if any(a.upper() in ids_upper for a in alias_ids):
                    return True

    return False


@dataclass
class CoverageReport:
    deck_name: str
    total_cards: int
    resolved_entries: int
    engine_verified_entries: int
    todo_entries: list[str]
    unverified_engine_entries: list[str]
    legal_to_play: bool


def build_coverage_report(
    deck_key: str,
    format_path: Path | None = None,
    deck_file: Path | None = None,
) -> CoverageReport:
    deck_src = deck_file or (ROOT / "config" / "decks" / "stage2_matchup.json")
    decks = json.loads(deck_src.read_text(encoding="utf-8"))
    deck = decks[deck_key]
    total_cards = sum(int(c[0]) for c in deck["cards"])

    verified_names: set[str] = set()
    verified_path = ROOT / "src" / "cards" / "verified_cards.json"
    if verified_path.exists():
        for k in json.loads(verified_path.read_text(encoding="utf-8")):
            low = k.lower()
            verified_names.add(low)
            if low.startswith("basic ") and low.endswith(" energy"):
                verified_names.add(low.removeprefix("basic "))
    manifest_path = ROOT / "src" / "cards" / "stage2_manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for k, rec in manifest.items():
            if rec.get("implemented_in_engine") and rec.get("verified_by_unit_test"):
                verified_names.add(k.lower())

    resolved = 0
    verified_count = 0
    todos: list[str] = []
    unverified_engine: list[str] = []

    for qty, name, set_code, num in deck["cards"]:
        in_engine = card_exists_in_engine(name, set_code=set_code, number=num)
        if in_engine:
            resolved += 1
            if name.lower() in verified_names:
                verified_count += 1
            else:
                unverified_engine.append(f"{qty}x {name} ({set_code} {num})")
        else:
            todos.append(f"{qty}x {name} ({set_code} {num})")

    format_ok = True
    if format_path is not None:
        fmt = json.loads(format_path.read_text(encoding="utf-8"))
        format_ok = fmt.get("status") == "OFFICIAL"

    return CoverageReport(
        deck_name=deck["archetype"],
        total_cards=total_cards,
        resolved_entries=resolved,
        engine_verified_entries=verified_count,
        todo_entries=todos,
        unverified_engine_entries=unverified_engine,
        legal_to_play=format_ok and len(todos) == 0 and len(unverified_engine) == 0,
    )
