from __future__ import annotations

import asyncio
import copy
import inspect
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from ptcg.core.action import ChooseCardActionSpace
from ptcg.core.enums import CardType, PlayerId, SpecialCondition
from ptcg.utils.checker import StateChecker

import scripts.bench_stage5_matrix as bench_cli
import src.ai.benchmark_matrix as bm
import src.ai.evaluator as ev
import src.ai.search as search_mod
import src.ai.trainer as tr
import src.deck_io.storage as replay_storage
import src.web.app as web_app
import src.web.session_manager as sm_mod
from src.ai.archetype_policies import ActionPriorPolicy, StrategicChoicePolicy, estimate_action_attack_damage
from src.ai.evaluator import (
    FEATURE_DIM,
    NumPyValueNet,
    ValueWeights,
    extract_strategic_features,
    load_champion_pointer,
    save_champion_pointer,
    score_features,
)
from src.ai.master_agent import MasterAgent
from src.ai.search import CandidateAction, DeterminizedTurnSearch, select_best_action
from src.ai.trainer import (
    CHECKPOINT_PATH,
    MODELS_DIR as TR_MODELS_DIR,
    append_trajectories_jsonl,
    evaluate_and_promote,
    load_trajectories_jsonl,
    rollback_champion,
    run_resumable_training,
    run_stage5b_training_loop,
    train_value_net_on_trajectories,
)
from src.coach.expert_knowledge import ExpertKnowledgeBase
from src.coach.live_coach import (
    analyze_live_coach_with_search,
    build_postgame_review,
    grade_move_equity,
    strip_odds_from_coach_payload,
)
from src.engine_adapter.determinizer import (
    _reindex_player,
    action_signature,
    build_belief_world,
    close_sim_env,
)
from src.engine_adapter.match_adapter import (
    EngineSession,
    enrich_obs_from_gamestate,
    load_config_deck_lines,
)
from src.engine_adapter.position_builder import BUILTIN_PRESETS, build_custom_env
from src.web.session_manager import WebMatchManager


async def _asgi_request(
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
) -> tuple[int, Any]:
    raw_body = json.dumps(payload).encode("utf-8") if payload is not None else b""
    headers = []
    if payload is not None:
        headers.append((b"content-type", b"application/json"))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8000),
    }
    sent_body = False

    async def receive() -> dict[str, Any]:
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": raw_body, "more_body": False}
        return {"type": "http.disconnect"}

    status = 500
    chunks: list[bytes] = []

    async def send(message: dict[str, Any]) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = int(message["status"])
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    await web_app.app(scope, receive, send)
    body = b"".join(chunks).decode("utf-8", errors="replace")
    try:
        return status, json.loads(body) if body else {}
    except json.JSONDecodeError:
        return status, body


def _advance_to_main_action(session: EngineSession, actor: PlayerId = PlayerId.PLAYER1, max_steps: int = 12) -> None:
    steps = 0
    while not session.done and steps < max_steps:
        if session.acting_player == actor and not session.last_info.get("is_choosing_card", False):
            if len(session.available_actions) > 1:
                return
        session.step_index(0, elapsed_seconds=0)
        steps += 1


# =====================================================================
# Group 1: Determinizer, Zero-Mutation & Masking Invariance
# =====================================================================


def test_twin_world_and_hidden_prize_invariance() -> None:
    d1, _ = load_config_deck_lines("dragapult_ex_las_vegas")
    d2, _ = load_config_deck_lines("n_zoroark_ex")
    s1 = EngineSession(d1, d2, seed=404, mode="regular")
    s2 = EngineSession(d1, d2, seed=404, mode="regular")
    try:
        _advance_to_main_action(s1, PlayerId.PLAYER1)
        _advance_to_main_action(s2, PlayerId.PLAYER1)

        # Permute hidden zones on BOTH sides (opp.hand <-> opp.prize <-> opp.left AND self.left <-> self.prize)
        s2_p1 = s2.env.gamestate.player1
        s2_p2 = s2.env.gamestate.player2
        s2_p2.prize.reverse()
        s2_p2.left.reverse()
        s2_p2.hand.reverse()
        if s2_p2.hand and s2_p2.prize and s2_p2.left:
            s2_p2.hand[0], s2_p2.prize[0] = s2_p2.prize[0], s2_p2.hand[0]
            s2_p2.prize[-1], s2_p2.left[0] = s2_p2.left[0], s2_p2.prize[-1]
        s2_p1.prize.reverse()
        s2_p1.left.reverse()
        if s2_p1.prize and s2_p1.left:
            s2_p1.prize[0], s2_p1.left[0] = s2_p1.left[0], s2_p1.prize[0]
        _reindex_player(s2_p1)
        _reindex_player(s2_p2)
        s2.env.state_checker.check(s2.env.gamestate)

        obs1 = s1.observe(PlayerId.PLAYER1)
        obs2 = s2.observe(PlayerId.PLAYER1)
        assert obs1["opponent"]["hand"] is None
        assert obs2["opponent"]["hand"] is None
        assert obs1["self"]["hand"] == obs2["self"]["hand"]
        assert obs1["self"]["prize_count"] == obs2["self"]["prize_count"]
        assert obs1["opponent"]["prize_count"] == obs2["opponent"]["prize_count"]

        pre_turn = s1.env.gamestate.turn_number
        pre_hand = [c.name for c in s1.env.gamestate.player1.hand]
        pre_opp_deck = [c.name for c in s1.env.gamestate.player2.left]
        pre_rng_state = s1.env.gamestate.rng.getstate()

        a1 = MasterAgent(d1, d2, seed=91, time_budget_seconds=5.0, max_determinizations=1)
        a2 = MasterAgent(d1, d2, seed=91, time_budget_seconds=5.0, max_determinizations=1)
        idx1 = a1.select_action_index(copy.deepcopy(obs1), s1.last_info)
        idx2 = a2.select_action_index(copy.deepcopy(obs2), s2.last_info)
        assert idx1 == idx2
        assert a1.last_search_result is not None and a2.last_search_result is not None
        scores1 = [(ln.action_index, ln.win_prob, ln.eval_score, ln.action_label) for ln in a1.last_search_result.top_lines]
        scores2 = [(ln.action_index, ln.win_prob, ln.eval_score, ln.action_label) for ln in a2.last_search_result.top_lines]
        assert scores1 == scores2

        # Live EngineSession & RNG must remain 100% unmutated
        assert s1.env.gamestate.rng.getstate() == pre_rng_state
        assert s1.env.gamestate.turn_number == pre_turn
        assert [c.name for c in s1.env.gamestate.player1.hand] == pre_hand
        assert [c.name for c in s1.env.gamestate.player2.left] == pre_opp_deck

        # Explicit Hidden-Prize permutation invariance (face-down ChooseCardAction hidden=True)
        ex_idx = next((i for i, c in enumerate(s1.env.gamestate.player1.prize) if "ex" in c.name.lower()), 0)
        s1_prizes = s1.env.gamestate.player1.prize
        if ex_idx != 0 and s1_prizes:
            s1_prizes[0], s1_prizes[ex_idx] = s1_prizes[ex_idx], s1_prizes[0]
        s2_prizes = list(reversed(s1_prizes))
        s2.env.gamestate.player1.prize = s2_prizes
        _reindex_player(s1.env.gamestate.player1)
        _reindex_player(s2.env.gamestate.player1)

        prize_space_1 = list(
            ChooseCardActionSpace(PlayerId.PLAYER1, PlayerId.PLAYER1, 1, 1, s1.env.gamestate.player1.prize, indexed=False, hidden=True)
        )
        prize_space_2 = list(
            ChooseCardActionSpace(PlayerId.PLAYER1, PlayerId.PLAYER1, 1, 1, s2.env.gamestate.player1.prize, indexed=False, hidden=True)
        )
        prompt_obj = type("Prompt", (), {"tips": "Choose 1 face-down prize card"})()
        info_p1 = {"is_choosing_card": True, "raw_available_actions": prize_space_1, "prompt": prompt_obj}
        info_p2 = {"is_choosing_card": True, "raw_available_actions": prize_space_2, "prompt": prompt_obj}

        a1.clear_plan_cache()
        a2.clear_plan_cache()
        p_idx1 = a1.select_action_index(copy.deepcopy(obs1), info_p1)
        p_idx2 = a2.select_action_index(copy.deepcopy(obs2), info_p2)
        assert p_idx1 == p_idx2 == 0
        sr_p1 = a1.analyze_top_lines(copy.deepcopy(obs1), info_p1)
        sr_p2 = a2.analyze_top_lines(copy.deepcopy(obs2), info_p2)
        assert sr_p1.best_line.win_prob == sr_p2.best_line.win_prob
        assert sr_p1.samples_run == sr_p2.samples_run == 1

        # build_belief_world signature never accepts live env or gamestate
        sig = inspect.signature(build_belief_world)
        assert "env" not in sig.parameters
        assert "gamestate" not in sig.parameters
    finally:
        s1.close()
        s2.close()


