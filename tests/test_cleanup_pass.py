from __future__ import annotations

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import ptcg.utils.utils as ptcg_utils
from ptcg.core.card_registry import registry
from ptcg.core.deck import Deck
from ptcg.core.enums import CardPosition, CardType, Coin, PlayerId, PokemonPosition
from ptcg.core.player import Player
from ptcg.core.state import State

from src.cards.plugin_loader import register_trainer_cards
from src.deck_io import storage as deck_storage
from src.engine_adapter.match_adapter import load_config_deck_lines
from src.web.session_manager import (
    PLAYABLE_DECKS,
    WebMatchManager,
    _extract_coin_flips,
    resolve_deck_key_from_name,
)


def test_universal_flip_coin_hook_logs_single_and_multi_flips() -> None:
    register_trainer_cards()
    d_e = registry.get("SVE-007")
    p1 = Player(Deck([d_e() for _ in range(60)]))
    p2 = Player(Deck([d_e() for _ in range(60)]))
    p1.id, p2.id = PlayerId.PLAYER1, PlayerId.PLAYER2
    p1.firstTurn = False
    p2.firstTurn = False

    # Mega Kangaskhan ex (Rapid-Fire Combo: flip until tails)
    kanga = registry.get("MEG-104")()
    kanga.energy = [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS]
    kanga.attachment = [d_e(), d_e(), d_e()]
    kanga.position, kanga.cardPosition, kanga.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1

    opp_mon = registry.get("TWM-200")()
    opp_mon.position, opp_mon.cardPosition, opp_mon.index = PokemonPosition.ACTIVE, CardPosition.ACTIVE, 1
    p1.active = [kanga]
    p2.active = [opp_mon]
    for pl in (p1, p2):
        pl.left = [d_e() for _ in range(10)]
        pl.prize = [d_e() for _ in range(6)]

    # Seed 7 produces at least 1 flip; verify exact 1-to-1 coin flip logging with zero duplicates
    state = State(p1, p2, rng=random.Random(7))
    state.turn = PlayerId.PLAYER1
    state.turn_number = 2
    state.auto_events = []

    atk = next(a for a in kanga.get_actions(state) if a.attack.name == "Rapid-Fire Combo")
    list(kanga.reduce_action(atk, state))

    coin_logs = [e for e in state.auto_events if "coin flip:" in e.lower()]
    assert len(coin_logs) >= 1
    assert coin_logs[-1].endswith("TAILS.")

    extracted = _extract_coin_flips(state.auto_events, turn_num=2, actor_tag="YOU", context_label="Rapid-Fire Combo", seq=1)
    assert extracted is not None
    assert len(extracted["results"]) == len(coin_logs)
    assert extracted["results"][-1] == "TAILS"


def test_web_match_captures_opening_coin_flip_and_does_not_leak_to_turn1() -> None:
    mgr = WebMatchManager()
    # Find a seed where Player 1 wins the opening coin flip (HEADS)
    win_seed = None
    for s in range(1, 50):
        st = mgr.start_match(
            player_deck="mega_lucario_hariyama_las_vegas",
            opp_deck="dragapult_ex_las_vegas",
            mode="coaching",
            ai_level="basic",
            seed=s,
        )
        if st.get("turn_order_choosing"):
            win_seed = s
            break
    assert win_seed is not None

    # 1. Opening coin flip happens BEFORE Active/Bench setup, with hand hidden
    st = mgr.start_match(
        player_deck="mega_lucario_hariyama_las_vegas",
        opp_deck="dragapult_ex_las_vegas",
        mode="coaching",
        ai_level="basic",
        seed=win_seed,
    )
    assert st["turn_order_choosing"] is True
    assert st["self"]["hand"] == []
    assert st["last_coin_flip"] is not None
    assert st["last_coin_flip"]["results"] == ["HEADS"]
    initial_flip_id = st["last_coin_flip"]["id"]
    assert any("coin flip:" in e["text"].lower() for e in st["event_log"])

    # 2. Choose "Go Second" -> hand reveals, prompt says Going SECOND, and NO second coin flip happens after setup
    go_second_idx = next(a["index"] for a in st["legal_actions"] if a["label"].startswith("Go Second"))
    st = mgr.step_human_action(go_second_idx)
    assert st["turn_order_choosing"] is False
    assert st["going_first"] == "opponent"
    assert len(st["self"]["hand"]) == 7
    assert "Going SECOND" in st["prompt_tips"]

    # Complete Active + Bench setup steps until real gameplay begins
    guard = 0
    while st["active"] and not st["done"] and st["is_choosing_card"] and guard < 10:
        picker = st.get("card_picker")
        if picker and picker.get("zero_action_index") is not None:
            st = mgr.step_human_action(int(picker["zero_action_index"]))
        else:
            st = mgr.step_human_action(0)
        guard += 1

    # No duplicate coin flip fired after bench setup, and auto_events is flushed
    assert st["last_coin_flip"]["id"] == initial_flip_id
    assert mgr.session is not None
    assert mgr.session.env.gamestate.auto_events == []


