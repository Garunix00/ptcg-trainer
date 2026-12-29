import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ptcg.core.action import AttackAction, UseAbilityAction, UseSupporterAction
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


def _drive_pick_nonempty(gen):
    step = next(gen)
    while True:
        _obs, _r, _done, info = step
        avail = info["raw_available_actions"]
        # Prefer choosing a non-empty option (e.g., Festival Lead 2nd attack!)
        pick = next((a for a in avail if getattr(a, "chosen", [])), avail[0])
        try:
            step = gen.send(pick)
        except StopIteration:
            break


def test_batch6_decks_100_percent_verified_in_engine() -> None:
    register_trainer_cards()
    fmt = ROOT / "config" / "formats" / "standard_2026_27.json"
    deck_file = ROOT / "config" / "decks" / "stage4_batch6.json"

    for dk in ("rockets_honchkrow", "festival_lead", "mega_sharpedo_ex"):
        rep = build_coverage_report(dk, format_path=fmt, deck_file=deck_file)
        assert rep.total_cards == 60, f"{dk} count != 60"
        assert rep.todo_entries == [], f"{dk} missing: {rep.todo_entries}"
        assert rep.unverified_engine_entries == [], f"{dk} unverified: {rep.unverified_engine_entries}"
        assert rep.legal_to_play is True


def test_festival_lead_double_attack_brave_bangle_and_gladion() -> None:
    register_trainer_cards()
    g_e = registry.get("SVE-001")
    p1 = Player(Deck([g_e() for _ in range(60)]))
    p2 = Player(Deck([g_e() for _ in range(60)]))
    p1.id, p2.id = PlayerId.PLAYER1, PlayerId.PLAYER2
    p1.firstTurn = False
    p1.supporterPlayedTurn = False

    # Dipplin Active with 1 Grass + Brave Bangle (+30 vs Active ex) + 3 Benched Pokemon -> 60 + 30 = 90 base
    # Plus Gladion's Final Battle as last card in hand (+80) -> 170 per swing x 2 swings = 340!
    dip = registry.get("TWM-018")()
    bangle = registry.get("WHT-080")()
    bangle.hasAttached = True
    bangle.attachedTo = [dip]
    bangle.cardPosition, bangle.index = CardPosition.ACTIVE_ATTACHMENT, 1
    dip.energy = [CardType.GRASS]
    dip.attachment = [g_e(), bangle]
    dip.position, dip.cardPosition, dip.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1

    bench = [registry.get("TWM-015")(), registry.get("TWM-014")(), registry.get("TEF-024")()]
    for idx, m in enumerate(bench, 1):
        m.position, m.cardPosition, m.index = PokemonPosition.BENCH, CardPosition.BENCH, idx

    gladion = registry.get("PBL-077")()
    gladion.cardPosition, gladion.index = CardPosition.HAND, 1

    opp_luc = registry.get("MEG-077")()  # Mega Lucario ex 340 HP!
    opp_luc.position, opp_luc.cardPosition, opp_luc.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    opp_b = registry.get("MEG-075")()
    opp_b.position, opp_b.cardPosition, opp_b.index = PokemonPosition.BENCH, CardPosition.BENCH, 1

    p1.active = [dip]
    p1.bench = bench
    p1.hand = [gladion]
    p1.left = [g_e() for _ in range(10)]
    p1.prize = [g_e() for _ in range(6)]
    p2.active = [opp_luc]
    p2.bench = [opp_b]
    p2.left = [g_e() for _ in range(10)]

    state = State(p1, p2, rng=random.Random(31))
    state.turn = PlayerId.PLAYER1
    fg = registry.get("TWM-149")()
    fg.cardPosition = CardPosition.STADIUM
    state.stadium = [fg]

    # Play Gladion's Final Battle (last card in hand)
    glad_act = next(a for a in p1.get_actions(state) if isinstance(a, UseSupporterAction) and a.source is gladion)
    gladion.reduce_action(glad_act, state)
    assert p1.non_rulebox_damage_bonus == 80

    # Dipplin attacks TWICE (170 + 170 = 340 -> KOs Mega Lucario ex on swing #2!)
    atk_act = next(a for a in dip.get_actions(state) if isinstance(a, AttackAction))
    _drive_pick_nonempty(dip.reduce_action(atk_act, state))
    assert opp_luc not in p2.active
    assert len(p1.prize) == 3  # Took 3 prizes for Mega Lucario ex!


