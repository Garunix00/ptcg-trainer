from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class CardSpec:
    name: str
    tcgdex_id: str
    category: str  # "Pokemon" | "Trainer"
    subtype: str   # "Basic" | "Stage 1" | "Stage 2" | "Mega ex" | "Item" | "Supporter" | "Tool" | "Stadium"
    regulation_mark: str
    hp: int = 0
    prizes: int = 0
    retreat: int = 0
    abilities: tuple[str, ...] = ()
    attacks: tuple[str, ...] = ()


# Verified from data/tcgdex_cache/stage2_todo_cards.json (TCGdex EN)
STAGE2_CARD_SPECS: dict[str, CardSpec] = {
    "Air Balloon": CardSpec("Air Balloon", "me02.5-181", "Trainer", "Tool", "I"),
    "Crushing Hammer": CardSpec("Crushing Hammer", "me05-105", "Trainer", "Item", "J"),
    "Fighting Gong": CardSpec("Fighting Gong", "me02.5-187", "Trainer", "Item", "I"),
    "Gravity Mountain": CardSpec("Gravity Mountain", "sv08-250", "Trainer", "Stadium", "H"),
    "Hariyama": CardSpec("Hariyama", "me01-073", "Pokemon", "Stage 1", "I", hp=150, prizes=1, retreat=3, abilities=("Heave-Ho Catcher",), attacks=("Wild Press",)),
    "Judge": CardSpec("Judge", "me03-076", "Trainer", "Supporter", "J"),
    "Lillie's Determination": CardSpec("Lillie's Determination", "me02.5-192", "Trainer", "Supporter", "I"),
    "Lunatone": CardSpec("Lunatone", "me02.5-105", "Pokemon", "Basic", "I", hp=110, prizes=1, retreat=1, abilities=("Lunar Cycle",), attacks=("Power Gem",)),
    "Makuhita": CardSpec("Makuhita", "me01-072", "Pokemon", "Basic", "I", hp=80, prizes=1, retreat=2, attacks=("Corkscrew Punch", "Confront")),
    "Mega Lucario ex": CardSpec("Mega Lucario ex", "me01-188", "Pokemon", "Mega ex", "I", hp=340, prizes=3, retreat=2, attacks=("Aura Jab", "Mega Brave")),
    "Meowth ex": CardSpec("Meowth ex", "me03-121", "Pokemon", "Basic", "J", hp=170, prizes=2, retreat=1, abilities=("Last-Ditch Catch",), attacks=("Tuck Tail",)),
    "Poké Pad": CardSpec("Poké Pad", "me02.5-198", "Trainer", "Item", "J"),
    "Premium Power Pro": CardSpec("Premium Power Pro", "me02.5-199", "Trainer", "Item", "I"),
    "Riolu": CardSpec("Riolu", "me02.5-112", "Pokemon", "Basic", "I", hp=70, prizes=1, retreat=1, attacks=("Accelerating Stab",)),
    "Risky Ruins": CardSpec("Risky Ruins", "me01-127", "Trainer", "Stadium", "I"),
    "Rosa's Encouragement": CardSpec("Rosa's Encouragement", "me03-123", "Trainer", "Supporter", "J"),
    "Shaymin": CardSpec("Shaymin", "sv10-185", "Pokemon", "Basic", "I", hp=80, prizes=1, retreat=1, abilities=("Flower Curtain",), attacks=("Smash Kick",)),
    "Solrock": CardSpec("Solrock", "me02.5-106", "Pokemon", "Basic", "I", hp=110, prizes=1, retreat=1, attacks=("Cosmic Beam",)),
    "Switch": CardSpec("Switch", "me01-130", "Trainer", "Item", "I"),
    "Wally's Compassion": CardSpec("Wally's Compassion", "me01-186", "Trainer", "Supporter", "I"),
}


# ── Pure effect helpers (100% deterministic & unit-testable) ──────────────────

def air_balloon_retreat_cost(base_retreat: int) -> int:
    """Air Balloon: Retreat Cost is {C}{C} less (minimum 0)."""
    return max(0, base_retreat - 2)