def test_resolve_deck_key_matches_all_21_archetypes() -> None:
    assert len(PLAYABLE_DECKS) == 21
    for key, meta in PLAYABLE_DECKS.items():
        assert resolve_deck_key_from_name(key) == key
        assert resolve_deck_key_from_name(meta["label"]) == key
        assert resolve_deck_key_from_name(meta["archetype"]) == key
        assert resolve_deck_key_from_name(meta["short"]) == key

    # Disambiguation between Dragapult variants
    assert resolve_deck_key_from_name("Dragapult Dusknoir (Cursed Blast)") == "dragapult_dusknoir"
    assert resolve_deck_key_from_name("Dragapult Blaziken (Seething Spirit)") == "dragapult_blaziken"
    assert resolve_deck_key_from_name("Dragapult ex (Las Vegas H-I-J)") == "dragapult_ex_las_vegas"


def test_resume_from_replay_preserves_non_stage2_decks(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(deck_storage, "GAMES_DIR", tmp_path)

    mgr = WebMatchManager()
    st = mgr.start_match(
        player_deck="n_zoroark_ex",
        opp_deck="dragapult_dusknoir",
        mode="coaching",
        ai_level="basic",
        seed=777,
    )
    # Take 1 setup step and save replay
    if st["legal_actions"]:
        mgr.step_human_action(st["legal_actions"][0]["index"])
    saved = mgr.save_replay()

    resumed_mgr = WebMatchManager()
    resumed_state = resumed_mgr.resume_from_replay(saved["filename"], step_index=1, mode="coaching", ai_level="basic")
    assert resumed_mgr.player_deck_key == "n_zoroark_ex"
    assert resumed_mgr.opp_deck_key == "dragapult_dusknoir"
    assert resumed_mgr.player_counts.get("N's Zoroark ex", 0) > 0
    assert resumed_mgr.opp_counts.get("Dusknoir", 0) > 0
    assert resumed_state["match_score"]["deck1_name"] == PLAYABLE_DECKS["n_zoroark_ex"]["label"]
    assert resumed_state["match_score"]["deck2_name"] == PLAYABLE_DECKS["dragapult_dusknoir"]["label"]


def test_custom_confirmed_deck_appears_in_meta_and_starts_match(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(deck_storage, "GAMES_DIR", tmp_path)

    lines, _ = load_config_deck_lines("n_zoroark_ex")
    cards = []
    for line in lines:
        parts = line.split()
        cards.append(
            {
                "qty": int(parts[0]),
                "name": " ".join(parts[1:-2]),
                "set_code": parts[-2],
                "number": parts[-1],
                "catalog_status": "LEGAL",
                "engine_status": "ENGINE_VERIFIED",
                "status": "CONFIRMED",
                "confirmed": True,
            }
        )
    saved_path = deck_storage.save_confirmed_deck("My Worlds Zoroark", cards)

    mgr = WebMatchManager()
    meta = mgr.get_meta()
    assert len(meta["decks"]) == 21
    assert len(meta["custom_decks"]) == 1
    custom_key = meta["custom_decks"][0]["key"]
    assert custom_key == f"custom:{saved_path.name}"

    st = mgr.start_match(
        player_deck=custom_key,
        opp_deck="mega_lucario_hariyama_las_vegas",
        mode="coaching",
        ai_level="basic",
        seed=909,
    )
    assert st["active"] is True
    assert "My Worlds Zoroark" in st["match_score"]["deck1_name"]
    assert mgr.player_counts.get("N's Zoroark ex", 0) > 0
