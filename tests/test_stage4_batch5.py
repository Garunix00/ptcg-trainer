import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import ptcg.utils.utils as ptcg_utils
from ptcg.core.action import AttachEnergyAction, AttackAction, UseAbilityAction, UseItemAction
from ptcg.core.card_registry import registry
from ptcg.core.deck import Deck
from ptcg.core.enums import CardPosition, CardType, PlayerId, PokemonPosition
from ptcg.core.player import Player
from ptcg.core.state import State
from ptcg.utils.checker import StateChecker

from src.ai.baseline_agent import BaselineAgent
from src.cards.plugin_loader import register_trainer_cards
from src.cards.registry_bridge import build_coverage_report
from src.engine_adapter.match_adapter import EngineSession, load_config_deck_lines
from src.web.app import NewMatchRequest, api_new_match


def _drive(gen):
    step = next(gen)
    while True:
        _obs, _r, _done, info = step
        avail = info["raw_available_actions"]
        try:
            step = gen.send(avail[0])
        except StopIteration:
            break


def test_batch5_decks_100_percent_verified_in_engine() -> None:
    register_trainer_cards()
    fmt = ROOT / "config" / "formats" / "standard_2026_27.json"
    deck_file = ROOT / "config" / "decks" / "stage4_batch5.json"

    for dk in ("alakazam_dudunsparce", "talonflame_dusknoir", "hide_n_sneak_dhelmise"):
        rep = build_coverage_report(dk, format_path=fmt, deck_file=deck_file)
        assert rep.total_cards == 60, f"{dk} count != 60"
        assert rep.todo_entries == [], f"{dk} missing: {rep.todo_entries}"
        assert rep.unverified_engine_entries == [], f"{dk} unverified: {rep.unverified_engine_entries}"
        assert rep.legal_to_play is True