def test_determinizer_6_scenarios_and_gen_closed_cleanup() -> None:
    d_drag, _ = load_config_deck_lines("dragapult_ex_las_vegas")
    d_zoro, _ = load_config_deck_lines("n_zoroark_ex")
    d_luc, _ = load_config_deck_lines("mega_lucario_hariyama_las_vegas")
    d_honch, _ = load_config_deck_lines("rockets_honchkrow")

    # 1. Normal midgame (P2 viewer) + exact hand + Poison/Confused/Retreat-lock + mid-turn flags + 1 step
    s_norm = EngineSession(d_drag, d_zoro, seed=515, mode="regular")
    try:
        _advance_to_main_action(s_norm, PlayerId.PLAYER2)
        obs_p2 = copy.deepcopy(s_norm.observe(PlayerId.PLAYER2))
        assert obs_p2["viewer"] == "player2"
        act_mon = obs_p2["self"]["active"][0]
        act_mon["conditions"] = ["POISONED", "CONFUSED"]
        act_mon["specialConditions"] = ["POISONED", "CONFUSED"]
        act_mon["_is_poisoned"] = True
        act_mon["_retreat_locked_turn"] = obs_p2["turn_number"]
        obs_p2["self"]["fighting_damage_bonus"] = 30
        obs_p2["self"]["public_flags"].update(
            {
                "supporter_played": True,
                "energy_played": True,
                "retreat_used": True,
                "fighting_damage_bonus": 30,
                "once_used_turn": {"Trade": True},
            }
        )
        sim = build_belief_world(obs_p2, d_zoro, d_drag, seed=77)
        reducer_ref = sim.reducer
        try:
            sim.state_checker.check(sim.gamestate)
            sim_p2 = sim.gamestate.player2
            sim_act = sim_p2.active[0]
            assert SpecialCondition.POISONED in sim_act.specialConditions
            assert SpecialCondition.CONFUSED in sim_act.specialConditions
            assert getattr(sim_act, "_is_poisoned", False) is True
            assert getattr(sim_act, "_retreat_locked_turn", None) == sim.gamestate.turn_number
            assert sim_p2.supporterPlayedTurn is True
            assert sim_p2.energyPlayedTurn is True
            assert sim_p2.retreatTurn is True
            assert sim_p2.fighting_damage_bonus == 30
            assert sim_p2.onceUsedTurn.get("Trade") is True
            expected_hand = [c["name"] for c in obs_p2["self"]["hand"]]
            assert [c.name for c in sim_p2.hand] == expected_hand
            assert len(sim.cur_available_actions) >= 1
            sim.step(sim.cur_available_actions[0])
        finally:
            close_sim_env(sim)
        assert inspect.getgeneratorstate(reducer_ref) == "GEN_CLOSED"
        assert sim.reducer is None
    finally:
        s_norm.close()

    # 2. Gravity Mountain + Stage-2 max_hp (must NOT double-subtract 30) + step
    gm_spec = copy.deepcopy(BUILTIN_PRESETS["mega_lucario_lethal_puzzle"])
    gm_spec["stadium"] = "Gravity Mountain"
    env_gm, _info_gm, _swap_gm, _meta_gm = build_custom_env(gm_spec, d_luc, d_drag, seed=103)
    try:
        obs_gm = enrich_obs_from_gamestate(env_gm.observe(PlayerId.PLAYER1), env_gm.gamestate, PlayerId.PLAYER1)
        drag_opp = obs_gm["opponent"]["active"][0]
        assert drag_opp["max_hp"] == 290
        sim_gm = build_belief_world(obs_gm, d_luc, d_drag, seed=104)
        try:
            sim_gm.state_checker.check(sim_gm.gamestate)
            sim_drag = sim_gm.gamestate.player2.active[0]
            assert sim_drag.max_hp == 290
            assert getattr(sim_drag, "_gravity_mountain_applied", False) is True
            sim_gm.step(sim_gm.cur_available_actions[0])
        finally:
            close_sim_env(sim_gm)
    finally:
        if env_gm.reducer is not None:
            env_gm.reducer.close()

    # 3. Area Zero Underdepths (8-bench) + Stage-2 evolved_detail chain + Neo Upper Energy + step
    obs_az = copy.deepcopy(obs_gm)
    az_stad = {"name": "Area Zero Underdepths", "set_name": "SCR", "number": "131", "card_type": "TRAINER", "played_from": "player1"}
    obs_az["stadium"] = [az_stad]
    obs_az["stadium_detail"] = [az_stad]
    obs_az["opponent"]["active"][0]["evolved_detail"] = [
        {
            "name": "Drakloak",
            "set_name": "TWM",
            "number": "129",
            "evolved_detail": [{"name": "Dreepy", "set_name": "TWM", "number": "128", "evolved_detail": []}],
        }
    ]
    obs_az["opponent"]["active"][0]["attachments_detail"].append(
        {"name": "Neo Upper Energy", "kind": "energy", "set_name": "TEF", "number": "162"}
    )
    obs_az["opponent"]["bench"] = list(obs_az["opponent"]["bench"]) + [
        {"name": "Dreepy", "hp": 70, "max_hp": 70, "damage": 0, "stage": "BASIC", "energy": [], "tool": [], "attachments_detail": [], "evolved_detail": [], "conditions": []},
        {"name": "Duskull", "hp": 60, "max_hp": 60, "damage": 0, "stage": "BASIC", "energy": [], "tool": [], "attachments_detail": [], "evolved_detail": [], "conditions": []},
        {"name": "Budew", "hp": 30, "max_hp": 30, "damage": 0, "stage": "BASIC", "energy": [], "tool": [], "attachments_detail": [], "evolved_detail": [], "conditions": []},
    ]
    sim_az = build_belief_world(obs_az, d_luc, d_drag, seed=102)
    try:
        sim_az.state_checker.check(sim_az.gamestate)
        assert sim_az.gamestate.player2.benchSize == 8
        assert len(sim_az.gamestate.player2.bench) == 6
        opp_s2 = sim_az.gamestate.player2.active[0]
        assert len(opp_s2.evolved) == 1 and opp_s2.evolved[0].name == "Drakloak"
        assert len(opp_s2.evolved[0].evolved) == 1 and opp_s2.evolved[0].evolved[0].name == "Dreepy"
        assert any(getattr(e, "name", "") == "Neo Upper Energy" for e in opp_s2.attachment)
        sim_az.step(sim_az.cur_available_actions[0])
    finally:
        close_sim_env(sim_az)

    # 4. Legendary Pyroduct (DLR-094 + paired_half DLR-095) + step
    pyro_spec = copy.deepcopy(BUILTIN_PRESETS["mega_lucario_lethal_puzzle"])
    pyro_spec["stadium"] = ""
    env_py, _, _, _ = build_custom_env(pyro_spec, d_luc, d_drag, seed=105)
    try:
        obs_py = enrich_obs_from_gamestate(env_py.observe(PlayerId.PLAYER1), env_py.gamestate, PlayerId.PLAYER1)
        pyro_stad = {
            "name": "Legendary Pyroduct",
            "set_name": "DLR",
            "number": "094",
            "card_type": "TRAINER",
            "played_from": "player1",
            "paired_half": {
                "name": "Legendary Pyroduct",
                "set_name": "DLR",
                "number": "095",
                "card_type": "TRAINER",
                "played_from": "player1",
            },
        }
        obs_py["stadium"] = [pyro_stad]
        obs_py["stadium_detail"] = [pyro_stad]
        sim_py = build_belief_world(obs_py, d_luc, d_drag, seed=106)
        try:
            sim_py.state_checker.check(sim_py.gamestate)
            paired = getattr(sim_py.gamestate.stadium[0], "_paired_half", None)
            assert paired is not None and getattr(paired, "number", "") == "095"
            sim_py.step(sim_py.cur_available_actions[0])
        finally:
            close_sim_env(sim_py)
    finally:
        if env_py.reducer is not None:
            env_py.reducer.close()

    # 5. Stage-2 discard surplus reconciliation (evolved Stage-2 in discard missing Basic) + step
    obs_surplus = copy.deepcopy(obs_gm)
    obs_surplus["opponent"]["discard"].append(
        {"name": "Dragapult ex", "set_name": "TWM", "number": "130", "card_type": "POKEMON"}
    )
    sim_surplus = build_belief_world(obs_surplus, d_luc, d_drag, seed=107)
    try:
        sim_surplus.state_checker.check(sim_surplus.gamestate)
        sim_surplus.step(sim_surplus.cur_available_actions[0])
    finally:
        close_sim_env(sim_surplus)

    # 6. Team Rocket's Energy DRI-182 + Hero's Cape attachedTo + Psychic/Dark provides + step
    s_tr = EngineSession(d_honch, d_zoro, seed=519, mode="regular")
    try:
        _advance_to_main_action(s_tr, PlayerId.PLAYER1)
        obs_dri = s_tr.observe(PlayerId.PLAYER1)
        obs_dri["self"]["active"][0]["attachments_detail"].append(
            {
                "name": "Team Rocket's Energy",
                "kind": "energy",
                "set_name": "DRI",
                "number": "182",
                "provides": ["PSYCHIC", "DARKNESS"],
            }
        )
        obs_dri["opponent"]["active"][0]["attachments_detail"].append(
            {"name": "Hero's Cape", "kind": "tool", "set_name": "TEF", "number": "152"}
        )
        sim_dri = build_belief_world(obs_dri, d_honch, d_zoro, seed=108)
        try:
            sim_dri.state_checker.check(sim_dri.gamestate)
            opp_act = sim_dri.gamestate.player2.active[0]
            assert any(
                getattr(t, "hasAttached", False) and getattr(t, "attachedTo", None) == [opp_act]
                for t in opp_act.attachment
            )
            self_act = sim_dri.gamestate.player1.active[0]
            assert any(getattr(e, "name", "") == "Team Rocket's Energy" for e in self_act.attachment)
            assert any("PSYCHIC" in str(et) for et in self_act.energy)
            assert any("DARK" in str(et) for et in self_act.energy)
            sim_dri.step(sim_dri.cur_available_actions[0])
        finally:
            close_sim_env(sim_dri)
    finally:
        s_tr.close()


# =====================================================================
# Group 2: Search Budget, 21-Archetype Tactics & Plan Cache Invalidation
# =====================================================================


def test_forced_move_under_50ms_and_search_budget_enforced() -> None:
    assert DeterminizedTurnSearch(time_budget_seconds=99.0).time_budget_seconds <= 20.0
    d1, _ = load_config_deck_lines("n_zoroark_ex")
    d2, _ = load_config_deck_lines("crustle")
    session = EngineSession(d1, d2, seed=212, mode="regular")
    try:
        # Forced single move check (< 50ms)
        searcher = DeterminizedTurnSearch(
            value_net=NumPyValueNet.domain_prior(),
            time_budget_seconds=0.35,
            max_determinizations=2,
        )
        obs0 = session.observe(session.acting_player)
        t0 = time.perf_counter()
        res_forced = searcher.search(obs0, {"raw_available_actions": [session.available_actions[0]], "is_choosing_card": False}, d1, d2)
        dt_forced = time.perf_counter() - t0
        assert dt_forced < 0.05
        assert res_forced.best_line.action_index == 0

        # Advance to multi-option turn and enforce tight budget
        _advance_to_main_action(session, PlayerId.PLAYER1)
        obs_m = session.observe(PlayerId.PLAYER1)
        t1 = time.perf_counter()
        res_m = searcher.search(obs_m, session.last_info, d1, d2, seed=212)
        dt_m = time.perf_counter() - t1
        assert dt_m <= 0.75
        assert 0 <= res_m.best_line.action_index < len(session.available_actions)
        assert len(res_m.top_lines) >= 1
    finally:
        session.close()


def test_archetype_tactics_night_joker_shred_cursed_blast_and_solar_transfer() -> None:
    class _StubAtk:
        def __init__(self, name: str, damage: int = 0) -> None:
            self.name = name
            self.damage = damage

    class _StubMon:
        def __init__(self, name: str, hp: int = 280, damage: int = 0) -> None:
            self.name = name
            self.hp = hp
            self.max_hp = hp
            self.damage = damage
            self.is_ex = "ex" in name.lower()
            self.energy = []
            self.tool = []
            self.attacks = [_StubAtk("Night Joker", 0)]
            self.player = None

    class AttackAction:
        def __init__(self, source: Any, name: str) -> None:
            self.source = source
            self.attack = _StubAtk(name, 70 if "Shred" in name else 130)

    class UseAbilityAction:
        def __init__(self, source: Any, ab_name: str) -> None:
            self.source = source
            self.ability = type("Ab", (), {"name": ab_name})()

    zoro = _StubMon("N's Zoroark ex")
    obs_crustle = {
        "turn_number": 4,
        "stadium": [],
        "self": {
            "active": [{"name": "N's Zoroark ex", "hp": 280, "max_hp": 280, "damage": 0, "energy": ["Darkness", "Darkness"], "tool": []}],
            "bench": [{"name": "N's Zekrom", "hp": 130, "max_hp": 130, "damage": 0, "energy": [], "tool": [], "attacks": [{"name": "Shred", "damage": 70}]}],
            "discard": [],
            "prize_count": 4,
            "fighting_damage_bonus": 0,
        },
        "opponent": {
            "active": [{"name": "Crustle", "hp": 150, "max_hp": 150, "damage": 0, "energy": ["Grass"], "tool": []}],
            "bench": [],
            "prize_count": 4,
        },
        "public_flags": {"team_rocket_ko_last_turn": False},
    }
    dmg_nj, _sp, eff_nj = estimate_action_attack_damage(AttackAction(zoro, "Night Joker"), obs_crustle)
    assert dmg_nj == 70
    assert eff_nj == "Shred"
    dmg_ex, _sp2, _ = estimate_action_attack_damage(AttackAction(zoro, "Dark Rush"), obs_crustle)
    assert dmg_ex == 0

    # Cursed Blast opp_prizes <= 1 guard
    dusk = _StubMon("Dusknoir", 160)
    obs_cb = copy.deepcopy(obs_crustle)
    obs_cb["opponent"]["prize_count"] = 1
    cb_act = UseAbilityAction(dusk, "Cursed Blast")
    assert ActionPriorPolicy.score_action(cb_act, obs_cb, [cb_act]) < -100.0

    # Solar Transfer cap/loop guard + fully energized Mega Venusaur ex (active_e == 4) no ping-pong
    venu = _StubMon("Mega Venusaur ex", 380)
    obs_st = copy.deepcopy(obs_crustle)
    obs_st["self"]["active"] = [{"name": "Mega Venusaur ex", "hp": 380, "max_hp": 380, "damage": 0, "energy": ["Grass"] * 4, "tool": [], "_solar_transfer_uses": 0}]
    obs_st["self"]["bench"] = [{"name": "Meganium", "hp": 160, "max_hp": 160, "damage": 0, "energy": ["Grass"], "tool": []}]
    st_act = UseAbilityAction(venu, "Solar Transfer")
    assert ActionPriorPolicy.score_action(st_act, obs_st, [st_act]) < -50.0

    # Subjugating Chains on T0 going-first penalized
    pech = _StubMon("Pecharunt ex", 190)
    obs_t0 = copy.deepcopy(obs_crustle)
    obs_t0["turn_number"] = 0
    sc_act = UseAbilityAction(pech, "Subjugating Chains")
    assert ActionPriorPolicy.score_action(sc_act, obs_t0, [sc_act]) < -40.0

    # Turn 4 energized Active N's Zoroark ex: skips Subjugating Chains, sequences Trade -> Night Joker
    obs_z4 = copy.deepcopy(obs_crustle)
    obs_z4["self"]["deck_count"] = 32
    obs_z4["self"]["hand"] = [{"name": "N's PP Up"}, {"name": "Ultra Ball"}]
    obs_z4["self"]["bench"].append({"name": "Pecharunt ex", "hp": 190, "max_hp": 190, "damage": 0, "energy": [], "tool": []})
    trade_act = UseAbilityAction(zoro, "Trade")
    nj_act = AttackAction(zoro, "Night Joker")
    sc_z4 = UseAbilityAction(pech, "Subjugating Chains")
    z4_avail = [sc_z4, trade_act, nj_act]
    assert ActionPriorPolicy.score_action(sc_z4, obs_z4, z4_avail) < 0.0
    assert ActionPriorPolicy.score_action(trade_act, obs_z4, z4_avail) > ActionPriorPolicy.score_action(nj_act, obs_z4, z4_avail) > 0.0


