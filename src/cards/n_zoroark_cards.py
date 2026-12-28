from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.cards.stage2_cards import CardSpec


N_ZOROARK_CARD_SPECS: dict[str, CardSpec] = {
    "N's Zorua": CardSpec("N's Zorua", "JTG-097", "Pokemon", "Basic", "I", hp=70, prizes=1, retreat=1),
    "N's Zoroark ex": CardSpec(
        "N's Zoroark ex",
        "JTG-098",
        "Pokemon",
        "Stage 1 ex",
        "I",
        hp=280,
        prizes=2,
        retreat=2,
        abilities=("Trade",),
        attacks=("Night Joker",),
    ),
    "N's Zekrom": CardSpec("N's Zekrom", "ASC-155", "Pokemon", "Basic", "I", prizes=1),
    "N's Darumaka": CardSpec("N's Darumaka", "JTG-026", "Pokemon", "Basic", "I", prizes=1),
    "N's Darmanitan": CardSpec("N's Darmanitan", "JTG-027", "Pokemon", "Stage 1", "I", prizes=1),
    "N's Reshiram": CardSpec("N's Reshiram", "JTG-116", "Pokemon", "Basic", "I", prizes=1),
    "Yveltal": CardSpec("Yveltal", "MEG-088", "Pokemon", "Basic", "I", prizes=1),
    "Tatsugiri": CardSpec("Tatsugiri", "TWM-131", "Pokemon", "Basic", "H", prizes=1),
    "Munkidori": CardSpec("Munkidori", "TWM-095", "Pokemon", "Basic", "H", prizes=1),
    "Pecharunt ex": CardSpec(
        "Pecharunt ex",
        "SFA-039",
        "Pokemon",
        "Basic ex",
        "H",
        hp=190,
        prizes=2,
        retreat=1,
        abilities=("Subjugating Chains",),
        attacks=("Irritated Outburst",),
    ),
    "Meowth ex": CardSpec("Meowth ex", "POR-062", "Pokemon", "Basic ex", "J", prizes=2),
    "Fezandipiti ex": CardSpec("Fezandipiti ex", "ASC-142", "Pokemon", "Basic ex", "I", prizes=2),
    "Cyrano": CardSpec("Cyrano", "SSP-170", "Trainer", "Supporter", "H"),
    "Team Rocket's Petrel": CardSpec("Team Rocket's Petrel", "DRI-176", "Trainer", "Supporter", "I"),
    "Black Belt's Training": CardSpec("Black Belt's Training", "JTG-143", "Trainer", "Supporter", "I"),
    "Buddy-Buddy Poffin": CardSpec("Buddy-Buddy Poffin", "TEF-144", "Trainer", "Item", "H"),
    "N's PP Up": CardSpec("N's PP Up", "JTG-153", "Trainer", "Item", "I"),
    "Special Red Card": CardSpec("Special Red Card", "CRI-082", "Trainer", "Item", "J"),
    "Binding Mochi": CardSpec("Binding Mochi", "PRE-095", "Trainer", "Tool", "I"),
    "Hero's Cape": CardSpec("Hero's Cape", "TEF-152", "Trainer", "Tool", "H"),
    "N's Castle": CardSpec("N's Castle", "JTG-152", "Trainer", "Stadium", "I"),
}


@dataclass
class BenchPokemon:
    name: str
    is_n_pokemon: bool = False
    is_ex: bool = False
    hp: int = 100
    damage_counters: int = 0
    attached_energies: list[str] | None = None
    attacks: dict[str, int] | None = None

    def __post_init__(self) -> None:
        if self.attached_energies is None:
            self.attached_energies = []
        if self.attacks is None:
            self.attacks = {}


def zoroark_trade_draw(hand: list[str], discard_index: int, used_this_turn: bool) -> tuple[list[str], list[str], bool]:
    """Trade: discard 1 card from hand to draw 2 placeholder tokens (once per turn)."""
    if used_this_turn or not (0 <= discard_index < len(hand)):
        return list(hand), [], used_this_turn
    next_hand = list(hand)
    next_hand.pop(discard_index)
    drawn = ["DECK_DRAW_1", "DECK_DRAW_2"]
    next_hand.extend(drawn)
    return next_hand, drawn, True


def night_joker_damage(bench: list[BenchPokemon], attack_name: str) -> int:
    """Night Joker: copy damage of a named attack from a Benched N's Pokemon."""
    for mon in bench:
        if mon.is_n_pokemon and mon.attacks and attack_name in mon.attacks:
            return int(mon.attacks[attack_name])
    return 0


def n_pp_up_attach(
    discard_pile: list[str],
    bench: list[BenchPokemon],
    target_index: int,
    energy_name: str = "Basic Darkness Energy",
) -> tuple[list[str], bool]:
    """N's PP Up: attach 1 Basic Energy from discard to a Benched N's Pokemon."""
    if not (0 <= target_index < len(bench)):
        return list(discard_pile), False
    target = bench[target_index]
    if not target.is_n_pokemon or energy_name not in discard_pile:
        return list(discard_pile), False
    next_discard = list(discard_pile)
    next_discard.remove(energy_name)
    target.attached_energies.append(energy_name)
    return next_discard, True


def n_castle_retreat_cost(base_retreat: int, is_n_pokemon: bool, stadium_active: bool) -> int:
    """N's Castle: N's Pokemon in play have 0 Retreat Cost while active."""
    if stadium_active and is_n_pokemon:
        return 0
    return base_retreat


def subjugating_chains_swap(
    active: BenchPokemon,
    bench: list[BenchPokemon],
    bench_index: int,
    used_this_turn: bool,
) -> tuple[BenchPokemon, list[BenchPokemon], dict[str, Any], bool]:
    """Subjugating Chains: swap Benched non-Pecharunt ex to Active and Poison it."""
    if used_this_turn or not (0 <= bench_index < len(bench)):
        return active, list(bench), {"poisoned": False}, used_this_turn
    candidate = bench[bench_index]
    if candidate.name == "Pecharunt ex":
        return active, list(bench), {"poisoned": False}, used_this_turn
    next_bench = list(bench)
    next_bench[bench_index] = active
    return candidate, next_bench, {"poisoned": True, "target": candidate.name}, True


def irritated_outburst_damage(opp_prizes_taken: int) -> int:
    """Irritated Outburst: 60x damage for each Prize card your opponent has taken."""
    return 60 * max(0, min(6, opp_prizes_taken))


def binding_mochi_bonus(is_poisoned: bool) -> int:
    """Binding Mochi: +40 damage to opponent's Active while attached Pokemon is Poisoned."""
    return 40 if is_poisoned else 0


def heros_cape_hp(base_hp: int, tool_suppressed: bool = False) -> int:
    """Hero's Cape: +100 HP unless suppressed (e.g., Jamming Tower)."""
    return base_hp if tool_suppressed else base_hp + 100


def cyrano_targets(deck_cards: list[dict[str, Any]], limit: int = 3) -> list[dict[str, Any]]:
    """Cyrano: search deck for up to 3 Pokemon ex."""
    matches = [c for c in deck_cards if c.get("is_ex")]
    return matches[: max(0, min(3, limit))]
