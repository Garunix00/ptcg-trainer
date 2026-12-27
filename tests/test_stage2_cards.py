import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.cards.stage2_cards import (
    STAGE2_CARD_SPECS,
    air_balloon_retreat_cost,
    aura_jab_attach_energy,
    crushing_hammer_discard_energy,
    fighting_gong_valid_targets,
    gravity_mountain_effective_hp,
    lillies_determination_draw_count,
    lunar_cycle_can_use,
    mega_brave_damage,
    poke_pad_valid_targets,
    premium_power_pro_bonus,
    risky_ruins_counters,
    rosas_encouragement_can_use,
    shaymin_flower_curtain_blocks,
    solrock_cosmic_beam_damage,
    wallys_compassion_heal,
)


def test_all_20_stage2_cards_registered() -> None:
    assert len(STAGE2_CARD_SPECS) == 20
    assert STAGE2_CARD_SPECS["Mega Lucario ex"].prizes == 3
    assert STAGE2_CARD_SPECS["Mega Lucario ex"].hp == 340


def test_air_balloon_reduces_retreat_cost() -> None:
    assert air_balloon_retreat_cost(3) == 1
    assert air_balloon_retreat_cost(2) == 0
    assert air_balloon_retreat_cost(1) == 0


def test_crushing_hammer_coin_flip() -> None:
    energies = ["Basic Fire Energy", "Basic Psychic Energy"]
    assert crushing_hammer_discard_energy(True, energies) == ["Basic Psychic Energy"]
    assert crushing_hammer_discard_energy(False, energies) == energies


def test_fighting_gong_filters_basic_fighting_only() -> None:
    deck = [
        {"name": "Riolu", "category": "Pokemon", "stage": "Basic", "type": "Fighting"},
        {"name": "Mega Lucario ex", "category": "Pokemon", "stage": "Stage 1", "type": "Fighting"},
        {"name": "Basic Fighting Energy", "category": "Energy", "is_basic": True, "type": "Fighting"},
        {"name": "Dreepy", "category": "Pokemon", "stage": "Basic", "type": "Psychic"},
    ]
    hits = [c["name"] for c in fighting_gong_valid_targets(deck)]
    assert hits == ["Riolu", "Basic Fighting Energy"]


def test_gravity_mountain_reduces_stage2_hp_only() -> None:
    assert gravity_mountain_effective_hp(320, "Stage 2") == 290
    assert gravity_mountain_effective_hp(340, "Basic") == 340


def test_lillies_determination_draw_count() -> None:
    assert lillies_determination_draw_count(6) == 8
    assert lillies_determination_draw_count(5) == 6
    assert lillies_determination_draw_count(1) == 6


def test_lunar_cycle_requirements() -> None:
    assert lunar_cycle_can_use(True, ["Basic Fighting Energy"], False) is True
    assert lunar_cycle_can_use(False, ["Basic Fighting Energy"], False) is False
    assert lunar_cycle_can_use(True, ["Basic Fire Energy"], False) is False
    assert lunar_cycle_can_use(True, ["Basic Fighting Energy"], True) is False


def test_mega_lucario_attacks_and_premium_power_pro() -> None:
    assert mega_brave_damage(270, premium_power_pro_count=1, used_last_turn=False) == (300, True)
    assert mega_brave_damage(270, premium_power_pro_count=0, used_last_turn=True) == (0, False)
    assert premium_power_pro_bonus("Fighting", 2) == 60
    assert premium_power_pro_bonus("Dragon", 2) == 0

    discard = ["Basic Fighting Energy", "Basic Fighting Energy", "Basic Fighting Energy", "Basic Fighting Energy", "Switch"]
    attached, left = aura_jab_attach_energy(discard, max_attach=3)
    assert len(attached) == 3
    assert left == ["Basic Fighting Energy", "Switch"]


def test_poke_pad_excludes_rule_box() -> None:
    deck = [
        {"name": "Riolu", "category": "Pokemon", "has_rule_box": False},
        {"name": "Dragapult ex", "category": "Pokemon", "has_rule_box": True},
    ]
    assert [c["name"] for c in poke_pad_valid_targets(deck)] == ["Riolu"]


def test_risky_ruins_counters_non_darkness_basics_only() -> None:
    assert risky_ruins_counters("Basic", "Fighting") == 2
    assert risky_ruins_counters("Basic", "Darkness") == 0
    assert risky_ruins_counters("Stage 1", "Fighting") == 0


def test_rosas_encouragement_prize_condition() -> None:
    assert rosas_encouragement_can_use(5, 3) is True
    assert rosas_encouragement_can_use(3, 3) is False
    assert rosas_encouragement_can_use(2, 4) is False


def test_shaymin_flower_curtain() -> None:
    assert shaymin_flower_curtain_blocks(is_benched=True, has_rule_box=False) is True
    assert shaymin_flower_curtain_blocks(is_benched=True, has_rule_box=True) is False
    assert shaymin_flower_curtain_blocks(is_benched=False, has_rule_box=False) is False


def test_solrock_cosmic_beam_requires_lunatone() -> None:
    assert solrock_cosmic_beam_damage(True) == 70
    assert solrock_cosmic_beam_damage(False) == 0


def test_wallys_compassion_heals_mega_and_returns_energy() -> None:
    dmg, returned = wallys_compassion_heal(True, 180, ["Basic Fighting Energy", "Basic Fighting Energy"])
    assert dmg == 0
    assert len(returned) == 2

    dmg2, returned2 = wallys_compassion_heal(False, 180, ["Basic Fighting Energy"])
    assert dmg2 == 180
    assert returned2 == []
