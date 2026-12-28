import json
import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from src.cards.plugin_loader import register_trainer_cards

register_trainer_cards()

from ptcg.core.action import (
    AttackAction,
    DiscardStadiumAction,
    EvolvePokemonAction,
    UseAbilityAction,
    UseItemAction,
    UseSupporterAction,
    UseToolAction,
)
from ptcg.core.card_registry import registry
from ptcg.core.deck import Deck
from ptcg.core.enums import CardPosition, CardType, PlayerId, PokemonPosition
from ptcg.core.envs import PokemonTCG
from ptcg.core.exceptions import GameTermination
from ptcg.core.player import Player
from ptcg.core.state import State
from ptcg.utils.utils import get_effective_retreat_cost, next_turn, switch_pokemon
from src.cards.registry_bridge import build_coverage_report


def _make_state(
    p1_active=None,
    p1_bench=None,
    p1_hand=None,
    p1_left=None,
    p1_discard=None,
    p1_prize=None,
    p2_active=None,
    p2_bench=None,
    p2_hand=None,
    p2_left=None,
    p2_discard=None,
    p2_prize=None,
    stadium=None,
    seed=42,
):
    dummy = registry.get("SVE-006")
    p1 = Player(Deck([dummy() for _ in range(60)]))
    p2 = Player(Deck([dummy() for _ in range(60)]))
    p1.id = PlayerId.PLAYER1
    p2.id = PlayerId.PLAYER2

    def _place(player, active, bench, hand, left, discard, prize):
        player.active = list(active or [])
        player.bench = list(bench or [])
        player.hand = list(hand or [])
        player.left = list(left or [dummy() for _ in range(10)])
        player.discard = list(discard or [])
        player.prize = list(prize or [dummy() for _ in range(6)])
        for idx, c in enumerate(player.active, 1):
            c.position = PokemonPosition.ACTIVE
            c.cardPosition = CardPosition.ACTIVE
            c.index = idx
        for idx, c in enumerate(player.bench, 1):
            c.position = PokemonPosition.BENCH
            c.cardPosition = CardPosition.BENCH
            c.index = idx
        for idx, c in enumerate(player.hand, 1):
            c.cardPosition = CardPosition.HAND
            c.index = idx
        for idx, c in enumerate(player.left, 1):
            c.cardPosition = CardPosition.LEFT
            c.index = idx
        for idx, c in enumerate(player.discard, 1):
            c.cardPosition = CardPosition.DISCARD
            c.index = idx
        for idx, c in enumerate(player.prize, 1):
            c.cardPosition = CardPosition.PRIZE
            c.index = idx
        player.firstTurn = False
        player.supporterPlayedTurn = False
        player.energyPlayedTurn = False
        player.stadiumPlayedTurn = False
        player.fighting_damage_bonus = 0

    _place(p1, p1_active, p1_bench, p1_hand, p1_left, p1_discard, p1_prize)
    _place(p2, p2_active, p2_bench, p2_hand, p2_left, p2_discard, p2_prize)
    state = State(p1, p2, rng=random.Random(seed))
    state.turn = PlayerId.PLAYER1
    state.stadium = list(stadium or [])
    return state


def _drive(gen, chooser=lambda avail: avail[0]):
    result = next(gen)
    while True:
        _obs, _reward, _done, info = result
        choice = chooser(info["raw_available_actions"])
        try:
            result = gen.send(choice)
        except StopIteration:
            return


def test_mega_lucario_three_prize_ko_and_evolution_damage_carryover() -> None:
    riolu = registry.get("ASC-112")()
    riolu.hp = 60  # Took 20 damage (e.g., from Risky Ruins)
    mega = registry.get("MEG-077")()
    bench = registry.get("MEG-075")()
    pult = registry.get("TWM-130")()
    pult.energy = [CardType.FIRE, CardType.PSYCHIC]

    st = _make_state(p1_active=[riolu], p1_bench=[bench], p1_hand=[mega], p2_active=[pult])
    list(mega.reduce_action(EvolvePokemonAction(PlayerId.PLAYER1, mega, riolu), st))

    # Evolution preserves 20 damage taken -> 340 - 20 = 320 HP remaining
    assert st.player1.active[0] is mega
    assert mega.hp == 320
    assert mega.prize == 3

    # Knocking out Mega Lucario ex grants 3 Prize cards (6 -> 3)
    mega.hp = 100
    st.turn = PlayerId.PLAYER2
    dive = [a for a in pult.get_actions(st) if a.attack.name == "Phantom Dive"][0]
    _drive(pult.reduce_action(dive, st))
    assert len(st.player2.prize) == 3

    # At 3 Prizes remaining, KOing Mega Lucario ex wins immediately
    mega2 = registry.get("MEG-077")()
    mega2.hp = 100
    pult2 = registry.get("TWM-130")()
    pult2.energy = [CardType.FIRE, CardType.PSYCHIC]
    st_win = _make_state(
        p1_active=[pult2],
        p1_prize=[registry.get("SVE-006")() for _ in range(3)],
        p2_active=[mega2],
        p2_bench=[registry.get("MEG-075")()],
    )
    dive2 = [a for a in pult2.get_actions(st_win) if a.attack.name == "Phantom Dive"][0]
    with pytest.raises(GameTermination):
        _drive(pult2.reduce_action(dive2, st_win))
    assert len(st_win.player1.prize) == 0