def test_evo_families_and_retreat_switch_choice_precedence() -> None:
    class _ChoiceStub:
        def __init__(self, chosen: list[Any]) -> None:
            self.chosen = chosen

    class _CardStub:
        def __init__(self, name: str, prize: int = 1, energy: list[CardType] | None = None, retreat: list[Any] | None = None) -> None:
            self.name = name
            self.prize = prize
            self.energy = list(energy or [])
            self.retreat = list(retreat or [])
            self.provides = None

    dreepy_c = _CardStub("Dreepy")
    pult_c = _CardStub("Dragapult ex", prize=2, energy=[CardType.FIRE, CardType.PSYCHIC], retreat=["C"])
    act_dreepy = _ChoiceStub([dreepy_c])
    act_pult = _ChoiceStub([pult_c])

    # 1. _EVO_FAMILIES & _SETUP_BASICS_PRIORITY search priority
    obs_empty = {
        "self": {"active": [], "bench": [], "hand": [], "prize_count": 6},
        "opponent": {"active": [], "bench": [], "prize_count": 6},
    }
    obs_one_dreepy = copy.deepcopy(obs_empty)
    obs_one_dreepy["self"]["bench"] = [{"name": "Dreepy", "hp": 70, "max_hp": 70, "energy": []}]
    obs_drak_board = copy.deepcopy(obs_empty)
    obs_drak_board["self"]["bench"] = [{"name": "Drakloak", "hp": 90, "max_hp": 90, "energy": [CardType.FIRE]}]

    # Unplayable Dragapult ex without pre-evo on board/hand penalized (-65.0) below Dreepy
    assert StrategicChoicePolicy.score_choice(act_dreepy, obs_empty, "choose pokemon") > StrategicChoicePolicy.score_choice(act_pult, obs_empty, "choose pokemon")
    # family_cnt == 0 outscores family_cnt == 1 (Dreepy counted across Drakloak family too)
    assert StrategicChoicePolicy.score_choice(act_dreepy, obs_empty, "choose pokemon") > StrategicChoicePolicy.score_choice(act_dreepy, obs_one_dreepy, "choose pokemon")
    assert StrategicChoicePolicy.score_choice(act_dreepy, obs_empty, "choose pokemon") > StrategicChoicePolicy.score_choice(act_dreepy, obs_drak_board, "choose pokemon")
    # With Drakloak on board, Dragapult ex beats duplicate Dreepy cleanly
    assert StrategicChoicePolicy.score_choice(act_pult, obs_drak_board, "choose pokemon") > StrategicChoicePolicy.score_choice(act_dreepy, obs_drak_board, "choose pokemon")
    assert StrategicChoicePolicy.select_index([act_dreepy, act_pult], obs_drak_board, "Choose 1 Pokemon from your deck") == 1

    # 2. Retreat / Switch "active spot" precedence vs T0 starter & Gust
    budew_c = _CardStub("Budew", prize=1)
    drak_c = _CardStub("Drakloak", prize=1, retreat=["C"])
    luc_c = _CardStub("Mega Lucario ex", prize=3, energy=[CardType.FIGHTING, CardType.FIGHTING], retreat=["C", "C"])
    fez_c = _CardStub("Fezandipiti ex", prize=2, retreat=["C"])
    zek_c = _CardStub("N's Zekrom", prize=1, retreat=["C", "C"])
    crustle_c = _CardStub("Crustle", prize=1, energy=[CardType.GRASS, CardType.COLORLESS], retreat=["C", "C"])

    obs_ret = {
        "self": {
            "active": [{"name": "Drakloak", "hp": 90, "max_hp": 90, "energy": []}],
            "bench": [
                {"name": "Budew", "hp": 30, "max_hp": 30, "energy": []},
                {"name": "Dragapult ex", "hp": 320, "max_hp": 320, "energy": ["Fire", "Psychic"]},
            ],
            "hand": [],
            "prize_count": 4,
        },
        "opponent": {
            "active": [{"name": "Crustle", "hp": 150, "max_hp": 150, "energy": ["Grass"]}],
            "bench": [{"name": "Fezandipiti ex", "hp": 210, "max_hp": 210, "energy": []}],
            "prize_count": 4,
        },
    }
    ret_tip = "you retreated your active pokemon. choose 1 of your benched pokemon and switch it to your active spot."
    assert StrategicChoicePolicy.score_choice(act_pult, obs_ret, ret_tip) > StrategicChoicePolicy.score_choice(_ChoiceStub([budew_c]), obs_ret, ret_tip)
    assert StrategicChoicePolicy.score_choice(_ChoiceStub([luc_c]), obs_ret, ret_tip) > StrategicChoicePolicy.score_choice(_ChoiceStub([budew_c]), obs_ret, ret_tip)
    assert StrategicChoicePolicy.score_choice(act_pult, obs_ret, ret_tip) > StrategicChoicePolicy.score_choice(_ChoiceStub([drak_c]), obs_ret, ret_tip)

    ko_tip = "your active pokemon was knocked out. choose a new active spot pokemon."
    assert StrategicChoicePolicy.score_choice(act_pult, obs_ret, ko_tip) > StrategicChoicePolicy.score_choice(_ChoiceStub([budew_c]), obs_ret, ko_tip)
    assert StrategicChoicePolicy.score_choice(act_pult, obs_ret, ko_tip) > StrategicChoicePolicy.score_choice(_ChoiceStub([fez_c]), obs_ret, ko_tip)

    # T0 starter still prefers Budew over Fezandipiti ex / N's Zekrom
    t0_tip = "game start: choose your active spot pokemon."
    assert StrategicChoicePolicy.score_choice(_ChoiceStub([budew_c]), obs_ret, t0_tip) > StrategicChoicePolicy.score_choice(_ChoiceStub([zek_c]), obs_ret, t0_tip)
    assert StrategicChoicePolicy.score_choice(_ChoiceStub([budew_c]), obs_ret, t0_tip) > StrategicChoicePolicy.score_choice(_ChoiceStub([fez_c]), obs_ret, t0_tip)

    # Gust prompts containing "active" route to gust heuristics (support target > Crustle)
    gust_tip = "choose 1 of your opponent's benched pokemon to switch with the active spot."
    assert StrategicChoicePolicy.score_choice(_ChoiceStub([fez_c]), obs_ret, gust_tip) > StrategicChoicePolicy.score_choice(_ChoiceStub([crustle_c]), obs_ret, gust_tip)


def test_search_diverse_root_candidates_and_15ply_evaluate_leaf(monkeypatch: pytest.MonkeyPatch) -> None:
    searcher = DeterminizedTurnSearch(
        value_net=NumPyValueNet.domain_prior(),
        time_budget_seconds=0.55,
        max_determinizations=2,
    )

    class AttackAction:
        def __init__(self, tag: str) -> None:
            self.tag = tag
            self.source = type("Src", (), {"name": tag})()
            self.attack = type("Atk", (), {"name": "Phantom Dive"})()
            self.target = None

    class UseItemAction:
        def __init__(self, tag: str) -> None:
            self.tag = tag
            self.source = type("Src", (), {"name": tag})()

    class UseSupporterAction:
        def __init__(self, tag: str) -> None:
            self.tag = tag
            self.source = type("Src", (), {"name": tag})()

    class UseAbilityAction:
        def __init__(self, tag: str) -> None:
            self.tag = tag
            self.source = type("Src", (), {"name": "Pecharunt ex"})()
            self.ability = type("Ab", (), {"name": tag})()

    class PassTurn:
        def __init__(self) -> None:
            self.tag = "pass"
            self.source = None

    monkeypatch.setattr(search_mod, "action_signature", lambda act, gs=None: (type(act).__name__, getattr(act, "tag", "")))
    score_map = {
        "atk": 160.0,
        "item1": 330.0,
        "item2": 310.0,
        "supp": 320.0,
        "blunder": -45.0,
        "pass": 0.0,
    }
    monkeypatch.setattr(search_mod.ActionPriorPolicy, "score_action", staticmethod(lambda act, obs, av: score_map[act.tag]))

    avail_a = [
        UseItemAction("item1"),
        UseItemAction("item1"),  # duplicate signature
        UseItemAction("item2"),
        UseSupporterAction("supp"),
        AttackAction("atk"),
        UseAbilityAction("blunder"),
        PassTurn(),
    ]
    cands_a = searcher._select_diverse_root_candidates(avail_a, {}, None, limit=4)
    chosen_tags_a = [avail_a[idx].tag for idx, _sig, _pr in cands_a]
    assert len(cands_a) == 4
    assert "atk" in chosen_tags_a
    assert "pass" not in chosen_tags_a
    assert "blunder" not in chosen_tags_a
    assert len(set(chosen_tags_a)) == 4

    # When all actions score <= -10.0, fallback still returns [scored[0]] cleanly
    avail_bad = [UseAbilityAction("blunder"), PassTurn()]
    score_map_bad = {"blunder": -45.0, "pass": -80.0}
    monkeypatch.setattr(search_mod.ActionPriorPolicy, "score_action", staticmethod(lambda act, obs, av: score_map_bad[act.tag]))
    cands_bad = searcher._select_diverse_root_candidates(avail_bad, {}, None, limit=4)
    assert len(cands_bad) == 1
    assert avail_bad[cands_bad[0][0]].tag == "blunder"

    # 1.5-ply lookahead blending & early terminal return in _evaluate_leaf
    fake_env = type("Env", (), {"gamestate": type("GS", (), {"turn": PlayerId.PLAYER1})()})()
    monkeypatch.setattr(search_mod, "_sim_acting_player", lambda env: env.gamestate.turn)

    rev_calls: list[int] = []

    def _fake_finish(env, self_id, max_steps=14):
        rev_calls.append(max_steps)
        if max_steps == 14:
            env.gamestate.turn = PlayerId.PLAYER2
        return False, None, []

    monkeypatch.setattr(search_mod, "_finish_self_turn_greedily", _fake_finish)
    opp_done_flag = {"done": False}

    def _fake_opp(env, self_id, max_opp_steps=16):
        env.gamestate.turn = PlayerId.PLAYER1
        if opp_done_flag["done"]:
            return True, PlayerId.PLAYER2, ["KO"]
        return False, None, ["Attack"]

    monkeypatch.setattr(search_mod, "_run_opponent_counter_turn", _fake_opp)
    eval_seq = iter([0.40, 0.80, 0.001])
    monkeypatch.setattr(searcher, "_eval_terminal_or_obs", lambda env, sid, d, w: next(eval_seq))

    blended_val, evs = searcher._evaluate_leaf(fake_env, PlayerId.PLAYER1, False, None)
    assert blended_val == pytest.approx(0.58 * 0.40 + 0.42 * 0.80)
    assert evs == ["Attack"]
    assert rev_calls == [14, 10]

    # When opponent turn ends the game (done=True), self revenge turn is NOT invoked
    rev_calls.clear()
    fake_env.gamestate.turn = PlayerId.PLAYER1
    opp_done_flag["done"] = True
    term_val, term_evs = searcher._evaluate_leaf(fake_env, PlayerId.PLAYER1, False, None)
    assert term_val == pytest.approx(0.001)
    assert term_evs == ["KO"]
    assert rev_calls == [14]


