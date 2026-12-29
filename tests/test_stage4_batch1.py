import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ptcg.core.action import AttackAction, UseAbilityAction, UseToolAction
from ptcg.core.card_registry import registry
from ptcg.core.deck import Deck
from ptcg.core.enums import CardPosition, CardType, PlayerId, PokemonPosition
from ptcg.core.player import Player
from ptcg.core.state import State
from ptcg.utils.utils import get_effective_retreat_cost

from src.ai.baseline_agent import BaselineAgent
from src.cards.plugin_loader import register_trainer_cards
from src.cards.registry_bridge import build_coverage_report
from src.engine_adapter.match_adapter import EngineSession, load_config_deck_lines
from src.web.app import NewMatchRequest, api_new_match


def _drive_gen(gen):
    step = next(gen)
    while True:
        _obs, _r, _done, info = step
        avail = info["raw_available_actions"]
        try:
            step = gen.send(avail[0])
        except StopIteration:
            break


def test_ns_zoroark_deck_100_percent_resolved_in_engine() -> None:
    register_trainer_cards()
    rep = build_coverage_report(
        "n_zoroark_ex",
        format_path=ROOT / "config" / "formats" / "standard_2026_27.json",
        deck_file=ROOT / "config" / "decks" / "n_zoroark_ex.json",
    )
    assert rep.total_cards == 60
    assert rep.todo_entries == []
    assert rep.unverified_engine_entries == []
    assert rep.legal_to_play is True


def test_ns_zoroark_night_joker_ns_castle_and_heros_cape() -> None:
    register_trainer_cards()
    dummy = registry.get("SVE-007")
    p1 = Player(Deck([dummy() for _ in range(60)]))
    p2 = Player(Deck([dummy() for _ in range(60)]))
    p1.id, p2.id = PlayerId.PLAYER1, PlayerId.PLAYER2

    zoro = registry.get("JTG-098")()
    zoro.energy = [CardType.DARK, CardType.DARK]
    zoro.attachment = [registry.get("SVE-007")(), registry.get("SVE-007")()]
    zoro.position, zoro.cardPosition, zoro.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1

    zekrom = registry.get("ASC-155")()
    zekrom.position, zekrom.cardPosition, zekrom.index = PokemonPosition.BENCH, CardPosition.BENCH, 1

    opp = registry.get("MEG-077")()  # Mega Lucario ex 340 HP
    opp.position, opp.cardPosition, opp.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1

    p1.active = [zoro]
    p1.bench = [zekrom]
    p2.active = [opp]

    state = State(p1, p2, rng=random.Random(1))
    state.turn = PlayerId.PLAYER1

    # N's Castle gives N's Zoroark ex 0 retreat cost
    castle = registry.get("JTG-152")()
    state.stadium = [castle]
    assert get_effective_retreat_cost(zoro, state) == []

    # Hero's Cape adds +100 max HP (280 -> 380)
    cape = registry.get("TEF-152")()
    cape.cardPosition = CardPosition.HAND
    p1.hand.append(cape)
    cape.reduce_action(UseToolAction(PlayerId.PLAYER1, cape, zoro), state)
    assert zoro.max_hp == 380
    assert zoro.hp == 380

    # Night Joker is offered because N's Zekrom is on the Bench
    nj_actions = [a for a in zoro.get_actions(state) if isinstance(a, AttackAction) and a.attack.name == "Night Joker"]
    assert len(nj_actions) == 1


def test_ns_zoroark_vs_dragapult_runs_clean_full_engine_game_and_web_launch() -> None:
    d_nz, _ = load_config_deck_lines("n_zoroark_ex")
    d_pult, _ = load_config_deck_lines("dragapult_ex_las_vegas")

    a1 = BaselineAgent(level="strong", seed=41)
    a2 = BaselineAgent(level="strong", seed=42)
    sess = EngineSession(d_nz, d_pult, seed=404, mode="regular")
    steps = 0
    while not sess.done and steps < 250:
        actor = sess.acting_player
        agent = a1 if actor == PlayerId.PLAYER1 else a2
        idx = agent.select_action_index(sess.observe(actor), sess.last_info)
        sess.step_index(idx)
        steps += 1
    assert steps > 10

    # Verify Web UI can launch N's Zoroark ex directly
    st = api_new_match(
        NewMatchRequest(
            player_deck="n_zoroark_ex",
            opp_deck="dragapult_ex_las_vegas",
            mode="coaching",
            ai_level="strong",
            seed=405,
        )
    )
    assert st["active"] is True
    assert st["match_score"]["deck1_name"] == "N's Zoroark ex (TEF-POR)"