def test_team_rocket_proton_turn0_factory_and_mega_sharpedo_toxtricity() -> None:
    register_trainer_cards()
    d_e = registry.get("SVE-007")
    p1 = Player(Deck([d_e() for _ in range(60)]))
    p2 = Player(Deck([d_e() for _ in range(60)]))
    p1.id, p2.id = PlayerId.PLAYER1, PlayerId.PLAYER2

    # Turn 0 going first: supporterPlayedTurn is True, yet Team Rocket's Proton MUST be playable!
    p1.firstTurn = True
    p1.supporterPlayedTurn = True
    murk = registry.get("DRI-127")()
    murk.position, murk.cardPosition, murk.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    proton = registry.get("DRI-177")()
    proton.cardPosition, proton.index = CardPosition.HAND, 1
    p1.active = [murk]
    p1.hand = [proton]
    p1.left = [registry.get("DRI-051")(), d_e(), d_e(), d_e()]

    p2_mon = registry.get("PFL-061")()  # Mega Sharpedo ex 330 HP
    p2_mon.position, p2_mon.cardPosition, p2_mon.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    p2.active = [p2_mon]
    p2.left = [d_e() for _ in range(10)]

    state = State(p1, p2, rng=random.Random(32))
    state.turn = PlayerId.PLAYER1
    state.turn_number = 0
    fac = registry.get("DRI-173")()
    fac.cardPosition = CardPosition.STADIUM
    state.stadium = [fac]

    acts0 = p1.get_actions(state)
    proton_act = next(a for a in acts0 if isinstance(a, UseSupporterAction) and a.source is proton)
    _drive_pick_nonempty(proton.reduce_action(proton_act, state))
    assert p1.team_rocket_supporter_played is True
    # Team Rocket's Factory is now unlocked for draw 2!
    assert any(isinstance(a, UseAbilityAction) and a.ability.name == "Team Rocket's Factory" for a in p1.get_actions(state))

    # Mega Sharpedo ex Hungry Jaws: damaged by Toxtricity Sinister Surge -> 270 damage!
    sharp = registry.get("PFL-061")()
    sharp.hp = 310  # 20 damage from Sinister Surge
    sharp.energy = [CardType.DARK, CardType.DARK]
    sharp.attachment = [d_e(), d_e()]
    sharp.position, sharp.cardPosition, sharp.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    p2.active = [sharp]
    p2.firstTurn = False
    p1.active[0].hp = 300
    p1.active[0].max_hp = 300
    state.turn = PlayerId.PLAYER2
    state.turn_number = 3
    hj_act = next(a for a in sharp.get_actions(state) if a.attack.name == "Hungry Jaws")
    list(sharp.reduce_action(hj_act, state))
    assert p1.active[0].hp == 30  # 300 - 270 = 30


def test_batch6_matchups_run_clean_full_games_and_web_launch() -> None:
    d_tr, _ = load_config_deck_lines("rockets_honchkrow")
    d_fl, _ = load_config_deck_lines("festival_lead")
    d_sh, _ = load_config_deck_lines("mega_sharpedo_ex")

    for name, d1, d2, seed in [
        ("rocket_vs_festival", d_tr, d_fl, 901),
        ("sharpedo_vs_rocket", d_sh, d_tr, 902),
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
            player_deck="festival_lead",
            opp_deck="mega_sharpedo_ex",
            mode="coaching",
            ai_level="strong",
            seed=903,
        )
    )
    assert st["active"] is True
    assert st["match_score"]["deck1_name"] == "Festival Lead (Dipplin / Thwackey)"
    assert st["match_score"]["deck2_name"] == "Mega Sharpedo ex (Toxtricity / Pecharunt)"
