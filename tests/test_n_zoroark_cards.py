import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.cards.n_zoroark_cards import (
    N_ZOROARK_CARD_SPECS,
    BenchPokemon,
    binding_mochi_bonus,
    cyrano_targets,
    heros_cape_hp,
    irritated_outburst_damage,
    n_castle_retreat_cost,
    n_pp_up_attach,
    night_joker_damage,
    subjugating_chains_swap,
    zoroark_trade_draw,
)


def test_n_zoroark_specs_registered() -> None:
    assert "N's Zoroark ex" in N_ZOROARK_CARD_SPECS
    assert N_ZOROARK_CARD_SPECS["N's Zoroark ex"].hp == 280
    assert N_ZOROARK_CARD_SPECS["Pecharunt ex"].prizes == 2


def test_trade_once_per_turn() -> None:
    hand = ["Ultra Ball", "Boss's Orders", "Energy"]
    next_hand, drawn, used = zoroark_trade_draw(hand, 0, False)
    assert used is True
    assert len(drawn) == 2
    assert len(next_hand) == 4

    same_hand, drawn2, used2 = zoroark_trade_draw(next_hand, 0, used)
    assert used2 is True
    assert drawn2 == []
    assert same_hand == next_hand


def test_night_joker_copies_bench_n_attack() -> None:
    bench = [
        BenchPokemon("N's Reshiram", is_n_pokemon=True, attacks={"Flame Pillar": 170}),
        BenchPokemon("Munkidori", is_n_pokemon=False, attacks={"Adrena-Brain": 0}),
    ]
    assert night_joker_damage(bench, "Flame Pillar") == 170
    assert night_joker_damage(bench, "Adrena-Brain") == 0


def test_n_pp_up_requires_n_pokemon_on_bench() -> None:
    bench = [
        BenchPokemon("Fezandipiti ex", is_n_pokemon=False),
        BenchPokemon("N's Zekrom", is_n_pokemon=True),
    ]
    discard = ["Basic Darkness Energy", "Basic Fire Energy"]
    rem, ok = n_pp_up_attach(discard, bench, 0)
    assert ok is False
    assert rem == discard

    rem2, ok2 = n_pp_up_attach(discard, bench, 1)
    assert ok2 is True
    assert rem2 == ["Basic Fire Energy"]
    assert bench[1].attached_energies == ["Basic Darkness Energy"]


def test_n_castle_and_heros_cape_and_binding_mochi() -> None:
    assert n_castle_retreat_cost(2, True, True) == 0
    assert n_castle_retreat_cost(2, False, True) == 2
    assert heros_cape_hp(280, tool_suppressed=False) == 380
    assert heros_cape_hp(280, tool_suppressed=True) == 280
    assert binding_mochi_bonus(True) == 40
    assert binding_mochi_bonus(False) == 0


def test_subjugating_chains_and_irritated_outburst() -> None:
    active = BenchPokemon("Pecharunt ex", is_ex=True, hp=190)
    bench = [
        BenchPokemon("Pecharunt ex", is_ex=True, hp=190),
        BenchPokemon("N's Zoroark ex", is_n_pokemon=True, is_ex=True, hp=280),
    ]
    blocked_active, _, info_blocked, used = subjugating_chains_swap(active, bench, 0, False)
    assert info_blocked["poisoned"] is False
    assert used is False

    new_active, next_bench, info, used2 = subjugating_chains_swap(active, bench, 1, False)
    assert used2 is True
    assert info["poisoned"] is True
    assert new_active.name == "N's Zoroark ex"
    assert next_bench[1].name == "Pecharunt ex"
    assert irritated_outburst_damage(4) == 240


def test_cyrano_filters_ex_up_to_three() -> None:
    deck = [
        {"name": "N's Zoroark ex", "is_ex": True},
        {"name": "Fezandipiti ex", "is_ex": True},
        {"name": "Pecharunt ex", "is_ex": True},
        {"name": "Meowth ex", "is_ex": True},
        {"name": "N's Zorua", "is_ex": False},
    ]
    picks = cyrano_targets(deck)
    assert len(picks) == 3
    assert all(p["is_ex"] for p in picks)