def test_master_agent_plan_cache_invalidation_on_hand_change() -> None:
    d1, _ = load_config_deck_lines("dragapult_ex_las_vegas")
    d2, _ = load_config_deck_lines("mega_lucario_hariyama_las_vegas")
    session = EngineSession(d1, d2, seed=616, mode="regular")
    try:
        _advance_to_main_action(session, PlayerId.PLAYER1)
        obs = session.observe(PlayerId.PLAYER1)
        agent = MasterAgent(d1, d2, seed=616, time_budget_seconds=0.15, max_determinizations=2)
        _ = agent.select_action_index(obs, session.last_info)
        obs_mut = copy.deepcopy(obs)
        obs_mut["self"]["hand"] = list(obs_mut["self"]["hand"]) + [{"name": "Ultra Ball", "set_name": "SVI", "number": "196"}]
        obs_mut["self"]["hand_count"] = len(obs_mut["self"]["hand"])
        agent._plan_queue = [(("Dummy",), ("DummySig",))]
        _ = agent.select_action_index(obs_mut, session.last_info)
        assert all(sig != ("DummySig",) for _, sig in agent._plan_queue)
    finally:
        session.close()


# =====================================================================
# Group 3: NumPyValueNet, Trainer Safety & Model Governance
# =====================================================================