def crushing_hammer_discard_energy(coin_flip_heads: bool, target_energies: list[str]) -> list[str]:
    """Crushing Hammer: If heads, discard 1 Energy from opponent's Pokemon."""
    if not coin_flip_heads or not target_energies:
        return list(target_energies)
    return list(target_energies[1:])


def fighting_gong_valid_targets(deck_cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fighting Gong: Basic {F} Energy card OR Basic {F} Pokemon."""
    return [
        c for c in deck_cards
        if (c.get("category") == "Energy" and c.get("is_basic") and c.get("type") == "Fighting")
        or (c.get("category") == "Pokemon" and c.get("stage") == "Basic" and c.get("type") == "Fighting")
    ]


def gravity_mountain_effective_hp(base_hp: int, stage: str) -> int:
    """Gravity Mountain: Each Stage 2 Pokemon in play gets -30 HP."""
    return max(10, base_hp - 30) if stage == "Stage 2" else base_hp


def lillies_determination_draw_count(prizes_remaining: int) -> int:
    """Lillie's Determination: Draw 6 cards; if exactly 6 Prizes left, draw 8 instead."""
    return 8 if prizes_remaining == 6 else 6


def lunar_cycle_can_use(has_solrock_in_play: bool, hand: list[str], used_this_turn: bool) -> bool:
    """Lunatone's Lunar Cycle: Requires Solrock, discard 1 Basic {F} Energy from hand, once/turn."""
    return has_solrock_in_play and not used_this_turn and "Basic Fighting Energy" in hand


def mega_brave_damage(base: int = 270, premium_power_pro_count: int = 0, used_last_turn: bool = False) -> tuple[int, bool]:
    """Mega Lucario ex Mega Brave: 270 dmg (+30 per Premium Power Pro); can't use next turn."""
    if used_last_turn:
        return 0, False
    return base + 30 * premium_power_pro_count, True


def aura_jab_attach_energy(discard_pile: list[str], max_attach: int = 3) -> tuple[list[str], list[str]]:
    """Mega Lucario ex Aura Jab: Attach up to 3 Basic {F} Energy from discard to Benched Pokemon."""
    attached: list[str] = []
    remaining: list[str] = []
    for card in discard_pile:
        if card == "Basic Fighting Energy" and len(attached) < max_attach:
            attached.append(card)
        else:
            remaining.append(card)
    return attached, remaining


def poke_pad_valid_targets(deck_cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Poké Pad: Search deck for a Pokemon that doesn't have a Rule Box."""
    return [c for c in deck_cards if c.get("category") == "Pokemon" and not c.get("has_rule_box", False)]


def premium_power_pro_bonus(attacker_type: str, copies_played: int) -> int:
    """Premium Power Pro: +30 damage per copy for {F} Pokemon this turn."""
    return 30 * max(0, copies_played) if attacker_type == "Fighting" else 0


def risky_ruins_counters(benched_stage: str, pokemon_type: str) -> int:
    """Risky Ruins: When any player benches a Basic non-{D} Pokemon, place 2 damage counters."""
    if benched_stage == "Basic" and pokemon_type != "Darkness":
        return 2
    return 0


def rosas_encouragement_can_use(your_prizes_left: int, opp_prizes_left: int) -> bool:
    """Rosa's Encouragement: Only usable if you have MORE Prize cards remaining than opponent."""
    return your_prizes_left > opp_prizes_left


def shaymin_flower_curtain_blocks(is_benched: bool, has_rule_box: bool) -> bool:
    """Shaymin's Flower Curtain: Prevents attack damage to Benched Pokemon without a Rule Box."""
    return is_benched and not has_rule_box


def solrock_cosmic_beam_damage(has_lunatone__on_bench: bool) -> int:
    """Solrock's Cosmic Beam: 70 dmg (ignores Weakness/Resistance) only if Lunatone is on Bench."""
    return 70 if has_lunatone_on_bench else 0


def wallys_compassion_heal(is_mega_ex: bool, current_damage: int, attached_energies: list[str]) -> tuple[int, list[str]]:
    """Wally's Compassion: Heal all damage from 1 Mega ex; if healed, return all attached Energy to hand."""
    if not is_mega_ex or current_damage <= 0:
        return current_damage, []
    return 0, list(attached_energies)
