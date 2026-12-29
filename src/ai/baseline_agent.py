from __future__ import annotations

import random
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from ptcg.core.enums import CardType, PokemonPosition

STARTER_PREFERENCE = {
    "Budew": 95,
    "Solrock": 88,
    "Dreepy": 82,
    "Riolu": 80,
    "Makuhita": 74,
    "Dunsparce": 72,
    "Lunatone": 65,
    "Shaymin": 60,
    "Munkidori": 55,
    "Meowth ex": 15,
    "Fezandipiti ex": 10,
}

SEARCH_VALUE = {
    "Dragapult ex": 100,
    "Mega Lucario ex": 100,
    "Drakloak": 95,
    "Hariyama": 88,
    "Lunatone": 86,
    "Solrock": 85,
    "Dreepy": 82,
    "Riolu": 82,
    "Lillie's Determination": 92,
    "Boss's Orders": 90,
    "Fighting Gong": 84,
    "Buddy-Buddy Poffin": 84,
    "Crispin": 82,
    "Pok\u00e9 Pad": 80,
    "Fezandipiti ex": 78,
    "Makuhita": 74,
    "Munkidori": 72,
    "Air Balloon": 72,
    "Wally's Compassion": 68,
    "Premium Power Pro": 70,
    "Gravity Mountain": 68,
    "Night Stretcher": 68,
    "Unfair Stamp": 66,
    "Fighting Energy": 64,
    "Basic Fighting Energy": 64,
    "Judge": 60,
    "Shaymin": 58,
    "Dudunsparce": 58,
    "Budew": 56,
    "Meowth ex": 54,
}

DISCARD_COST_VALUE = {
    "Dragapult ex": -100,
    "Mega Lucario ex": -100,
    "Drakloak": -85,
    "Hariyama": -75,
    "Boss's Orders": -65,
    "Lillie's Determination": -60,
    "Wally's Compassion": -45,
    "Unfair Stamp": -55,
    "Night Stretcher": -50,
    "Fighting Energy": 38,
    "Basic Fighting Energy": 38,
    "Crushing Hammer": 25,
    "Risky Ruins": 22,
    "Judge": 20,
    "Budew": 18,
    "Switch": 16,
    "Pok\u00e9 Pad": 12,
    "Buddy-Buddy Poffin": 10,
}

ENERGY_TARGETS = {
    "Dragapult ex": [CardType.FIRE, CardType.PSYCHIC],
    "Drakloak": [CardType.FIRE, CardType.PSYCHIC],
    "Dreepy": [CardType.FIRE, CardType.PSYCHIC],
    "Mega Lucario ex": [CardType.FIGHTING, CardType.FIGHTING],
    "Riolu": [CardType.FIGHTING, CardType.FIGHTING],
    "Solrock": [CardType.FIGHTING],
    "Hariyama": [CardType.FIGHTING, CardType.FIGHTING, CardType.FIGHTING],
    "Munkidori": [CardType.DARK],
}

FIGHTING_WEAK_NAMES = {"Fezandipiti ex", "Meowth ex", "Dunsparce", "Dudunsparce"}


def _obs_prize_value(mon_dict: dict[str, Any] | None) -> int:
    if not mon_dict:
        return 1
    name = str(mon_dict.get("name", ""))
    if name.startswith("Mega ") and name.endswith(" ex"):
        return 3
    if name.endswith(" ex"):
        return 2
    return 1


def _estimate_attack_damage(
    action: Any, opp_active: dict[str, Any] | None, fighting_bonus: int = 0
) -> int:
    atk = getattr(action, "attack", None)
    dmg = int(getattr(atk, "damage", 0))
    if dmg <= 0 or not opp_active:
        return dmg
    src_type = getattr(getattr(action, "source", None), "cardType", None)
    if src_type == CardType.FIGHTING and fighting_bonus > 0:
        dmg += fighting_bonus
    atk_name = getattr(atk, "name", "")
    if atk_name == "Cosmic Beam":
        return dmg  # Ignores Weakness & Resistance
    opp_name = str(opp_active.get("name", ""))
    if src_type == CardType.FIGHTING and opp_name in FIGHTING_WEAK_NAMES:
        return dmg * 2
    if src_type == CardType.FIGHTING and opp_name == "Munkidori":
        return max(0, dmg - 30)
    return dmg