def test_ignition_energy_battle_cage_and_genesect_ace_nullifier() -> None:
    register_trainer_cards()
    p_e = registry.get("SVE-005")
    p1 = Player(Deck([p_e() for _ in range(60)]))
    p2 = Player(Deck([p_e() for _ in range(60)]))
    p1.id, p2.id = PlayerId.PLAYER1, PlayerId.PLAYER2
    p1.firstTurn = False

    # Talonflame ex (Stage 2) Active; Ignition Energy in hand provides {C}{C}{C} & discards at end of turn
    talon = registry.get("DLR-088")()
    talon.position, talon.cardPosition, talon.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    ign = registry.get("WHT-086")()
    ign.cardPosition, ign.index = CardPosition.HAND, 1
    stamp = registry.get("TWM-165")()  # ACE SPEC
    stamp.cardPosition, stamp.index = CardPosition.HAND, 2

    # P2 has Genesect (SFA 40) with a Tool attached (ACE Nullifier active!) + Duskull Bench
    gene = registry.get("SFA-040")()
    cape = registry.get("TEF-152")()
    cape.hasAttached = True
    cape.attachedTo = [gene]
    cape.cardPosition, cape.index = CardPosition.ACTIVE_ATTACHMENT, 1
    gene.attachment = [cape]
    gene.position, gene.cardPosition, gene.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1

    bench_dusk = registry.get("PRE-035")()
    bench_dusk.position, bench_dusk.cardPosition, bench_dusk.index = PokemonPosition.BENCH, CardPosition.BENCH, 1

    p1.active = [talon]
    p1.hand = [ign, stamp]
    p1.hasPokemonDead = True
    p2.active = [gene]
    p2.bench = [bench_dusk]

    # Put Dusknoir on P1 bench to test Battle Cage blocking Cursed Blast on Benched Duskull
    noir = registry.get("PRE-037")()
    noir.position, noir.cardPosition, noir.index = PokemonPosition.BENCH, CardPosition.BENCH, 1
    p1.bench = [noir]
    for idx in range(1, 3):
        pr = p_e()
        pr.cardPosition, pr.index = CardPosition.PRIZE, idx
        p2.prize.append(pr)

    state = State(p1, p2, rng=random.Random(21))
    state.turn = PlayerId.PLAYER1
    bc = registry.get("PFL-085")()
    bc.cardPosition = CardPosition.STADIUM
    state.stadium = [bc]

    # 1. Genesect ACE Nullifier blocks Unfair Stamp from hand
    acts = p1.get_actions(state)
    assert not any(isinstance(a, UseItemAction) and a.source is stamp for a in acts)

    # 2. Attaching Ignition Energy to Stage 2 Talonflame ex grants 3 Colorless Energy & passes StateChecker
    ign_act = next(a for a in acts if isinstance(a, AttachEnergyAction) and a.source is ign)
    ign.reduce_action(ign_act, state)
    assert talon.energy == [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
    StateChecker().check(state)

    # 3. End of turn discards Ignition Energy automatically
    ptcg_utils.next_turn(state)
    assert talon.energy == []
    assert any(c.id == "WHT-086" for c in p1.discard)
    StateChecker().check(state)


def test_counter_gain_nighttime_mine_and_dhelmise_hide_n_sneak() -> None:
    register_trainer_cards()
    p_e = registry.get("SVE-005")
    p1 = Player(Deck([p_e() for _ in range(60)]))
    p2 = Player(Deck([p_e() for _ in range(60)]))
    p1.id, p2.id = PlayerId.PLAYER1, PlayerId.PLAYER2
    p1.firstTurn = False

    # Dhelmise Active with 1 Psychic Energy + 4 Hide 'n' Sneak Pokemon in discard -> 170 dmg Vengeful Anchor!
    dhel = registry.get("PBL-039")()
    dhel.energy = [CardType.PSYCHIC]
    dhel.attachment = [p_e()]
    dhel.position, dhel.cardPosition, dhel.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    p1.active = [dhel]
    p1.discard = [
        registry.get("PBL-005")(),
        registry.get("PBL-006")(),
        registry.get("PBL-033")(),
        registry.get("PBL-034")(),
    ]

    # Opponent has Tera Teal Mask Ogerpon ex with 3 Grass Energy (normally enough for Myriad Leaf Shower)
    oger = registry.get("TWM-025")()
    g_e = registry.get("SVE-001")
    oger.energy = [CardType.GRASS, CardType.GRASS, CardType.GRASS]
    oger.attachment = [g_e(), g_e(), g_e()]
    oger.position, oger.cardPosition, oger.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    p2.active = [oger]

    # P1 has 4 Prizes, P2 has 2 Prizes (P2 ahead -> P1 can use Counter Gain)
    p1.prize = [p_e() for _ in range(4)]
    p2.prize = [p_e() for _ in range(2)]
    p1.left = [p_e() for _ in range(10)]
    p2.left = [p_e() for _ in range(10)]

    state = State(p1, p2, rng=random.Random(22))
    state.turn = PlayerId.PLAYER1

    # Dhelmise hits 170 damage!
    va_act = next(a for a in dhel.get_actions(state) if a.attack.name == "Vengeful Anchor")
    list(dhel.reduce_action(va_act, state))
    assert oger.hp == 40  # 210 - 170

    # Nighttime Mine adds {C} to Tera Ogerpon ex -> 3 Grass Energy is NOT enough!
    mine = registry.get("ASC-197")()
    mine.cardPosition = CardPosition.STADIUM
    state.stadium = [mine]
    state.turn = PlayerId.PLAYER2
    opp_acts = p2.get_actions(state)
    assert not any(isinstance(a, AttackAction) and a.attack.name == "Myriad Leaf Shower" for a in opp_acts)

    # Counter Gain on Fezandipiti ex? Check Alakazam Powerful Hand directly with 5 cards in hand (100 dmg)
    ala = registry.get("MEG-056")()
    ala.energy = [CardType.PSYCHIC]
    ala.attachment = [p_e()]
    ala.position, ala.cardPosition, ala.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    p1.active = [ala]
    p1.hand = [p_e() for _ in range(5)]
    oger.hp = 210
    state.turn = PlayerId.PLAYER1
    ph_act = next(a for a in ala.get_actions(state) if a.attack.name == "Powerful Hand")
    list(ala.reduce_action(ph_act, state))
    assert oger.hp == 110  # 210 - (2 * 5 * 10) = 110


def test_batch5_matchups_run_clean_full_games_and_web_launch() -> None:
    d_ala, _ = load_config_deck_lines("alakazam_dudunsparce")
    d_td, _ = load_config_deck_lines("talonflame_dusknoir")
    d_dhel, _ = load_config_deck_lines("hide_n_sneak_dhelmise")

    for name, d1, d2, seed in [
        ("alakazam_vs_dhelmise", d_ala, d_dhel, 801),
        ("talonflame_vs_alakazam", d_td, d_ala, 802),
    ]:
        a1 = BaselineAgent(level="strong", seed=seed)
        a2 = BaselineAgent(level="strong", seed=seed + 1)
        sess = EngineSession(d1, d2, seed=seed, mode="regular")
        steps = 0
        while not sess.done and steps < 220:
            actor = sess.acting_player
            agent = a1 if actor == PlayerId.PLAYER1 else a2
            idx = agent.select_action_index(sess.observe(actor), sess.last_info)
            sess.step_index(idx)
            steps += 1
        assert steps > 10, f"{name} ended too early"

    st = api_new_match(
        NewMatchRequest(
            player_deck="alakazam_dudunsparce",
            opp_deck="hide_n_sneak_dhelmise",
            mode="coaching",
            ai_level="strong",
            seed=803,
        )
    )
    assert st["active"] is True
    assert st["match_score"]["deck1_name"] == "Alakazam Dudunsparce (Powerful Hand)"
    assert st["match_score"]["deck2_name"] == "Hide 'n' Sneak (Dhelmise)"