def test_mega_lucario_aura_jab_mega_brave_lock_and_premium_power_pro() -> None:
    mega = registry.get("MEG-077")()
    mega.energy = [CardType.FIGHTING, CardType.FIGHTING]
    bench_riolu = registry.get("ASC-112")()
    ppp1 = registry.get("MEG-124")()
    ppp2 = registry.get("MEG-124")()
    e1, e2, e3 = registry.get("SVE-006")(), registry.get("SVE-006")(), registry.get("SVE-006")()
    opp_pult = registry.get("TWM-130")()

    st = _make_state(
        p1_active=[mega],
        p1_bench=[bench_riolu],
        p1_hand=[ppp1, ppp2],
        p1_discard=[e1, e2, e3],
        p2_active=[opp_pult],
        p2_bench=[registry.get("TWM-130")(), registry.get("TWM-128")()],
    )

    # Play 2x Premium Power Pro (+60 Fighting damage) -> Mega Brave deals 270 + 60 = 330 (OHKOs 320 HP Dragapult ex!)
    ppp1.reduce_action(ppp1.get_actions(st)[0], st)
    ppp2.reduce_action(ppp2.get_actions(st)[0], st)
    assert st.player1.fighting_damage_bonus == 60

    brave = [a for a in mega.get_actions(st) if a.attack.name == "Mega Brave"][0]
    _drive(mega.reduce_action(brave, st))
    assert opp_pult not in st.player2.active
    assert len(st.player1.prize) == 4
    assert st.player1.fighting_damage_bonus == 0  # Reset after turn

    # Opponent passes -> back to Player 1's next turn -> Mega Brave is LOCKED, Aura Jab is legal
    next_turn(st)
    atk_names = [a.attack.name for a in mega.get_actions(st)]
    assert "Mega Brave" not in atk_names
    assert "Aura Jab" in atk_names

    # Switching Mega Lucario ex to Bench and back clears the Mega Brave lock
    switch_pokemon(mega, bench_riolu, st.player1)
    switch_pokemon(bench_riolu, mega, st.player1)
    atk_names_after_switch = [a.attack.name for a in mega.get_actions(st)]
    assert "Mega Brave" in atk_names_after_switch

    # Aura Jab deals 130 and attaches 3 Basic Fighting Energy from discard to Benched Riolu
    aura_jab = [a for a in mega.get_actions(st) if a.attack.name == "Aura Jab"][0]
    _drive(
        mega.reduce_action(aura_jab, st),
        chooser=lambda avail: max(avail, key=lambda a: len(a.chosen)),
    )
    assert len(bench_riolu.energy) == 3
    assert len(bench_riolu.attachment) == 3


def test_hariyama_gust_recoil_and_solrock_lunatone_engine() -> None:
    makuhita = registry.get("MEG-072")()
    hariyama = registry.get("MEG-073")()
    hariyama.energy = []
    makuhita.energy = [CardType.FIGHTING, CardType.FIGHTING, CardType.FIGHTING]
    opp_active = registry.get("TWM-128")()
    opp_bench = registry.get("TWM-130")()

    st = _make_state(
        p1_active=[makuhita],
        p1_hand=[hariyama],
        p2_active=[opp_active],
        p2_bench=[opp_bench],
    )

    # Evolving triggers Heave-Ho Catcher -> gusts Dragapult ex to Active
    _drive(
        hariyama.reduce_action(EvolvePokemonAction(PlayerId.PLAYER1, hariyama, makuhita), st),
        chooser=lambda avail: next((a for a in avail if a.chosen and a.chosen[0] is opp_bench), avail[0]),
    )
    assert st.player2.active[0] is opp_bench

    # Wild Press deals 210 to opponent and 70 recoil to Hariyama (150 -> 80)
    wild = [a for a in hariyama.get_actions(st) if a.attack.name == "Wild Press"][0]
    list(hariyama.reduce_action(wild, st))
    assert opp_bench.hp == 110
    assert hariyama.hp == 80

    # Solrock Cosmic Beam without Lunatone on Bench does 0 damage; with Lunatone does flat 70 (ignores Weakness!)
    sol = registry.get("MEG-075")()
    sol.energy = [CardType.FIGHTING]
    luna = registry.get("MEG-074")()
    opp_fez = registry.get("ASC-142")()  # Weak to Fighting!
    st_sol = _make_state(p1_active=[sol], p2_active=[opp_fez])
    beam = [a for a in sol.get_actions(st_sol) if a.attack.name == "Cosmic Beam"][0]
    list(sol.reduce_action(beam, st_sol))
    assert opp_fez.hp == 210  # Did nothing without Lunatone on bench

    st_sol2 = _make_state(
        p1_active=[sol],
        p1_bench=[luna],
        p1_hand=[registry.get("SVE-006")()],
        p2_active=[opp_fez],
    )
    # Lunatone Lunar Cycle discards Basic Fighting Energy and draws 3 cards
    lc_act = [a for a in luna.get_actions(st_sol2) if isinstance(a, UseAbilityAction)][0]
    _drive(luna.reduce_action(lc_act, st_sol2))
    assert len(st_sol2.player1.hand) == 3
    assert st_sol2.player1.onceUsedTurn.get("Lunar Cycle") is True

    # Cosmic Beam deals flat 70 (ignores Fezandipiti ex's Fighting Weakness -> 210 - 70 = 140)
    beam2 = [a for a in sol.get_actions(st_sol2) if a.attack.name == "Cosmic Beam"][0]
    list(sol.reduce_action(beam2, st_sol2))
    assert opp_fez.hp == 140