class BaselineAgent:
    """Legal-information rule-based AI supporting 'random', 'basic', and 'strong' levels."""

    def __init__(self, level: str = "strong", seed: int = 42) -> None:
        if level not in ("random", "basic", "strong"):
            raise ValueError(f"Unknown difficulty level: {level!r}")
        self.level = level
        self.rng = random.Random(seed)

    def select_action_index(self, obs: dict[str, Any], info: dict[str, Any]) -> int:
        avail_setup = info.get("raw_available_actions", [])
        if info.get("is_choosing_card") and avail_setup and self.level != "random":
            tips_s = str(getattr(info.get("prompt"), "tips", "") or "").lower()
            if "setup (bench" in tips_s:
                hold_in_hand = {
                    "Meowth ex", "Mega Rayquaza ex", "Squawkabilly ex",
                    "Fezandipiti ex", "Bloodmoon Ursaluna ex",
                }
                best_i, best_sc = 0, -1e9
                for i, act in enumerate(avail_setup):
                    chosen_c = getattr(act, "chosen", []) or []
                    if not chosen_c:
                        sc = 0.0
                    else:
                        mon = chosen_c[0]
                        mname = str(getattr(mon, "name", ""))
                        if mname in hold_in_hand:
                            sc = -25.0
                        else:
                            hp = int(getattr(mon, "hp", 70) or 70)
                            sc = 45.0 if hp <= 80 else 25.0
                    if sc > best_sc:
                        best_sc, best_i = sc, i
                return best_i
        avail = info.get("raw_available_actions", [])
        n = len(avail)
        if n <= 1:
            return 0
        if self.level == "random":
            return self.rng.randrange(n)

        if info.get("is_choosing_card"):
            return self._choose_card_index(avail, obs, info)

        best_idx = 0
        best_score = -1e9
        for idx in range(n):
            score = self._score_turn_action(avail[idx], obs, avail)
            if self.level == "basic":
                score += self.rng.uniform(-12.0, 12.0)
            else:
                score += self.rng.uniform(-0.25, 0.25)
            if score > best_score:
                best_score = score
                best_idx = idx
        return best_idx

    def _choose_card_index(self, avail, obs: dict[str, Any], info: dict[str, Any]) -> int:
        prompt = info.get("prompt")
        tips = str(getattr(prompt, "tips", "") or "").lower()

        if getattr(prompt, "hidden", False) or "prize" in tips:
            return 0

        n = len(avail)
        indices = range(n) if n <= 160 else self.rng.sample(range(n), 160)

        best_idx = 0
        best_score = -1e9
        for idx in indices:
            action = avail[idx]
            score = self._score_choice(action, tips, obs)
            score += self.rng.uniform(-0.1, 0.1)
            if score > best_score:
                best_score = score
                best_idx = idx
        return best_idx

    def _score_choice(self, action: Any, tips: str, obs: dict[str, Any]) -> float:
        chosen = list(getattr(action, "chosen", []))
        self_obs = obs.get("self", {})
        opp_obs = obs.get("opponent", {})
        your_prizes = int(self_obs.get("prize_count", 6))
        opp_prizes = int(opp_obs.get("prize_count", 6))
        my_active = self_obs["active"][0] if self_obs.get("active") else None
        my_active_name = my_active.get("name", "") if my_active else ""
        my_active_e = len(my_active.get("energy", [])) if my_active else 0

        # Estimate our max reachable attack damage this turn for smarter gusting
        est_dmg = 0
        if my_active_name == "Mega Lucario ex":
            est_dmg = 270 if my_active_e >= 2 else (130 if my_active_e >= 1 else 0)
        elif my_active_name == "Dragapult ex":
            est_dmg = 200 if my_active_e >= 2 else (70 if my_active_e >= 1 else 0)
        elif my_active_name == "Solrock" and my_active_e >= 1:
            est_dmg = 70
        elif my_active_name == "Hariyama" and my_active_e >= 3:
            est_dmg = 210

        # 0a0. Mode selection (Opening Go First/Second, Festival Lead 2nd attack, Kieran)
        if len(chosen) == 1 and hasattr(chosen[0], "mode_key"):
            if chosen[0].mode_key == "attack_again":
                return 250.0
            if chosen[0].mode_key in ("go_first", "go_second"):
                return self.rng.uniform(40.0, 60.0)
            return 80.0

        # 0a. Copied attack selection (Night Joker / Seek Inspiration)
        if len(chosen) == 1 and hasattr(chosen[0], "copied_attack"):
            atk = chosen[0].copied_attack
            aname = getattr(atk, "name", "")
            if aname in ("Trifrost", "Thunder Raid", "Flamebody Cannon", "Rampaging Thunder"):
                return 260.0
            if aname in ("Ghostly Blow", "Hazardous Tail", "Metallic Hammer"):
                return 170.0
            return float(getattr(atk, "damage", 0)) + 20.0

        # 0. Adrena-Brain counter-count selection (1, 2, or 3 counters)
        if len(chosen) == 1 and hasattr(chosen[0], "damage_counters"):
            return float(chosen[0].damage_counters) * 10.0

        # 1. Opening active selection
        if "game start" in tips:
            name = getattr(chosen[0], "name", "") if chosen else ""
            return float(STARTER_PREFERENCE.get(name, 40))

        # 2. Gusting opponent's bench (Boss's Orders, Hariyama Heave-Ho Catcher)
        if ("opponent" in tips and ("switch" in tips or "active" in tips)) or "heave-ho" in tips:
            if not chosen:
                return 25.0  # Decline optional Hariyama gust if bench targets are bad
            target = chosen[0]
            t_name = getattr(target, "name", "")
            prizes = int(getattr(target, "prize", 1))
            hp = int(getattr(target, "hp", 100))
            eff_dmg = est_dmg * 2 if (my_active_name in ("Mega Lucario ex", "Hariyama") and t_name in FIGHTING_WEAK_NAMES) else est_dmg
            can_ko = eff_dmg >= hp and eff_dmg > 0

            score = prizes * 45.0 - hp * 0.22
            if can_ko:
                score += 110.0 + prizes * 40.0
                if prizes >= your_prizes:
                    score += 200.0  # Game-winning gust!
            elif hp >= 280:
                score -= 90.0  # Don't hand opponent a free healthy Dragapult ex / Mega Lucario ex!
            if t_name in ("Drakloak", "Lunatone", "Fezandipiti ex", "Meowth ex"):
                score += 25.0
            return score

        # 3. Phantom Dive / Adrena-Brain damage placement
        if "damage counter" in tips:
            if not chosen:
                return -50.0
            target = chosen[0]
            if "move damage counters from" in tips:
                max_hp = int(getattr(target, "max_hp", getattr(target, "hp", 100)))
                dmg = max(0, max_hp - int(getattr(target, "hp", max_hp)))
                prizes = int(getattr(target, "prize", 1))
                return dmg * 1.5 + prizes * 30.0
            hp = int(getattr(target, "hp", 100))
            prizes = int(getattr(target, "prize", 1))
            score = prizes * 40.0 + max(0, 120 - hp) * 1.2
            if hp <= 60:
                score += 90.0
            if hp <= 10:
                score += 140.0
            return score

        # 4. Choosing own Active replacement / Switch / Retreat target
        if "retreat" in tips or "knocked out" in tips or "switch" in tips:
            if not chosen:
                return -20.0
            mon = chosen[0]
            if "discard some energies" in tips:
                return -float(len(chosen))
            name = getattr(mon, "name", "")
            prizes = int(getattr(mon, "prize", 1))
            hp = int(getattr(mon, "hp", 100))
            e_cnt = len(getattr(mon, "energy", []))
            score = e_cnt * 32.0 + hp * 0.15
            if name == "Mega Lucario ex" and e_cnt >= 1:
                score += 95.0 if (opp_prizes > 3 or hp > 180) else -40.0
            elif name == "Dragapult ex" and e_cnt >= 2:
                score += 95.0
            elif name == "Solrock" and e_cnt >= 1 and any(b.get("name") == "Lunatone" for b in self_obs.get("bench", [])):
                score += 55.0
            if prizes == 3 and opp_prizes <= 3 and hp <= 200:
                score -= 130.0
            if len(getattr(mon, "retreat", [])) == 0:
                score += 18.0
            return score

        # 5. Discarding from hand as cost (Ultra Ball, Secret Box, Lunar Cycle)
        if "discard" in tips and "from your discard" not in tips and "opponent" not in tips:
            score = 0.0
            for c in chosen:
                score += float(DISCARD_COST_VALUE.get(getattr(c, "name", ""), 0.0))
            return score

        # 6. Crushing Hammer target selection
        if "crushing hammer" in tips:
            if not chosen:
                return -10.0
            t = chosen[0]
            pos_bonus = 30.0 if getattr(t, "position", None) == PokemonPosition.ACTIVE else 0.0
            return pos_bonus + len(getattr(t, "energy", [])) * 20.0 + int(getattr(t, "prize", 1)) * 25.0

        # 7. Attaching energy to our Pokemon (Crispin, Aura Jab, Rosa's Encouragement)
        if "attach" in tips and "to" in tips and "from your discard" not in tips:
            if not chosen:
                return -10.0
            return self._energy_target_score(chosen[0])

        # 8. Wally's Compassion heal target
        if "wally" in tips:
            if not chosen:
                return -10.0
            mon = chosen[0]
            max_hp = int(getattr(mon, "max_hp", 340))
            return float(max_hp - int(getattr(mon, "hp", max_hp)))

        # 9. General search / recovery / draw choice
        if not chosen:
            return -5.0
        total = len(chosen) * 25.0
        for c in chosen:
            name = getattr(c, "name", "")
            total += float(SEARCH_VALUE.get(name, 45.0))
        return total

    def _energy_target_score(self, mon: Any) -> float:
        name = getattr(mon, "name", "")
        needed = ENERGY_TARGETS.get(name, [])
        have = list(getattr(mon, "energy", []))
        missing = 0
        temp = list(have)
        for req in needed:
            if req in temp:
                temp.remove(req)
            else:
                missing += 1

        score = 20.0
        if name in ("Dragapult ex", "Mega Lucario ex"):
            score += 95.0
        elif name in ("Drakloak", "Dreepy", "Riolu", "Solrock"):
            score += 62.0
        elif name == "Munkidori" and CardType.DARK not in have:
            score += 75.0
        elif name in ("Fezandipiti ex", "Meowth ex", "Shaymin", "Lunatone", "Makuhita"):
            score -= 25.0

        if missing > 0:
            score += 55.0
        elif len(have) >= 3:
            score -= 45.0

        if getattr(mon, "position", None) == PokemonPosition.ACTIVE:
            score += 18.0
        return score

    def _has_winning_attack_now(
        self,
        avail,
        opp_active: dict[str, Any] | None,
        your_prizes: int,
        fighting_bonus: int = 0,
    ) -> bool:
        if not opp_active:
            return False
        opp_hp = int(opp_active.get("hp", 999))
        opp_prizes_val = _obs_prize_value(opp_active)
        if opp_prizes_val < your_prizes:
            return False
        for a in avail:
            if type(a).__name__ == "AttackAction":
                if _estimate_attack_damage(a, opp_active, fighting_bonus=fighting_bonus) >= opp_hp:
                    return True
        return False

    def _score_turn_action(self, action: Any, obs: dict[str, Any], avail) -> float:
        cls_name = type(action).__name__
        self_obs = obs.get("self", {})
        opp_obs = obs.get("opponent", {})
        your_prizes = int(self_obs.get("prize_count", 6))
        opp_prizes = int(opp_obs.get("prize_count", 6))
        hand_count = int(self_obs.get("hand_count", 0))
        opp_hand_count = int(opp_obs.get("hand_count", 0))
        bench_list = self_obs.get("bench", [])
        bench_names = [m.get("name", "") for m in bench_list]
        my_active = self_obs["active"][0] if self_obs.get("active") else None
        opp_active = opp_obs["active"][0] if opp_obs.get("active") else None
        has_attack_action = any(type(a).__name__ == "AttackAction" for a in avail)
        fighting_bonus = int(self_obs.get("fighting_damage_bonus", 0))
        has_lethal_now = self._has_winning_attack_now(avail, opp_active, your_prizes, fighting_bonus=fighting_bonus)

        # Attack evaluation (immediate game-winning KO always takes #1 priority!)
        if cls_name == "AttackAction":
            atk = action.attack
            atk_name = getattr(atk, "name", "")
            opp_hp = int(opp_active.get("hp", 100)) if opp_active else 100
            opp_prizes_val = _obs_prize_value(opp_active)

            if atk_name == "Cosmic Beam" and "Lunatone" not in bench_names:
                return -30.0
            if atk_name == "Tuck Tail" and len(bench_names) == 0:
                return -100.0

            eff_dmg = _estimate_attack_damage(action, opp_active, fighting_bonus=fighting_bonus)
            if eff_dmg >= opp_hp and eff_dmg > 0 and opp_prizes_val >= your_prizes:
                return 600.0 + eff_dmg  # Take guaranteed winning KO immediately!

            score = 55.0 + eff_dmg * 0.22
            if eff_dmg >= opp_hp and eff_dmg > 0:
                score += 65.0 + opp_prizes_val * 20.0
            if atk_name == "Phantom Dive":
                score += 42.0
            elif atk_name == "Mega Brave":
                score += 36.0
            elif atk_name == "Aura Jab":
                score += 28.0
            elif atk_name == "Itchy Pollen":
                score += 26.0
            return score

        # Pre-attack setup actions (all < 600 so they never override a game-winning attack)
        if cls_name == "UseAbilityAction":
            ab_name = getattr(getattr(action, "ability", None), "name", "")
            # Only activate Academy at Night when Slowking can immediately Seek Inspiration, preventing empty-deck loops.
            if ab_name == "Academy at Night":
                active_name = my_active.get("name", "") if my_active else ""
                has_seek_inspiration = any(
                    type(a).__name__ == "AttackAction"
                    and getattr(getattr(a, "attack", None), "name", "") == "Seek Inspiration"
                    for a in avail
                )
                if active_name == "Slowking" and has_seek_inspiration:
                    return 190.0
                return -25.0
            if ab_name in ("Flip the Script", "Lunar Cycle", "Recon Directive"):
                return 260.0
            if ab_name == "Adrena-Brain":
                return 250.0
            if ab_name == "Run Away Draw":
                return 210.0 if len(bench_names) >= 1 else -50.0
            return 190.0

        if cls_name == "EvolvePokemonAction":
            name = getattr(action.source, "name", "")
            if name in ("Dragapult ex", "Mega Lucario ex", "Drakloak"):
                return 250.0
            if name == "Hariyama":
                # Extra value if opponent has a soft bench target to gust!
                has_good_gust = any(
                    m.get("name") in FIGHTING_WEAK_NAMES or int(m.get("hp", 999)) <= 270
                    for m in opp_obs.get("bench", [])
                )
                return 235.0 if has_good_gust else 170.0
            return 220.0

        if cls_name == "PlayPokemonAction":
            src = action.source
            name = getattr(src, "name", "")
            prizes = int(getattr(src, "prize", 1))
            if name == "Meowth ex":
                return 175.0 if (opp_prizes > 2 and hand_count <= 5) else 15.0
            if name == "Fezandipiti ex":
                return 200.0 if (opp_prizes > 2 or hand_count <= 2) else 15.0
            if name in ("Dreepy", "Riolu", "Solrock", "Lunatone", "Makuhita"):
                return 230.0
            if name == "Shaymin":
                return 195.0
            if prizes >= 2 and opp_prizes <= 2:
                return 10.0
            return 165.0

        if cls_name == "AttachEnergyAction":
            src = action.source
            tgt = action.target
            score = 190.0 + self._energy_target_score(tgt) * 0.4
            provides = list(getattr(src, "provides", []))
            needed = ENERGY_TARGETS.get(getattr(tgt, "name", ""), [])
            have = list(getattr(tgt, "energy", []))
            for et in provides:
                if et in needed and have.count(et) < needed.count(et):
                    score += 48.0
            return score

        if cls_name == "UseToolAction":
            tool_name = getattr(action.source, "name", "")
            tgt = action.target
            retreat_len = len(getattr(tgt, "retreat", []))
            if tool_name == "Air Balloon":
                return 212.0 + retreat_len * 14.0
            return 160.0

        if cls_name == "PutStadiumAction":
            st_name = getattr(action.source, "name", "")
            if st_name == "Gravity Mountain":
                opp_has_pult = any(
                    m.get("name") == "Dragapult ex"
                    for m in opp_obs.get("active", []) + opp_obs.get("bench", [])
                )
                return 220.0 if opp_has_pult else 115.0
            if st_name == "Risky Ruins":
                return 185.0
            return 140.0

        if cls_name == "UseItemAction":
            name = getattr(action.source, "name", "")
            if name in ("Buddy-Buddy Poffin", "Fighting Gong", "Pok\u00e9 Pad"):
                return 242.0
            if name == "Crushing Hammer":
                return 210.0
            if name == "Night Stretcher":
                return 195.0
            if name == "Ultra Ball":
                return 192.0 if hand_count >= 4 else 130.0
            if name == "Secret Box":
                return 205.0 if hand_count >= 5 else 115.0
            if name == "Unfair Stamp":
                return 225.0 if (opp_hand_count >= 4 or hand_count <= 3) else 105.0
            if name == "Premium Power Pro":
                # Only use Premium Power Pro when a Fighting Active can attack a high-HP target
                if has_attack_action and my_active and opp_active:
                    if my_active.get("name") in ("Mega Lucario ex", "Hariyama", "Solrock"):
                        opp_hp = int(opp_active.get("hp", 0))
                        if opp_hp > 130 or (my_active.get("name") == "Solrock" and opp_hp > 70 and "Lunatone" in bench_names):
                            return 215.0
                return -25.0
            if name == "Switch":
                if has_lethal_now:
                    return -50.0
                bench_has_ready_ace = any(
                    (m.get("name") == "Mega Lucario ex" and len(m.get("energy", [])) >= 1)
                    or (m.get("name") == "Dragapult ex" and len(m.get("energy", [])) >= 2)
                    for m in bench_list
                )
                if my_active and my_active.get("name") not in ("Dragapult ex", "Mega Lucario ex") and bench_has_ready_ace:
                    return 200.0
                return 10.0
            return 150.0

        if cls_name == "UseSupporterAction":
            name = getattr(action.source, "name", "")
            if name == "Wally's Compassion":
                if has_lethal_now:
                    return -50.0
                # High priority on a damaged BENCHED Mega Lucario ex (doesn't kill Active attack!)
                for mon in bench_list:
                    if mon.get("name") == "Mega Lucario ex" and int(mon.get("hp", 340)) <= 220:
                        return 252.0
                # Only heal Active Mega Lucario ex if critically low (<= 140 HP) and we aren't giving up an active KO
                if my_active and my_active.get("name") == "Mega Lucario ex" and int(my_active.get("hp", 340)) <= 140:
                    return 218.0
                return 10.0
            if name == "Lillie's Determination":
                return 220.0 if (your_prizes == 6 or hand_count <= 5) else 120.0
            if name == "Crispin":
                return 228.0
            if name == "Rosa's Encouragement":
                return 232.0
            if name == "Boss's Orders":
                if has_lethal_now:
                    return -50.0
                has_good_gust = any(
                    m.get("name") in FIGHTING_WEAK_NAMES
                    or (str(m.get("name", "")).endswith(" ex") and int(m.get("hp", 999)) <= 270)
                    for m in opp_obs.get("bench", [])
                )
                return 202.0 if has_good_gust else 85.0
            if name == "Judge":
                return 175.0 if (opp_hand_count >= 5 and hand_count <= 5) else 80.0
            return 140.0

        if cls_name == "RetreatAction":
            if has_lethal_now or not my_active:
                return -50.0
            my_name = my_active.get("name", "")
            rem_hp = int(my_active.get("hp", 100))
            has_balloon = "Air Balloon" in my_active.get("tool", [])
            bench_has_ready_ace = any(
                (m.get("name") == "Mega Lucario ex" and len(m.get("energy", [])) >= 1)
                or (m.get("name") == "Dragapult ex" and len(m.get("energy", [])) >= 2)
                for m in bench_list
            )
            # 1. Pivot a non-ace Active into a ready Mega Lucario ex / Dragapult ex!
            if my_name not in ("Mega Lucario ex", "Dragapult ex") and bench_has_ready_ace:
                if has_balloon or len(my_active.get("energy", [])) == 0 or my_name in ("Lunatone", "Makuhita", "Shaymin", "Meowth ex", "Budew", "Dunsparce"):
                    return 198.0 if has_balloon else 172.0
                if my_name == "Solrock" and "Lunatone" not in bench_names:
                    return 175.0
            # 2. Protect critically damaged 3-prize Mega Lucario ex when opponent needs <= 3 prizes
            if my_name == "Mega Lucario ex" and opp_prizes <= 3 and rem_hp <= 140:
                return 165.0
            # 3. Retreat stranded 0-energy Active into any energized bench attacker
            if len(my_active.get("energy", [])) == 0 and any(len(m.get("energy", [])) >= 1 for m in bench_list):
                return 140.0
            return -20.0

        if cls_name == "PassTurn":
            return 0.0

        return 10.0