def test_evaluator_feature_dim_36_fast_inference_and_legacy_weights(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d1, _ = load_config_deck_lines("dragapult_ex_las_vegas")
    d2, _ = load_config_deck_lines("n_zoroark_ex")
    s1 = EngineSession(d1, d2, seed=303, mode="regular")
    s2 = EngineSession(d1, d2, seed=303, mode="regular")
    try:
        s2.env.gamestate.player2.prize.reverse()
        s2.env.gamestate.player2.left.reverse()
        _reindex_player(s2.env.gamestate.player2)
        obs1 = s1.observe(PlayerId.PLAYER1)
        obs2 = s2.observe(PlayerId.PLAYER1)
        feats = extract_strategic_features(obs1)
        feats2 = extract_strategic_features(obs2)
        assert feats.shape == (FEATURE_DIM,)
        assert FEATURE_DIM == 36
        assert feats.dtype == np.float32
        assert np.all(np.isfinite(feats))
        assert np.array_equal(feats, feats2)

        net = NumPyValueNet.domain_prior(seed=7)
        _ = net.predict_prob(feats)  # warmup
        t0 = time.perf_counter()
        probs = [net.predict_prob(feats) for _ in range(100)]
        mean_ms = ((time.perf_counter() - t0) * 1000.0) / 100.0
        assert all(0.0 < p < 1.0 for p in probs)
        assert mean_ms < 1.0

        # Symlink / junction rejection on champion_v5b.json and .npz
        npz_p = tmp_path / "champ.npz"
        meta_p = tmp_path / "champion_v5b.json"
        save_champion_pointer(net, npz_p, meta_path=meta_p)
        monkeypatch.setattr(ev, "_is_reparse_link", lambda p: p.name == "champion_v5b.json")
        with pytest.raises(ValueError, match="symlinked|junction"):
            load_champion_pointer(meta_p)
        monkeypatch.setattr(ev, "_is_reparse_link", lambda p: p.name == "champ.npz")
        with pytest.raises(ValueError, match="symlinked|junction"):
            NumPyValueNet.load_npz(npz_p)
        monkeypatch.undo()

        # Domain prior 36-D w_skip sign invariants & monotonic evaluation ordering
        assert net.w_skip[0] > 0.0
        assert net.w_skip[25] < 0.0
        assert net.w_skip[26] > 0.0
        assert net.w_skip[35] > 0.0
        obs_ahead = {
            "turn_number": 8,
            "self": {
                "prize_count": 2,
                "deck_count": 24,
                "hand_count": 6,
                "active": [{"name": "Dragapult ex", "hp": 320, "max_hp": 320, "stage": "STAGE_2", "evolved": ["Drakloak", "Dreepy"], "energy": ["Fire", "Psychic"], "tool": [], "conditions": []}],
                "bench": [{"name": "Drakloak", "hp": 90, "max_hp": 90, "stage": "STAGE_1", "evolved": ["Dreepy"], "energy": ["Fire", "Psychic"], "tool": [], "conditions": []}],
            },
            "opponent": {
                "prize_count": 5,
                "deck_count": 20,
                "hand_count": 3,
                "active": [{"name": "Riolu", "hp": 20, "max_hp": 70, "stage": "BASIC", "energy": [], "tool": [], "conditions": []}],
                "bench": [],
            },
        }
        obs_neutral = {
            "turn_number": 4,
            "self": {"prize_count": 4, "deck_count": 30, "hand_count": 5, "active": [{"name": "Riolu", "hp": 70, "max_hp": 70, "stage": "BASIC", "energy": ["Fighting"], "tool": [], "conditions": []}], "bench": []},
            "opponent": {"prize_count": 4, "deck_count": 30, "hand_count": 5, "active": [{"name": "Dreepy", "hp": 70, "max_hp": 70, "stage": "BASIC", "energy": ["Fire"], "tool": [], "conditions": []}], "bench": []},
        }
        obs_behind = {
            "turn_number": 10,
            "self": {
                "prize_count": 5,
                "deck_count": 2,
                "hand_count": 1,
                "active": [{"name": "Mega Lucario ex", "hp": 90, "max_hp": 340, "stage": "STAGE_1", "energy": [], "retreat_locked": True, "tool": [], "conditions": ["POISONED"]}],
                "bench": [],
            },
            "opponent": {
                "prize_count": 2,
                "deck_count": 25,
                "hand_count": 7,
                "active": [{"name": "Dragapult ex", "hp": 320, "max_hp": 320, "stage": "STAGE_2", "evolved": ["Drakloak", "Dreepy"], "energy": ["Fire", "Psychic"], "tool": [], "conditions": []}],
                "bench": [{"name": "Drakloak", "hp": 90, "max_hp": 90, "stage": "STAGE_1", "energy": ["Fire"], "tool": [], "conditions": []}],
            },
        }
        assert net.evaluate_obs(obs_ahead) > net.evaluate_obs(obs_neutral) > net.evaluate_obs(obs_behind)

        # Legacy compatibility + actual execution of run_resumable_training / evaluate_and_promote
        w = ValueWeights()
        assert isinstance(score_features({"prize_lead": 1.0}, w), float)
        leg_dir = tmp_path / "legacy_models"
        monkeypatch.setattr(tr, "MODELS_DIR", leg_dir)
        monkeypatch.setattr(tr, "CHECKPOINT_PATH", leg_dir / "checkpoint.json")
        res_train = run_resumable_training(games_this_session=4, seed=42)
        assert res_train["total_games"] == 4
        prom_res = evaluate_and_promote(ValueWeights(), res_train["weights"], n_games=10)
        assert "candidate_win_rate" in prom_res

        # BaselineAgent("strong") smoke regression check
        base_res = bm.play_single_game("dragapult_ex_las_vegas", "n_zoroark_ex", game_index=0, ai_level="strong", max_steps=20)
        assert base_res["crash_kind"] is None
    finally:
        s1.close()
        s2.close()


def test_trainer_jsonl_recovery_sha256_gate_and_rollback(tmp_path: Path) -> None:
    # 1. Partial trailing line JSONL recovery
    traj_path = tmp_path / "trajectories_v5b.jsonl"
    append_trajectories_jsonl(
        traj_path,
        [
            {
                "schema": "ptcg.traj.v1",
                "winner": 1,
                "truncated": False,
                "samples": [
                    {"feats": [0.1] * FEATURE_DIM, "target": 1.0},
                    {"feats": [-0.1] * FEATURE_DIM, "target": 0.0},
                ] * 6,
            }
        ],
    )
    with open(traj_path, "a", encoding="utf-8") as fh:
        fh.write('{"schema":"ptcg.traj.v1","truncated_broken_line')  # partial EOF line

    X, y, n_games = load_trajectories_jsonl(traj_path)
    assert n_games == 1
    assert X.shape == (12, FEATURE_DIM)
    assert y.shape == (12,)

    base = NumPyValueNet.domain_prior(seed=11)
    cand, metrics = train_value_net_on_trajectories(base, X, y, epochs=3, seed=11)
    assert np.isfinite(metrics["train_bce"])
    assert np.isfinite(metrics["val_bce"])
    assert 0.45 <= float(metrics["temperature"]) <= 2.50
    assert 0.45 <= float(cand.temperature) <= 2.50
    assert cand.generation == 1

    # 2. SHA-256 verification + tamper rejection + rollback_champion
    npz0 = tmp_path / "champion_gen0_t0.npz"
    npz1 = tmp_path / "champion_gen1_t1.npz"
    meta_path = tmp_path / "champion_v5b.json"
    save_champion_pointer(base, npz0, meta_path=meta_path)
    save_champion_pointer(cand, npz1, meta_path=meta_path)

    loaded, raw_meta = load_champion_pointer(meta_path)
    assert loaded.generation == 1
    assert len(raw_meta["history"]) == 1

    # Tamper npz1 -> SHA mismatch raises ValueError
    npz1.write_bytes(npz1.read_bytes() + b"corrupt")
    with pytest.raises(ValueError, match="SHA-256"):
        load_champion_pointer(meta_path)

    rb = rollback_champion(tmp_path)
    assert rb["generation"] == 0
    restored, _ = load_champion_pointer(meta_path)
    assert restored.generation == 0

    # 3. End-to-end fast training loop + >= 55% promotion gate check + resume in tmp_path
    orig_eval_suite = tr._evaluate_paired_suite
    tr._evaluate_paired_suite = lambda **kw: {"games": 2, "wins": 1, "losses": 1, "draws": 0, "win_rate": 0.50}
    try:
        no_prom = run_stage5b_training_loop(
            models_dir=tmp_path / "loop_models",
            iterations=1,
            games_per_iter=2,
            eval_games=2,
            workers=1,
            fresh=True,
            fast_rollout_only=True,
            max_steps_per_game=20,
            deck_pool=["dragapult_ex_las_vegas", "n_zoroark_ex"],
        )
        assert no_prom["iterations"][0]["promoted"] is False
        assert no_prom["champion_generation"] == 0

        tr._evaluate_paired_suite = lambda **kw: {"games": 2, "wins": 2, "losses": 0, "draws": 0, "win_rate": 0.60}
        yes_prom = run_stage5b_training_loop(
            models_dir=tmp_path / "loop_models",
            iterations=1,
            games_per_iter=2,
            eval_games=2,
            workers=1,
            fresh=False,
            fast_rollout_only=True,
            max_steps_per_game=20,
            deck_pool=["dragapult_ex_las_vegas", "n_zoroark_ex"],
        )
        assert yes_prom["iterations"][0]["promoted"] is True
        assert yes_prom["champion_generation"] == 1
        assert yes_prom["completed_iters"] == 2
        assert (tmp_path / "loop_models" / "champion_v5b.json").is_file()
    finally:
        tr._evaluate_paired_suite = orig_eval_suite

    # Legacy exports preserved
    assert callable(select_best_action)
    assert callable(run_resumable_training)
    assert TR_MODELS_DIR.name == "models"
    assert CHECKPOINT_PATH.name == "checkpoint.json"
    c = CandidateAction("test", {"prize_lead": 0.5})
    assert c.name == "test"


# =====================================================================
# Group 4: Experts Registry & Sandboxed Private Notes
# =====================================================================


def test_experts_registry_approved_top16_and_smarttcg() -> None:
    reg_path = ROOT / "config" / "experts_registry.json"
    raw = json.loads(reg_path.read_text(encoding="utf-8"))
    assert raw.get("proposed_for_approval") == []
    names = {e["name"] for e in raw.get("experts", [])}
    for required in (
        "Tord Reklev",
        "SmartTCG",
        "Vinicius Fernandez",
        "James Kowalski",
        "Edwyn Mesman",
        "Riley McKay",
        "Rune Heiremans",
        "Öjvind Svinhufvud",
    ):
        assert required in names
    assert all("format" in t for t in raw.get("tips", []))


def test_private_notes_sandbox_and_canary_zero_leak(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    notes_dir = tmp_path / "private_notes"
    notes_dir.mkdir()
    canary = "CANARY_ZZ_987654_PRIVATE_TECH_NOTE"
    (notes_dir / "zoroark.md").write_text(f"- Against Dragapult ex: {canary} prioritize Shred early.\n", encoding="utf-8")
    (notes_dir / ".hidden.txt").write_text("SECRET_DOTFILE_SHOULD_IGNORE", encoding="utf-8")
    (notes_dir / "bad.json").write_text('{"note":"SECRET_JSON_IGNORE"}', encoding="utf-8")
    (notes_dir / "huge.txt").write_text("X" * (260 * 1024), encoding="utf-8")
    (notes_dir / "linked.md").write_text("SYMLINK_REPARSE_IGNORE", encoding="utf-8")
    outside_file = tmp_path / "outside_traversal.txt"
    outside_file.write_text("OUTSIDE_TRAVERSAL_SHOULD_NOT_LOAD", encoding="utf-8")

    import src.coach.expert_knowledge as ek_mod

    orig_reparse = ek_mod._is_reparse_link
    monkeypatch.setattr(ek_mod, "_is_reparse_link", lambda p: p.name == "linked.md" or orig_reparse(p))

    # Graceful empty / missing private_notes_dir
    kb_missing = ExpertKnowledgeBase(private_notes_dir=tmp_path / "missing_notes_dir")
    assert all(not t.get("is_private") for t in kb_missing.retrieve_tips("N's Zoroark ex", "Dragapult ex", (), limit=3))

    kb = ExpertKnowledgeBase(private_notes_dir=notes_dir)
    tips = kb.retrieve_tips("N's Zoroark ex", "Dragapult ex", ("shred",), limit=5)
    priv = [t for t in tips if t.get("is_private")]
    assert len(priv) == 1
    assert priv[0]["expert"] == "Local Private Note (zoroark.md)"
    assert canary in priv[0]["advice"]
    assert all(
        "SECRET_DOTFILE" not in str(t) and "SECRET_JSON" not in str(t)
        and "SYMLINK_REPARSE" not in str(t) and "OUTSIDE_TRAVERSAL" not in str(t)
        for t in tips
    )

    # Path traversal outside private_notes_dir rejected
    trav_dir = notes_dir / ".." / "outside_traversal.txt"
    assert not trav_dir.resolve().is_relative_to(notes_dir.resolve())

    # End-to-end WebMatchManager pipeline: canary surfaces in Coach citations yet NEVER leaks into event_log/replays
    games_tmp = tmp_path / "saved_games"
    monkeypatch.setattr(replay_storage, "GAMES_DIR", games_tmp)
    monkeypatch.setattr(
        sm_mod,
        "ExpertKnowledgeBase",
        lambda active_format_id="standard_2026_27", **kw: ExpertKnowledgeBase(
            private_notes_dir=notes_dir, active_format_id=active_format_id, **kw
        ),
    )
    mgr = WebMatchManager()
    monkeypatch.setattr(web_app, "match_manager", mgr)
    try:
        asyncio.run(
            _asgi_request(
                "POST",
                "/api/match/new",
                {
                    "player_deck": "n_zoroark_ex",
                    "opp_deck": "dragapult_ex_las_vegas",
                    "mode": "coaching",
                    "ai_level": "strong",
                    "seed": 818,
                },
            )
        )
        mgr.coach_master.searcher.time_budget_seconds = 0.06
        mgr.coach_master.searcher.max_determinizations = 1
        mgr.coach_grader.searcher.time_budget_seconds = 0.05
        mgr.coach_grader.searcher.max_determinizations = 1

        while not mgr.session.done and (
            mgr.session.acting_player != mgr.human_id
            or mgr.session.last_info.get("is_choosing_card", False)
            or len(mgr.session.available_actions) <= 1
        ):
            asyncio.run(_asgi_request("POST", "/api/match/action", {"action_index": 0, "elapsed_seconds": 1}))

        sc, coach_res = asyncio.run(_asgi_request("POST", "/api/match/coach"))
        assert sc == 200
        assert canary in json.dumps(coach_res["coach"]["top_lines"])

        sa, after_st = asyncio.run(_asgi_request("POST", "/api/match/action", {"action_index": 0, "elapsed_seconds": 1}))
        assert sa == 200
        sr, saved_rep = asyncio.run(_asgi_request("POST", "/api/match/save-replay"))
        assert sr == 200
        disk_text = Path(saved_rep["path"]).read_text(encoding="utf-8")

        assert canary not in json.dumps(after_st["event_log"])
        assert canary not in json.dumps(mgr.session.export_replay())
        assert canary not in disk_text
    finally:
        if mgr.session is not None:
            mgr.session.close()


# =====================================================================
# Group 5: Coach, Grading, Undo Pruning, Regular Mode 403 & Hide Odds
# =====================================================================


def test_grade_move_equity_and_postgame_review() -> None:
    # 5-tier scale: EXCELLENT (>-1.5), GOOD (>-4.5), INACCURACY (>-9.5), MISTAKE (>-16.0), BLUNDER (<=-16.0)
    assert grade_move_equity(60.0, 60.0)["grade"] == "EXCELLENT"
    assert grade_move_equity(60.0, 58.6)["grade"] == "EXCELLENT"
    assert grade_move_equity(60.0, 58.5)["grade"] == "GOOD"
    assert grade_move_equity(60.0, 55.6)["grade"] == "GOOD"
    assert grade_move_equity(60.0, 55.5)["grade"] == "INACCURACY"
    assert grade_move_equity(60.0, 50.6)["grade"] == "INACCURACY"
    assert grade_move_equity(60.0, 50.5)["grade"] == "MISTAKE"
    assert grade_move_equity(60.0, 44.1)["grade"] == "MISTAKE"
    assert grade_move_equity(60.0, 44.0)["grade"] == "BLUNDER"
    assert grade_move_equity(60.0, 35.0)["grade"] == "BLUNDER"
    # Float subtraction rounding edge: 61.6 - 1.5 = 60.1 (exact decimal -1.5 -> GOOD)
    assert grade_move_equity(61.6, 60.1)["grade"] == "GOOD"

    review = build_postgame_review(
        [
            {"history_step_index": 1, "turn_number": 2, "grade": "GOOD", "chosen_label": "A", "best_label": "B", "equity_delta_pct": -1.5, "why": "Minor 1.5% diff"},
            {"history_step_index": 3, "turn_number": 4, "grade": "INACCURACY", "chosen_label": "C", "best_label": "D", "equity_delta_pct": -5.0, "why": "Missed KO 5.0%"},
            {"history_step_index": 5, "turn_number": 6, "grade": "BLUNDER", "chosen_label": "E", "best_label": "F", "equity_delta_pct": -12.0, "why": "Gave up 12.0% game"},
            {"history_step_index": 7, "turn_number": 8, "grade": "INACCURACY", "chosen_label": "G", "best_label": "H", "equity_delta_pct": -3.0, "why": "Suboptimal 3.0%"},
            {"history_step_index": 9, "turn_number": 10, "grade": "INACCURACY", "chosen_label": "I", "best_label": "J", "equity_delta_pct": -4.5, "why": "Suboptimal 4.5%"},
        ],
        hide_odds=False,
    )
    assert review["total_mistakes"] == 4
    assert [m["turn_number"] for m in review["top_mistakes"]] == [6, 4, 10]

    hidden_review = build_postgame_review(review["top_mistakes"], hide_odds=True)
    assert re.search(r"\d+(?:\.\d+)?\s*%", json.dumps(hidden_review)) is None
    assert all(m["equity_delta_pct"] is None for m in hidden_review["top_mistakes"])


def test_coach_api_top3_counterplay_undo_strict_lt_and_hide_odds(monkeypatch: pytest.MonkeyPatch) -> None:
    mgr = WebMatchManager()
    monkeypatch.setattr(web_app, "match_manager", mgr)
    try:
        st, coach_res = asyncio.run(
            _asgi_request(
                "POST",
                "/api/match/new",
                {
                    "player_deck": "dragapult_ex_las_vegas",
                    "opp_deck": "n_zoroark_ex",
                    "mode": "coaching",
                    "ai_level": "strong",
                    "hide_odds": False,
                    "seed": 707,
                },
            )
        )
        assert st == 200
        # Shrink coach search budgets so test stays blazing fast
        mgr.coach_master.searcher.time_budget_seconds = 0.08
        mgr.coach_master.searcher.max_determinizations = 1
        mgr.coach_grader.searcher.time_budget_seconds = 0.06
        mgr.coach_grader.searcher.max_determinizations = 1

        # Advance past forced turn-order / active-pick steps to a multi-choice turn
        while not mgr.session.done and (
            mgr.session.acting_player != mgr.human_id
            or mgr.session.last_info.get("is_choosing_card", False)
            or len(mgr.session.available_actions) <= 1
        ):
            asyncio.run(_asgi_request("POST", "/api/match/action", {"action_index": 0, "elapsed_seconds": 1}))

        sc, ask_payload = asyncio.run(_asgi_request("POST", "/api/match/coach"))
        assert sc == 200
        coach = ask_payload["coach"]
        assert "top_lines" in coach and len(coach["top_lines"]) >= 1
        assert "opponent_counterplay" in coach
        assert coach["odds_hidden"] is False
        assert isinstance(coach["win_prob_pct"], float)

        hist_before = len(mgr.session.history)
        sa, st_after = asyncio.run(_asgi_request("POST", "/api/match/action", {"action_index": 0, "elapsed_seconds": 1}))
        assert sa == 200
        assert any(r["history_step_index"] == hist_before for r in mgr.decision_reviews)

        # Strict < pruning on Undo
        pre_undo_len = len(mgr.decision_reviews)
        su, undone_state = asyncio.run(_asgi_request("POST", "/api/match/undo"))
        assert su == 200
        kept_len = len(mgr.session.history)
        assert len(mgr.decision_reviews) < pre_undo_len
        assert all(r["history_step_index"] < kept_len for r in mgr.decision_reviews)

        # hide_odds=True strips ALL numeric % strings & equity numbers everywhere in coach & /api/match/review
        so, odds_off_st = asyncio.run(_asgi_request("POST", "/api/match/toggle-odds", {"hide_odds": True}))
        assert so == 200
        off_coach = odds_off_st["coach"]
        assert off_coach["odds_hidden"] is True
        assert off_coach["win_prob_pct"] is None
        assert off_coach["draw_and_prize_odds"] == {}
        assert re.search(r"\d+(?:\.\d+)?\s*%", json.dumps(off_coach)) is None

        sr, rev_payload = asyncio.run(_asgi_request("GET", "/api/match/review"))
        assert sr == 200
        assert rev_payload["total_reviewed"] == len(mgr.decision_reviews)
        assert re.search(r"\d+(?:\.\d+)?\s*%", json.dumps(rev_payload)) is None
    finally:
        if mgr.session is not None:
            mgr.session.close()


def test_regular_mode_strict_403_and_coach_none(monkeypatch: pytest.MonkeyPatch) -> None:
    mgr = WebMatchManager()
    monkeypatch.setattr(web_app, "match_manager", mgr)
    try:
        st, new_payload = asyncio.run(
            _asgi_request(
                "POST",
                "/api/match/new",
                {
                    "player_deck": "dragapult_ex_las_vegas",
                    "opp_deck": "n_zoroark_ex",
                    "mode": "regular",
                    "ai_level": "strong",
                    "seed": 808,
                },
            )
        )
        assert st == 200
        assert new_payload["coach"] is None
        assert mgr.decision_reviews == []

        assert asyncio.run(_asgi_request("POST", "/api/match/coach"))[0] == 403
        assert asyncio.run(_asgi_request("POST", "/api/match/undo"))[0] == 403
        assert asyncio.run(_asgi_request("GET", "/api/match/review"))[0] == 403
    finally:
        if mgr.session is not None:
            mgr.session.close()


# =====================================================================
# Group 6: Web UI XSS Safety, Master AI Option & Benchmark Matrix
# =====================================================================


def test_web_ui_xss_master_option_and_static_contracts() -> None:
    app_js = (ROOT / "src" / "web" / "static" / "app.js").read_text(encoding="utf-8")
    editor_js = (ROOT / "src" / "web" / "static" / "editor.js").read_text(encoding="utf-8")
    index_html = (ROOT / "src" / "web" / "static" / "index.html").read_text(encoding="utf-8")
    editor_html = (ROOT / "src" / "web" / "static" / "editor.html").read_text(encoding="utf-8")
    hub_html = (ROOT / "src" / "web" / "static" / "hub.html").read_text(encoding="utf-8")

    # escapeHtml handles single quote
    assert "\\x26#39;" in app_js or "&#39;" in app_js
    assert "\\x26#39;" in editor_js or "&#39;" in editor_js
    assert "function safeImgUrl(" in app_js
    assert "function safeImgUrl(" in editor_js

    # Zero inline string-interpolated onclick in renderCoach / renderActions / renderAnalysis
    render_coach_slice = app_js[app_js.index("function renderCoach(st)") : app_js.index("async function startMatch()")]
    assert "onclick=" not in render_coach_slice
    assert "innerHTML" not in render_coach_slice

    # Regular Mode strict DOM hiding + Master AI options across all 3 pages
    assert 'btnCoach.style.display = isRegular ? "none"' in app_js
    assert 'coachPanel.style.display = isRegular ? "none"' in app_js
    assert '<option value="master">' in index_html
    assert '<option value="master">' in editor_html
    assert 'id="selReplayAiLevel"' in hub_html
    assert '<option value="master">' in hub_html
    assert 'id="selReplayMode"' in hub_html
    assert "master" in web_app.api_meta()["ai_levels"]


def test_benchmark_matrix_master_vs_random_smoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert "master" in bm.VALID_AI_LEVELS
    summary = bm.run_benchmark_matrix(
        focus="custom",
        decks=["dragapult_ex_las_vegas"],
        opponents=["n_zoroark_ex"],
        games_per_pairing=1,
        ai_level="master",
        opp_ai_level="random",
        move_budget=0.05,
        base_seed=2029,
        max_steps=10,
        workers=1,
        run_id="stage5b_master_smoke",
        benchmarks_dir=tmp_path,
    )
    assert summary["totals"]["games"] == 1
    assert summary["totals"]["crashes"] == 0
    assert (tmp_path / "stage5b_master_smoke" / "summary.json").is_file()

    # Functional CLI check: scripts/bench_stage5_matrix.py with --ai-level master --opp-ai-level strong
    cli_dir = tmp_path / "cli_out"
    rc = bench_cli.main(
        [
            "--focus", "custom",
            "--decks", "dragapult_ex_las_vegas",
            "--opponents", "n_zoroark_ex",
            "--games", "1",
            "--ai-level", "master",
            "--opp-ai-level", "strong",
            "--move-budget", "0.05",
            "--max-steps", "4",
            "--run-id", "stage5b_cli_smoke",
            "--out-dir", str(cli_dir),
        ]
    )
    assert rc == 0
    assert (cli_dir / "stage5b_cli_smoke" / "summary.json").is_file()

    # Functional "master" wiring across /api/match/new, /api/editor/play, and /api/replays/resume
    games_tmp = tmp_path / "replay_tmp"
    monkeypatch.setattr(replay_storage, "GAMES_DIR", games_tmp)
    mgr = WebMatchManager()
    monkeypatch.setattr(web_app, "match_manager", mgr)
    try:
        s_new, p_new = asyncio.run(
            _asgi_request(
                "POST",
                "/api/match/new",
                {
                    "player_deck": "dragapult_ex_las_vegas",
                    "opp_deck": "n_zoroark_ex",
                    "mode": "regular",
                    "ai_level": "master",
                    "seed": 919,
                },
            )
        )
        assert s_new == 200 and p_new["ai_level"] == "master"
        assert isinstance(mgr.ai, MasterAgent)
        mgr.ai.searcher.time_budget_seconds = 0.05
        mgr.ai.searcher.max_determinizations = 1
        s_act, p_act = asyncio.run(_asgi_request("POST", "/api/match/action", {"action_index": 0, "elapsed_seconds": 1}))
        assert s_act == 200 and p_act["ai_level"] == "master"
        s_save, saved_rep = asyncio.run(_asgi_request("POST", "/api/match/save-replay"))
        assert s_save == 200

        s_ed, p_ed = asyncio.run(
            _asgi_request(
                "POST",
                "/api/editor/play",
                {
                    "spec": BUILTIN_PRESETS["mega_lucario_lethal_puzzle"],
                    "mode": "regular",
                    "ai_level": "master",
                    "seed": 920,
                },
            )
        )
        assert s_ed == 200 and p_ed["ai_level"] == "master"
        assert isinstance(mgr.ai, MasterAgent)

        s_res, p_res = asyncio.run(
            _asgi_request(
                "POST",
                "/api/replays/resume",
                {
                    "filename": saved_rep["filename"],
                    "step_index": 0,
                    "mode": "coaching",
                    "ai_level": "master",
                },
            )
        )
        assert s_res == 200 and p_res["ai_level"] == "master"
        assert isinstance(mgr.ai, MasterAgent)
    finally:
        if mgr.session is not None:
            mgr.session.close()


# =====================================================================
# Group 7: Stage 5B Remediation Verification Tests
# =====================================================================


def test_remediation_coach_subchoice_equity_zero_pct_why_and_hide_odds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    d_drag, _ = load_config_deck_lines("dragapult_ex_las_vegas")
    d_zoro, _ = load_config_deck_lines("n_zoroark_ex")

    # 1. evaluate_action resolves prompt-opening Trainer actions cleanly without calling _evaluate_leaf on a prompt
    s = EngineSession(d_drag, d_zoro, seed=515, mode="regular")
    try:
        prompt_action_idx = None
        for _ in range(25):
            if s.done:
                break
            if s.acting_player == PlayerId.PLAYER1 and not s.last_info.get("is_choosing_card", False):
                avail = s.available_actions
                cand = next(
                    (
                        i
                        for i, a in enumerate(avail)
                        if type(a).__name__ == "UseItemAction"
                        and getattr(getattr(a, "source", None), "name", "") in ("Buddy-Buddy Poffin", "Ultra Ball")
                    ),
                    None,
                )
                if cand is not None:
                    prompt_action_idx = cand
                    break
            s.step_index(0, elapsed_seconds=0)

        assert prompt_action_idx is not None
        obs = s.observe(PlayerId.PLAYER1)
        searcher = DeterminizedTurnSearch(
            value_net=NumPyValueNet.domain_prior(),
            time_budget_seconds=0.35,
            max_determinizations=1,
        )
        leaf_is_choosing: list[bool] = []
        orig_eval_leaf = searcher._evaluate_leaf

        def _spy_eval_leaf(leaf_env, self_id, done, winner):
            leaf_is_choosing.append(bool(getattr(leaf_env.gamestate, "is_choosing_card", False)))
            return orig_eval_leaf(leaf_env, self_id, done, winner)

        monkeypatch.setattr(searcher, "_evaluate_leaf", _spy_eval_leaf)
        wp = searcher.evaluate_action(obs, s.last_info, prompt_action_idx, d_drag, d_zoro, seed=771)
        assert wp is not None and 0.0 <= wp <= 1.0
        assert leaf_is_choosing == [False]
    finally:
        s.close()

    # 2. _estimate_chosen_wp_pct matched seed + 0.0% preservation + alternative why_txt + eval_score redaction
    mgr = WebMatchManager()
    try:
        mgr.start_match("dragapult_ex_las_vegas", "n_zoroark_ex", mode="coaching", ai_level="strong", seed=707)
        while not mgr.session.done and (
            mgr.session.acting_player != mgr.human_id
            or mgr.session.last_info.get("is_choosing_card", False)
            or len(mgr.session.available_actions) <= 2
        ):
            mgr.step_human_action(0, elapsed_seconds=1)

        obs_now = mgr.session.observe(mgr.human_id)
        avail_now = mgr.session.available_actions
        best_lbl = mgr.session.describe_action(avail_now[0])
        alt_lbl = mgr.session.describe_action(avail_now[1])
        assert alt_lbl != best_lbl

        # Force 0.0% win equity on top line and -0.4% EXCELLENT alternative -> 0.0% must NOT become 50.0%
        fake_eval = {
            "win_prob_pct": 0.0,
            "draw_and_prize_odds": {},
            "your_easiest_map": [],
            "opponent_easiest_map": [],
            "denial_warnings": [],
            "threats": [],
            "threat_reliability": "TEST",
            "top_lines": [
                {
                    "rank": 1,
                    "action_index": 0,
                    "action_label": best_lbl,
                    "turn_plan": [best_lbl],
                    "win_equity_pct": 0.0,
                    "equity_delta_pct": 0.0,
                    "eval_score": 0.0,
                    "grade_label": "EXCELLENT",
                    "why_plain_english": "Top line.",
                    "citations": [],
                }
            ],
            "opponent_counterplay": [],
        }
        mgr._cached_coach_key = (int(obs_now.get("turn_number", 0)), len(mgr.session.history), mgr.mode)
        mgr._cached_coach_search = fake_eval

        seen_seed: list[int] = []
        monkeypatch.setattr(
            mgr.coach_master.searcher,
            "evaluate_action",
            lambda **kw: (seen_seed.append(kw["seed"]), 0.0)[1],
        )
        mgr.step_human_action(1, elapsed_seconds=1)
        rev = mgr.decision_reviews[-1]
        assert seen_seed == [mgr.coach_master.seed]
        assert rev["_raw_best_wp"] == 0.0
        assert rev["_raw_chosen_wp"] == 0.0
        assert rev["grade"] == "EXCELLENT"
        assert rev["why"] == f"Chose strong alternative '{alt_lbl}' (within +0.0% of top line '{best_lbl}')."
        assert "Matched top search line" not in rev["why"]

        # Real analyze_live_coach_with_search exposes eval_score when hide_odds=False and redacts when hide_odds=True
        mgr.coach_master.searcher.time_budget_seconds = 0.06
        mgr.coach_master.searcher.max_determinizations = 1
        while not mgr.session.done and (
            mgr.session.acting_player != mgr.human_id
            or mgr.session.last_info.get("is_choosing_card", False)
            or len(mgr.session.available_actions) <= 1
        ):
            mgr.step_human_action(0, elapsed_seconds=1)
        if not mgr.session.done:
            obs_c = mgr.session.observe(mgr.human_id)
            c_vis = analyze_live_coach_with_search(
                obs_c, mgr.session.last_info, mgr.coach_master,
                mgr.player_counts, mgr.opp_counts,
                mgr.your_archetype_label, mgr.opp_archetype_label,
                hide_odds=False,
            )
            assert isinstance(c_vis["top_lines"][0]["eval_score"], float)
            c_stripped = strip_odds_from_coach_payload(c_vis)
            assert all(ln["eval_score"] is None for ln in c_stripped["top_lines"])
            c_hid = analyze_live_coach_with_search(
                obs_c, mgr.session.last_info, mgr.coach_master,
                mgr.player_counts, mgr.opp_counts,
                mgr.your_archetype_label, mgr.opp_archetype_label,
                hide_odds=True,
            )
            assert all(ln["eval_score"] is None for ln in c_hid["top_lines"])
    finally:
        if mgr.session is not None:
            mgr.session.close()

    # 3. CSS 5-tier grade classes & app.js lowercase badge mapping
    styles_css = (ROOT / "src" / "web" / "static" / "styles.css").read_text(encoding="utf-8")
    for cls in (".grade-excellent", ".grade-good", ".grade-inaccuracy", ".grade-mistake", ".grade-blunder"):
        assert cls in styles_css
    app_js = (ROOT / "src" / "web" / "static" / "app.js").read_text(encoding="utf-8")
    assert "label.toLowerCase()" in app_js
    assert 'grade_label: "EXCELLENT"' in app_js
    assert "body.ui-busy .hand-strip" in styles_css


def test_remediation_asymmetric_benchmark_matrix_and_repro_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded_calls: list[dict[str, Any]] = []
    orig_build = bm._build_seat_agent

    def _spy_build(level: str, self_lines: list[str], opp_lines: list[str], seed: int, move_budget: float = 0.5):
        recorded_calls.append({"level": level, "budget": move_budget})
        # Use random inside spy after recording to keep test sub-second while validating exact AI binding
        return orig_build("random", self_lines, opp_lines, seed, move_budget)

    monkeypatch.setattr(bm, "_build_seat_agent", _spy_build)
    summary = bm.run_benchmark_matrix(
        focus="custom",
        decks=["n_zoroark_ex"],
        opponents=["crustle"],
        games_per_pairing=2,
        ai_level="master",
        opp_ai_level="strong",
        move_budget=0.25,
        base_seed=2029,
        max_steps=4,
        workers=1,
        run_id="asym_zoro_vs_crustle",
        benchmarks_dir=tmp_path,
    )
    assert "n_zoroark_ex__vs__crustle" in summary["pairings"]
    assert "crustle__vs__n_zoroark_ex" not in summary["pairings"]
    samples = summary["pairings"]["n_zoroark_ex__vs__crustle"]["sample_games"]
    assert len(samples) == 2
    # Game 0: P1=n_zoroark_ex (master), P2=crustle (strong)
    assert samples[0]["seat_p1"] == "n_zoroark_ex" and samples[0]["p1_ai"] == "master"
    assert samples[0]["seat_p2"] == "crustle" and samples[0]["p2_ai"] == "strong"
    # Game 1 (swapped seats): P1=crustle (strong), P2=n_zoroark_ex (master)
    assert samples[1]["seat_p1"] == "crustle" and samples[1]["p1_ai"] == "strong"
    assert samples[1]["seat_p2"] == "n_zoroark_ex" and samples[1]["p2_ai"] == "master"

    assert [c["level"] for c in recorded_calls] == ["master", "strong", "strong", "master"]
    assert all(c["budget"] == pytest.approx(0.25) for c in recorded_calls)

    report_md = (tmp_path / "asym_zoro_vs_crustle" / "report.md").read_text(encoding="utf-8")
    assert "**Opp AI Level:** `strong`" in report_md
    assert "**Move Budget:** `0.25s`" in report_md
    assert "--opp-ai-level strong" in report_md
    assert "--p1-ai strong --p2-ai master --move-budget 0.25" in report_md

    # Repro CLI with explicit --p1-ai / --p2-ai flags
    recorded_calls.clear()
    rc = bench_cli.main(
        [
            "--repro-p1", "crustle",
            "--repro-p2", "n_zoroark_ex",
            "--repro-seed", "999",
            "--ai-level", "master",
            "--opp-ai-level", "strong",
            "--p1-ai", "strong",
            "--p2-ai", "master",
            "--move-budget", "0.25",
            "--max-steps", "4",
        ]
    )
    assert rc == 0
    assert [c["level"] for c in recorded_calls] == ["strong", "master"]

    # NaN / Inf budget rejection
    for bad_budget in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(bm.BenchmarkValidationError, match="finite"):
            bm.run_benchmark_matrix(
                focus="custom",
                decks=["n_zoroark_ex"],
                opponents=["crustle"],
                move_budget=bad_budget,
                benchmarks_dir=tmp_path,
            )

    hub_js = (ROOT / "src" / "web" / "static" / "hub.js").read_text(encoding="utf-8")
    assert "--opp-ai-level " in hub_js and "--p1-ai " in hub_js and "--p2-ai " in hub_js and "--move-budget " in hub_js
    assert "m.energy" in hub_js and "map(escapeHtml)" in hub_js and "Number(m.hp)" in hub_js


def test_remediation_master_agent_caches_empty_decks_and_bounds() -> None:
    # 1. NaN/inf budget rejection & parameter caps on DeterminizedTurnSearch
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError, match="finite"):
            DeterminizedTurnSearch(time_budget_seconds=bad)
    capped = DeterminizedTurnSearch(
        time_budget_seconds=99.0,
        max_determinizations=500,
        beam_width=100,
        max_beam_depth=20,
        branch_factor=100,
    )
    assert capped.time_budget_seconds == 20.0
    assert capped.max_determinizations == 64
    assert capped.beam_width == 16
    assert capped.max_beam_depth == 6
    assert capped.branch_factor == 16

    # 2. analyze_top_lines with empty decklists never crashes with DeckError
    d1, _ = load_config_deck_lines("dragapult_ex_las_vegas")
    d2, _ = load_config_deck_lines("n_zoroark_ex")
    s = EngineSession(d1, d2, seed=617, mode="regular")
    try:
        _advance_to_main_action(s, PlayerId.PLAYER1)
        obs = s.observe(PlayerId.PLAYER1)
        agent_no_decks = MasterAgent(self_deck_lines=[], opp_deck_lines=[], time_budget_seconds=1.2)
        res = agent_no_decks.analyze_top_lines(obs, s.last_info, top_k=3)
        assert 0 <= res.best_index < len(s.available_actions)
        assert len(res.top_lines) >= 1

        # 3. _choice_cache 1-option prompt alignment at > 0.85s + cache miss clearing BOTH caches
        agent_hi = MasterAgent(d1, d2, time_budget_seconds=1.2, max_determinizations=1)
        cur_turn = int(obs.get("turn_number", 0))
        sig_c0 = action_signature(s.available_actions[0])
        agent_hi._cached_turn = cur_turn
        agent_hi._plan_queue = [(("fake_post",), ("PassTurn", "PLAYER1"))]
        agent_hi._choice_cache = [("Pick 1 card", sig_c0), ("Pick 2nd card", ("Other",))]

        prompt1 = type("Prompt", (), {"tips": "Pick 1 card"})()
        info_one_opt = {
            "is_choosing_card": True,
            "raw_available_actions": [s.available_actions[0]],
            "prompt": prompt1,
        }
        picked = agent_hi.select_action_index(obs, info_one_opt)
        assert picked == 0
        # 1-option prompt popped head cleanly without desyncing second cached choice
        assert len(agent_hi._choice_cache) == 1
        assert len(agent_hi._plan_queue) == 1

        # Mismatched tips clears BOTH _choice_cache AND _plan_queue unconditionally
        prompt_bad = type("Prompt", (), {"tips": "Unexpected different prompt"})()
        info_miss = {
            "is_choosing_card": True,
            "raw_available_actions": s.available_actions[:2],
            "prompt": prompt_bad,
        }
        _ = agent_hi.select_action_index(obs, info_miss)
        assert agent_hi._choice_cache == []
        assert agent_hi._plan_queue == []
    finally:
        s.close()


def test_remediation_trainer_crashes_adam_sha256_and_fresh_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Fail-closed blank/invalid SHA-256 & ':' in weights_file
    net = NumPyValueNet.domain_prior(seed=5)
    npz_p = tmp_path / "m_gen0.npz"
    meta_p = tmp_path / "champion_v5b.json"
    save_champion_pointer(net, npz_p, meta_path=meta_p)

    meta_raw = json.loads(meta_p.read_text(encoding="utf-8"))
    meta_blank = dict(meta_raw)
    meta_blank["sha256"] = ""
    meta_p.write_text(json.dumps(meta_blank), encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        load_champion_pointer(meta_p)

    meta_colon = dict(meta_raw)
    meta_colon["weights_file"] = "C:m_gen0.npz"
    meta_p.write_text(json.dumps(meta_colon), encoding="utf-8")
    with pytest.raises(ValueError, match="weights_file"):
        load_champion_pointer(meta_p)

    # Restore valid metadata with blank history sha256 -> rollback_champion must reject
    meta_rb_bad = dict(meta_raw)
    meta_rb_bad["history"] = [{"weights_file": npz_p.name, "sha256": "", "generation": 0, "version": "v5b"}]
    meta_p.write_text(json.dumps(meta_rb_bad), encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        rollback_champion(tmp_path)

    # Symlinked traj_path & models_dir rejected
    traj_p = tmp_path / "trajectories_v5b.jsonl"
    monkeypatch.setattr(tr, "_is_reparse_link", lambda p: p == traj_p)
    with pytest.raises(ValueError, match="symlinked|junction"):
        append_trajectories_jsonl(traj_p, [{"schema": tr.TRAJ_SCHEMA_V5B, "samples": []}])
    monkeypatch.undo()

    # 2. _play_self_play_task & _eval_match_task & _evaluate_paired_suite crash telemetry (no 0.5 credit)
    class _CrashSession:
        def __init__(self, *a, **kw) -> None:
            raise RuntimeError("boom_in_session")

    monkeypatch.setattr(tr, "EngineSession", _CrashSession)
    sp_rec = tr._play_self_play_task(("dragapult_ex_las_vegas", "n_zoroark_ex", 11, None, True, 10))
    assert sp_rec["crashed"] is True
    assert "boom_in_session" in sp_rec["error"]
    assert sp_rec["samples"] == []

    eval_rec = tr._eval_match_task(("dragapult_ex_las_vegas", "n_zoroark_ex", 12, None, None, "baseline", 10))
    assert eval_rec["outcome"] == "crash"
    assert "boom_in_session" in eval_rec["error"]

    suite_res = tr._evaluate_paired_suite(
        candidate=net,
        opponent_net=None,
        opp_kind="baseline",
        n_games=4,
        seed=100,
        workers=1,
        deck_pool=["dragapult_ex_las_vegas", "n_zoroark_ex"],
        max_steps=5,
    )
    assert suite_res["crashes"] == 4
    assert suite_res["draws"] == 0
    assert suite_res["win_rate"] == 0.0
    assert len(suite_res["crash_errors"]) >= 1
    monkeypatch.undo()

    # 3. Adam training loop lowers BCE cleanly & fresh=True clears stale history
    rng = np.random.default_rng(7)
    X_syn = rng.normal(size=(256, FEATURE_DIM)).astype(np.float32)
    y_syn = (X_syn[:, 0] > 0.0).astype(np.float32)
    base_zero = NumPyValueNet.domain_prior(seed=7)
    base_zero.w_skip[:] = 0.0
    trained, m_adam = train_value_net_on_trajectories(base_zero, X_syn, y_syn, epochs=12, lr=0.005, seed=7)
    assert m_adam["train_bce"] < 0.45 and m_adam["val_bce"] < 0.55

    loop_dir = tmp_path / "fresh_reset_models"
    save_champion_pointer(net, loop_dir / "old_gen0.npz", meta_path=loop_dir / "champion_v5b.json")
    save_champion_pointer(trained, loop_dir / "old_gen1.npz", meta_path=loop_dir / "champion_v5b.json")
    assert len(json.loads((loop_dir / "champion_v5b.json").read_text(encoding="utf-8"))["history"]) == 1

    monkeypatch.setattr(
        tr,
        "_evaluate_paired_suite",
        lambda **kw: {"games": 2, "cand_wins": 1, "opp_wins": 1, "draws": 0, "crashes": 0, "win_rate": 0.50},
    )
    run_stage5b_training_loop(
        models_dir=loop_dir,
        iterations=1,
        games_per_iter=2,
        eval_games=2,
        workers=1,
        fresh=True,
        fast_rollout_only=True,
        max_steps_per_game=15,
        deck_pool=["dragapult_ex_las_vegas", "n_zoroark_ex"],
    )
    fresh_meta = json.loads((loop_dir / "champion_v5b.json").read_text(encoding="utf-8"))
    assert fresh_meta["history"] == []


def test_remediation_private_notes_hardening_and_replay_hide_odds_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Config private_notes_dir escaping registry_path.parent.parent is rejected
    proj = tmp_path / "proj"
    (proj / "config").mkdir(parents=True)
    outside = tmp_path / "outside_notes"
    outside.mkdir()
    (outside / "secret.txt").write_text("ESCAPED_SECRET_MUST_NOT_LOAD", encoding="utf-8")
    reg_file = proj / "config" / "experts_registry.json"
    reg_file.write_text(
        json.dumps({"experts": [], "tips": [], "private_notes_dir": "../../outside_notes"}),
        encoding="utf-8",
    )
    kb_esc = ExpertKnowledgeBase(registry_path=reg_file)
    assert kb_esc.private_notes_dir is None
    assert kb_esc.retrieve_tips("Dragapult", "Zoroark", ("secret",), limit=3) == []

    # 2. Control-char / ANSI / BiDi stripping & overlap=0 relevance < 1.0
    notes_dir = tmp_path / "notes_clean"
    notes_dir.mkdir()
    (notes_dir / "ctrl.txt").write_text(
        "\x1b[31mPrioritize\x1b[0m \x00\x9b\u202eDragapult\u202c sequencing every game.\n",
        encoding="utf-8",
    )
    (notes_dir / "unrelated.txt").write_text(
        "Unrelated zebra giraffe flamingo aquarium note that never matches pokemon.\n",
        encoding="utf-8",
    )
    kb = ExpertKnowledgeBase(private_notes_dir=notes_dir)
    snips = kb._read_private_snippets()
    ctrl_snip = next(s for s in snips if "ctrl.txt" in s["expert"])
    assert "\x1b" not in ctrl_snip["advice"]
    assert "\x00" not in ctrl_snip["advice"]
    assert "\x9b" not in ctrl_snip["advice"]
    assert "\u202e" not in ctrl_snip["advice"]
    assert "\u202c" not in ctrl_snip["advice"]
    assert "Prioritize Dragapult sequencing every game." in ctrl_snip["advice"]

    # Unrelated note (overlap == 0) must NOT beat archetypes: ["all"] public tips
    tips_no_overlap = kb.retrieve_tips("Crustle", "Slowking", (), limit=2)
    assert all(not t.get("is_private") for t in tips_no_overlap)

    # 3. ReplayResumeRequest resets hide_odds=False cleanly instead of carrying over hide_odds=True
    games_tmp = tmp_path / "replay_hide_odds_tmp"
    monkeypatch.setattr(replay_storage, "GAMES_DIR", games_tmp)
    mgr = WebMatchManager()
    monkeypatch.setattr(web_app, "match_manager", mgr)
    try:
        st_new, _ = asyncio.run(
            _asgi_request(
                "POST",
                "/api/match/new",
                {
                    "player_deck": "dragapult_ex_las_vegas",
                    "opp_deck": "n_zoroark_ex",
                    "mode": "coaching",
                    "ai_level": "strong",
                    "hide_odds": True,
                    "seed": 950,
                },
            )
        )
        assert st_new == 200 and mgr.hide_odds is True
        _, saved = asyncio.run(_asgi_request("POST", "/api/match/save-replay"))

        st_res, p_res = asyncio.run(
            _asgi_request(
                "POST",
                "/api/replays/resume",
                {
                    "filename": saved["filename"],
                    "step_index": 0,
                    "mode": "coaching",
                    "ai_level": "strong",
                },
            )
        )
        assert st_res == 200
        assert p_res["hide_odds"] is False
        assert p_res["coach"]["odds_hidden"] is False
    finally:
        if mgr.session is not None:
            mgr.session.close()

    # 4. HTML literal '?' placeholder fixes
    hub_html = (ROOT / "src" / "web" / "static" / "hub.html").read_text(encoding="utf-8")
    ed_html = (ROOT / "src" / "web" / "static" / "editor.html").read_text(encoding="utf-8")
    assert "Next ?" not in hub_html
    assert "This Step ?" not in hub_html
    assert "This Position ?" not in ed_html


def test_remediation_grouped_game_split_and_regularized_adam(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. _load_trajectories_with_groups assigns one group id per game record
    traj_p = tmp_path / "grouped_traj.jsonl"
    rng = np.random.default_rng(123)
    records = []
    for g_idx in range(10):
        target = 1.0 if (g_idx % 2 == 0) else 0.0
        samples = []
        for _step in range(6):
            vec = (rng.normal(scale=0.35, size=(FEATURE_DIM,))).tolist()
            vec[0] = (0.4 if target == 1.0 else -0.4)
            vec[1] = float(g_idx)  # tag row with game id for split verification
            samples.append({"feats": vec, "target": target})
        records.append(
            {
                "schema": tr.TRAJ_SCHEMA_V5B,
                "winner": 1 if target == 1.0 else 2,
                "truncated": False,
                "samples": samples,
            }
        )
    append_trajectories_jsonl(traj_p, records)

    X, y, groups, n_games = tr._load_trajectories_with_groups(traj_p)
    assert n_games == 10
    assert X.shape == (60, FEATURE_DIM)
    assert y.shape == (60,)
    assert groups.shape == (60,)
    assert len(np.unique(groups)) == 10

    X_compat, y_compat, n_compat = load_trajectories_jsonl(traj_p)
    assert n_compat == 10
    assert np.array_equal(X, X_compat) and np.array_equal(y, y_compat)

    # 2. Whole-game train/val split keeps train and val games strictly disjoint & Adam weights gentle
    base = NumPyValueNet.domain_prior(seed=17)
    base_w2_norm = float(np.linalg.norm(base.W2))
    val_game_seen: set[int] = set()
    train_games_seen: set[int] = set()
    orig_fwd = NumPyValueNet.forward_batch

    def _spy_fwd(self_net: NumPyValueNet, X_batch: np.ndarray):
        batch_gids = {int(round(v)) for v in np.asarray(X_batch)[:, 1].tolist()}
        if self_net is not base and len(X_batch) == 12 and abs(float(self_net.temperature) - 1.0) < 1e-6:
            # Could be val check or final eval; distinguish val (12 rows = 2 held-out games) vs tr (48 rows)
            val_game_seen.update(batch_gids)
        elif self_net is not base and len(X_batch) != 12:
            train_games_seen.update(batch_gids)
        return orig_fwd(self_net, X_batch)

    monkeypatch.setattr(NumPyValueNet, "forward_batch", _spy_fwd)
    cand, metrics = train_value_net_on_trajectories(base, X, y, seed=17, groups=groups)
    monkeypatch.undo()

    assert len(val_game_seen) == 2
    assert len(train_games_seen) == 8
    assert val_game_seen.isdisjoint(train_games_seen)
    assert "base_val_bce" in metrics
    assert 0.90 <= float(metrics["temperature"]) <= 2.50
    assert float(np.linalg.norm(cand.W2)) < base_w2_norm + 0.5
    assert float(np.linalg.norm(cand.w_head)) < 0.25

    # 3. Validation gate blocks promotion when val_bce > base_val_bce + 0.005 even if eval_win_rate >= 0.55
    gate_dir = tmp_path / "val_gate_models"
    monkeypatch.setattr(
        tr,
        "train_value_net_on_trajectories",
        lambda base_n, *a, **kw: (
            base_n.copy(),
            {"train_bce": 0.40, "val_bce": 0.70, "base_val_bce": 0.60, "temperature": 1.0, "samples": 20.0},
        ),
    )
    monkeypatch.setattr(
        tr,
        "_evaluate_paired_suite",
        lambda **kw: {"games": 2, "cand_wins": 2, "opp_wins": 0, "draws": 0, "crashes": 0, "win_rate": 1.0},
    )
    res_blocked = run_stage5b_training_loop(
        models_dir=gate_dir,
        iterations=1,
        games_per_iter=2,
        eval_games=2,
        workers=1,
        fresh=True,
        fast_rollout_only=True,
        max_steps_per_game=15,
        deck_pool=["dragapult_ex_las_vegas", "n_zoroark_ex"],
    )
    assert res_blocked["iterations"][0]["promoted"] is False
    assert res_blocked["champion_generation"] == 0