def test_wallys_compassion_fighting_gong_air_balloon_and_gravity_mountain() -> None:
    mega = registry.get("MEG-077")()
    mega.hp = 160  # Damaged
    e1, e2 = registry.get("SVE-006")(), registry.get("SVE-006")()
    balloon = registry.get("ASC-181")()
    wally = registry.get("MEG-132")()
    gong = registry.get("MEG-116")()
    riolu_deck = registry.get("ASC-112")()
    fez_deck = registry.get("ASC-142")()

    st = _make_state(
        p1_active=[mega],
        p1_hand=[balloon, wally, gong],
        p1_left=[fez_deck, riolu_deck],
        p2_active=[registry.get("TWM-130")()],
    )
    mega.attachment = [e1, e2]
    mega.energy = [CardType.FIGHTING, CardType.FIGHTING]

    # Attach Air Balloon -> Retreat Cost 2 -> 0
    ball_act = [a for a in balloon.get_actions(st) if isinstance(a, UseToolAction)][0]
    balloon.reduce_action(ball_act, st)
    assert get_effective_retreat_cost(mega, st) == []

    # Wally's Compassion heals Mega Lucario ex to 340, returns both Energies to hand, keeps Air Balloon attached!
    _drive(wally.reduce_action(wally.get_actions(st)[0], st))
    assert mega.hp == 340
    assert mega.energy == []
    assert balloon in mega.attachment
    assert e1 in st.player1.hand and e2 in st.player1.hand

    # Fighting Gong finds Basic Fighting Pokemon (Riolu), not Fezandipiti ex
    seen = []

    def _pick_riolu(avail):
        for a in avail:
            seen.extend(a.chosen)
        return next((a for a in avail if a.chosen and a.chosen[0] is riolu_deck), avail[0])

    _drive(gong.reduce_action(gong.get_actions(st)[0], st), chooser=_pick_riolu)
    assert riolu_deck in st.player1.hand
    assert fez_deck not in seen

    # Gravity Mountain reduces Stage 2 HP by 30 (Dragapult ex 320 -> 290), restores on discard, and KOs <=30 HP Stage 2
    gm = registry.get("SSP-177")()
    opp_pult = registry.get("TWM-130")()
    opp_pult_low = registry.get("TWM-130")()
    opp_pult_low.hp = 30  # 290 damage already on it -> Gravity Mountain immediately KOs it!
    st_gm = _make_state(
        p1_active=[registry.get("MEG-077")()],
        p1_hand=[gm],
        p2_active=[opp_pult],
        p2_bench=[opp_pult_low],
    )
    _drive(gm.reduce_action(gm.get_actions(st_gm)[0], st_gm))
    assert opp_pult.hp == 290
    assert opp_pult_low not in st_gm.player2.bench
    assert len(st_gm.player1.prize) == 4  # Took 2 prizes for Dragapult ex KO

    # Discarding Gravity Mountain restores +30 HP to surviving Dragapult ex
    list(gm.reduce_action(DiscardStadiumAction(gm.playedFrom, gm), st_gm))
    assert opp_pult.hp == 320


def test_stage2_matchup_both_decks_100_percent_playable_and_run_clean_games() -> None:
    fmt = ROOT / "config" / "formats" / "standard_2026_27.json"
    for key in ("dragapult_ex_las_vegas", "mega_lucario_hariyama_las_vegas"):
        rep = build_coverage_report(key, format_path=fmt)
        assert rep.legal_to_play is True, f"{key} not playable: {rep}"

    decks = json.loads((ROOT / "config" / "decks" / "stage2_matchup.json").read_text(encoding="utf-8"))
    d_pult = [f"{q} {n} {s} {num}" for q, n, s, num in decks["dragapult_ex_las_vegas"]["cards"]]
    d_lucario = [f"{q} {n} {s} {num}" for q, n, s, num in decks["mega_lucario_hariyama_las_vegas"]["cards"]]

    for seed in range(200, 206):
        rng = random.Random(seed)
        env = PokemonTCG(seed=seed, deck1=d_lucario, deck2=d_pult, record_game=False)
        _obs, _r, done, info = env.reset()
        steps = 0
        while not done and steps < 1200:
            avail = info["raw_available_actions"]
            assert avail, f"Empty actions at step {steps} (seed={seed})"
            _obs, _r, done, info = env.step(rng.choice(avail))
            steps += 1
        assert steps > 0
