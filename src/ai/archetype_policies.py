from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from ptcg.core.enums import CardType, PokemonPosition, PokemonType, Stage

_WEAKNESS_FALLBACK: dict[str, set[CardType]] = {
    "Fezandipiti ex": {CardType.FIGHTING},
    "Meowth ex": {CardType.FIGHTING},
    "Dunsparce": {CardType.FIGHTING},
    "Dudunsparce": {CardType.FIGHTING},
    "Mega Kangaskhan ex": {CardType.FIGHTING},
    "Bloodmoon Ursaluna ex": {CardType.FIGHTING},
    "Squawkabilly ex": {CardType.FIGHTING},
    "Mew ex": {CardType.DARK},
    "Latias ex": {CardType.DRAGON, CardType.PSYCHIC},
    "Dragapult ex": set(),
    "Mega Lucario ex": {CardType.PSYCHIC},
    "N's Zoroark ex": {CardType.GRASS},
    "Mega Sharpedo ex": {CardType.GRASS},
}

_RESISTANCE_FALLBACK: dict[str, set[CardType]] = {
    "Munkidori": {CardType.FIGHTING},
}

_DRAW_ABILITY_NAMES = frozenset(
    {
        "Recon Directive",
        "Lunar Cycle",
        "Flip the Script",
        "Trade",
        "Run Away Draw",
        "Run Errand",
        "Teal Dance",
        "Team Rocket's Factory",
        "Ruler's Roar",
        "Metal Maker",
        "Adventurous Discovery",
        "Data Scan",
        "Fan Call",
        "Prism Tower",
    }
)

_BENCH_SEARCH_ITEMS = frozenset(
    {
        "Buddy-Buddy Poffin",
        "Nest Ball",
        "Fighting Gong",
        "Poké Pad",
        "Poke Pad",
        "Ultra Ball",
        "Bug Catching Set",
        "Earthen Vessel",
        "Terra Orb",
        "Secret Box",
        "Precious Trolley",
        "Team Rocket's Transceiver",
        "Rare Candy",
        "Hyper Aroma",
        "Night Stretcher",
        "Super Rod",
    }
)

_ENERGY_TARGETS: dict[str, list[CardType]] = {
    "Dragapult ex": [CardType.FIRE, CardType.PSYCHIC],
    "Drakloak": [CardType.FIRE, CardType.PSYCHIC],
    "Dreepy": [CardType.FIRE, CardType.PSYCHIC],
    "Mega Lucario ex": [CardType.FIGHTING, CardType.FIGHTING],
    "Riolu": [CardType.FIGHTING, CardType.FIGHTING],
    "Solrock": [CardType.FIGHTING],
    "Hariyama": [CardType.FIGHTING, CardType.FIGHTING, CardType.FIGHTING],
    "Munkidori": [CardType.DARK],
    "N's Zoroark ex": [CardType.DARK, CardType.DARK],
    "N's Zorua": [CardType.DARK, CardType.DARK],
    "N's Darumaka": [],
    "N's Darmanitan": [],
    "N's Reshiram": [],
    "Yveltal": [CardType.DARK],
    "Pecharunt ex": [CardType.DARK, CardType.DARK],
    "Mega Sharpedo ex": [CardType.DARK, CardType.DARK],
    "Carvanha": [CardType.DARK, CardType.DARK],
    "Cynthia's Garchomp ex": [CardType.FIGHTING, CardType.FIGHTING],
    "Cynthia's Gabite": [CardType.FIGHTING, CardType.FIGHTING],
    "Cynthia's Gible": [CardType.FIGHTING, CardType.FIGHTING],
    "Ethan's Typhlosion": [CardType.FIRE, CardType.FIRE],
    "Ethan's Quilava": [CardType.FIRE],
    "Ethan's Cyndaquil": [CardType.FIRE],
    "Mega Venusaur ex": [CardType.GRASS, CardType.GRASS, CardType.GRASS, CardType.GRASS],
    "Ivysaur": [CardType.GRASS, CardType.GRASS],
    "Bulbasaur": [CardType.GRASS, CardType.GRASS],
    "Teal Mask Ogerpon ex": [CardType.GRASS, CardType.GRASS, CardType.GRASS],
    "Mega Froslass ex": [CardType.WATER],
    "Mega Excadrill ex": [CardType.METAL, CardType.METAL, CardType.METAL],
    "Drilbur": [CardType.METAL, CardType.METAL],
    "Alakazam": [CardType.PSYCHIC],
    "Kadabra": [CardType.PSYCHIC],
    "Abra": [CardType.PSYCHIC],
    "Dipplin": [CardType.GRASS],
    "Applin": [CardType.GRASS],
    "Dhelmise": [CardType.PSYCHIC],
    "Team Rocket's Honchkrow": [CardType.DARK, CardType.COLORLESS],
    "Team Rocket's Murkrow": [CardType.DARK, CardType.COLORLESS],
    "Crustle": [CardType.GRASS, CardType.COLORLESS, CardType.COLORLESS],
    "Dwebble": [CardType.GRASS, CardType.COLORLESS, CardType.COLORLESS],
    "Mega Rayquaza ex": [CardType.FIRE, CardType.LIGHTNING, CardType.COLORLESS],
    "Mega Kangaskhan ex": [CardType.COLORLESS, CardType.COLORLESS, CardType.COLORLESS],
    "Slowking": [CardType.PSYCHIC, CardType.COLORLESS],
    "Slowpoke": [CardType.PSYCHIC, CardType.COLORLESS],
    "Wellspring Mask Ogerpon ex": [CardType.WATER, CardType.COLORLESS, CardType.COLORLESS],
    "Mega Starmie ex": [CardType.WATER, CardType.COLORLESS, CardType.COLORLESS],
    "Team Rocket's Articuno": [CardType.WATER, CardType.COLORLESS, CardType.COLORLESS],
    # Support / utility Pokemon that should NOT soak energy ahead of main attackers
    "Fezandipiti ex": [],
    "Meowth ex": [],
    "Shaymin": [],
    "Lunatone": [],
    "Budew": [],
    "Tatsugiri": [],
    "Dunsparce": [],
    "Dudunsparce": [],
    "Cleffa": [],
    "Psyduck": [],
    "Squawkabilly ex": [],
}

_EVO_BASIC_MAP: dict[str, str] = {
    "Mega Lucario ex": "Riolu",
    "Hariyama": "Makuhita",
    "Drakloak": "Dreepy",
    "Dragapult ex": "Dreepy",
    "N's Zoroark ex": "N's Zorua",
    "N's Darmanitan": "N's Darumaka",
    "Mega Sharpedo ex": "Carvanha",
    "Crustle": "Dwebble",
    "Dipplin": "Applin",
    "Thwackey": "Grookey",
    "Dudunsparce": "Dunsparce",
    "Kadabra": "Abra",
    "Alakazam": "Abra",
    "Ethan's Quilava": "Ethan's Cyndaquil",
    "Ethan's Typhlosion": "Ethan's Cyndaquil",
    "Cynthia's Gabite": "Cynthia's Gible",
    "Cynthia's Garchomp ex": "Cynthia's Gible",
    "Team Rocket's Honchkrow": "Team Rocket's Murkrow",
    "Metang": "Beldum",
    "Metagross": "Beldum",
    "Mega Excadrill ex": "Drilbur",
    "Ivysaur": "Bulbasaur",
    "Mega Venusaur ex": "Bulbasaur",
    "Mega Starmie ex": "Staryu",
    "Mega Froslass ex": "Snorunt",
    "Slowking": "Slowpoke",
    "Bayleef": "Chikorita",
    "Meganium": "Chikorita",
    "Dolliv": "Smoliv",
    "Arboliva ex": "Smoliv",
}

_SETUP_BASICS_PRIORITY = frozenset(
    {
        "Riolu",
        "Dreepy",
        "N's Zorua",
        "Carvanha",
        "Dwebble",
        "Applin",
        "Abra",
        "Ethan's Cyndaquil",
        "Cynthia's Gible",
        "Team Rocket's Murkrow",
        "Beldum",
        "Drilbur",
        "Bulbasaur",
        "Staryu",
        "Grookey",
        "Dunsparce",
    }
)

_EVO_FAMILIES: tuple[tuple[str, ...], ...] = (
    ("Dreepy", "Drakloak", "Dragapult ex"),
    ("Riolu", "Mega Lucario ex"),
    ("Makuhita", "Hariyama"),
    ("N's Zorua", "N's Zoroark ex"),
    ("N's Darumaka", "N's Darmanitan"),
    ("Carvanha", "Mega Sharpedo ex"),
    ("Dwebble", "Crustle"),
    ("Applin", "Dipplin"),
    ("Grookey", "Thwackey"),
    ("Dunsparce", "Dudunsparce"),
    ("Abra", "Kadabra", "Alakazam"),
    ("Beldum", "Metang", "Metagross"),
    ("Drilbur", "Mega Excadrill ex"),
    ("Ethan's Cyndaquil", "Ethan's Quilava", "Ethan's Typhlosion"),
    ("Cynthia's Gible", "Cynthia's Gabite", "Cynthia's Garchomp ex"),
    ("Team Rocket's Murkrow", "Team Rocket's Honchkrow"),
    ("Bulbasaur", "Ivysaur", "Mega Venusaur ex"),
    ("Staryu", "Mega Starmie ex"),
    ("Snorunt", "Mega Froslass ex"),
    ("Slowpoke", "Slowking"),
    ("Chikorita", "Bayleef", "Meganium"),
    ("Smoliv", "Dolliv", "Arboliva ex"),
)

_FAMILY_BY_MEMBER: dict[str, tuple[str, ...]] = {
    member: fam for fam in _EVO_FAMILIES for member in fam
}

_HIGH_VALUE_SEARCH = {
    "Dragapult ex": 100.0,
    "Mega Lucario ex": 100.0,
    "N's Zoroark ex": 100.0,
    "Mega Sharpedo ex": 98.0,
    "Mega Rayquaza ex": 98.0,
    "Mega Excadrill ex": 98.0,
    "Mega Venusaur ex": 98.0,
    "Mega Starmie ex": 98.0,
    "Cynthia's Garchomp ex": 98.0,
    "Ethan's Typhlosion": 96.0,
    "Ethan's Adventure": 94.0,
    "Alakazam": 95.0,
    "Drakloak": 95.0,
    "Dipplin": 92.0,
    "Thwackey": 92.0,
    "Hariyama": 90.0,
    "Pecharunt ex": 88.0,
    "Lillie's Determination": 92.0,
    "Boss's Orders": 90.0,
    "N's PP Up": 86.0,
    "N's Zekrom": 86.0,
    "N's Darmanitan": 85.0,
    "N's Reshiram": 82.0,
    "Crustle": 88.0,
    "Dwebble": 78.0,
    "Team Rocket's Honchkrow": 92.0,
    "Team Rocket's Articuno": 82.0,
    "Hero's Cape": 84.0,
    "Secret Box": 86.0,
    "Crispin": 84.0,
    "Cyrano": 78.0,
    "Team Rocket's Petrel": 76.0,
    "Poké Pad": 80.0,
    "Poke Pad": 80.0,
    "Black Belt's Training": 74.0,
    "Special Red Card": 55.0,
    "Fezandipiti ex": 82.0,
    "Lunatone": 86.0,
    "Solrock": 85.0,
    "Munkidori": 78.0,
    "Binding Mochi": 78.0,
    "Air Balloon": 74.0,
    "Buddy-Buddy Poffin": 84.0,
    "Fighting Gong": 84.0,
    "Ultra Ball": 82.0,
    "Rare Candy": 86.0,
    "Night Stretcher": 76.0,
    "Unfair Stamp": 72.0,
    "Fighting Energy": 74.0,
    "Basic Fighting Energy": 74.0,
    "Fire Energy": 74.0,
    "Basic Fire Energy": 74.0,
    "Psychic Energy": 74.0,
    "Basic Psychic Energy": 74.0,
    "Darkness Energy": 72.0,
    "Basic Darkness Energy": 72.0,
    "Grass Energy": 72.0,
    "Basic Grass Energy": 72.0,
    "Water Energy": 72.0,
    "Basic Water Energy": 72.0,
    "Metal Energy": 72.0,
    "Basic Metal Energy": 72.0,
    "Dreepy": 80.0,
    "Riolu": 80.0,
    "N's Zorua": 80.0,
    "Premium Power Pro": 72.0,
    "Gravity Mountain": 68.0,
    "Judge": 60.0,
    "Shaymin": 60.0,
    "Dudunsparce": 64.0,
    "Budew": 58.0,
    "Meowth ex": 54.0,
}

_DISCARD_PENALTY = {
    "Dragapult ex": -100.0,
    "Mega Lucario ex": -100.0,
    "N's Zoroark ex": -100.0,
    "Mega Sharpedo ex": -95.0,
    "Cynthia's Garchomp ex": -95.0,
    "Ethan's Typhlosion": -95.0,
    "Alakazam": -95.0,
    "Drakloak": -85.0,
    "Hero's Cape": -82.0,
    "Secret Box": -80.0,
    "Hariyama": -78.0,
    "Unfair Stamp": -76.0,
    "N's Zekrom": -75.0,
    "Boss's Orders": -72.0,
    "Lillie's Determination": -68.0,
    "Team Rocket's Articuno": -60.0,
    "Crispin": -55.0,
    "Fighting Gong": -56.0,
    "Night Stretcher": -58.0,
    "Rare Candy": -72.0,
    "N's PP Up": -54.0,
    "Binding Mochi": -48.0,
    "Team Rocket's Petrel": -38.0,
    "Cyrano": -35.0,
    "Ethan's Adventure": 42.0,   # Discarding Ethan's Adventure boosts Buddy Blast!
    "Basic Darkness Energy": 32.0,
    "Darkness Energy": 32.0,
    "Basic Fire Energy": 32.0,
    "Fire Energy": 32.0,
    "Basic Fighting Energy": 36.0,
    "Fighting Energy": 36.0,
    "Basic Grass Energy": 26.0,
    "Grass Energy": 26.0,
    "Basic Psychic Energy": 24.0,
    "Psychic Energy": 24.0,
    "Basic Water Energy": 24.0,
    "Water Energy": 24.0,
    "Basic Metal Energy": 24.0,
    "Metal Energy": 24.0,
    "Dhelmise": 46.0,
    "Shuppet": 44.0,
    "Banette": 44.0,
    "Crushing Hammer": 26.0,
    "Risky Ruins": 24.0,
    "Special Red Card": 20.0,
    "Judge": 14.0,
    "Black Belt's Training": 8.0,
    "Budew": 20.0,
    "Switch": 18.0,
    "Poké Pad": 10.0,
    "Poke Pad": 10.0,
    "Buddy-Buddy Poffin": 15.0,
}

_BYPASSES_ACTIVE_EFFECTS = frozenset(
    {
        "Shred",
        "Superb Scissors",
        "Destructive Drill",
        "Nebula Beam",
        "Powerful Hand",
        "Oil Salvo",
    }
)

_IGNORES_WEAKNESS_AND_RESISTANCE = frozenset(
    {
        "Cosmic Beam",
        "Nebula Beam",
        "Powerful Hand",
        "Oil Salvo",
    }
)


def _norm(s: str) -> str:
    return " ".join(str(s or "").strip().lower().split())


def _is_ex_name_or_obs(mon: dict[str, Any] | None) -> bool:
    if not mon:
        return False
    return str(mon.get("name", "")).endswith(" ex")


def _obs_prize_val(mon: dict[str, Any] | None) -> int:
    if not mon:
        return 1
    name = str(mon.get("name", ""))
    if name.startswith("Mega ") and name.endswith(" ex"):
        return 3
    if name.endswith(" ex"):
        return 2
    return 1


def _is_evo_abilities_suppressed(obs: dict[str, Any]) -> bool:
    for st in obs.get("stadium") or []:
        if "legendary pyroduct" in _norm(st.get("name", "")):
            return True
    return False


def _is_tools_suppressed(obs: dict[str, Any]) -> bool:
    for m in (obs.get("self", {}).get("active") or []) + (obs.get("self", {}).get("bench") or []) + (obs.get("opponent", {}).get("active") or []) + (obs.get("opponent", {}).get("bench") or []):
        if "klefki" in _norm(m.get("name", "")) and m in ((obs.get("self", {}).get("active") or []) + (obs.get("opponent", {}).get("active") or [])):
            return True
    for st in obs.get("stadium") or []:
        if "jamming tower" in _norm(st.get("name", "")):
            return True
    return False


def _is_crustle_immune(obs: dict[str, Any], opp_active: dict[str, Any] | None, attacker_is_ex: bool, atk_name: str) -> bool:
    if not opp_active or not attacker_is_ex:
        return False
    if _norm(opp_active.get("name", "")) != "crustle":
        return False
    if _is_evo_abilities_suppressed(obs):
        return False
    if atk_name in _BYPASSES_ACTIVE_EFFECTS:
        return False
    return True


def _night_joker_best_attack(
    obs: dict[str, Any],
    attacker_obs: dict[str, Any] | None,
    opp_active: dict[str, Any] | None,
) -> tuple[str, int]:
    """Return (copied_attack_name, raw_damage) available via Night Joker on self bench."""
    self_obs = obs.get("self") or {}
    opp_obs = obs.get("opponent") or {}
    bench = self_obs.get("bench") or []
    opp_discard = opp_obs.get("discard") or []

    crustle_wall = (
        opp_active is not None
        and _norm(opp_active.get("name", "")) == "crustle"
        and not _is_evo_abilities_suppressed(obs)
    )
    opp_hp = int(opp_active.get("hp", 150)) if opp_active else 150

    best_name = "Night Joker"
    best_dmg = 0

    for bmon in bench:
        bname = str(bmon.get("name", ""))
        if not bname.startswith("N's "):
            continue
        if bname == "N's Zekrom":
            # Shred (70) ignores Crustle's Mysterious Rock Inn!
            shred_dmg = 70
            if crustle_wall or shred_dmg >= opp_hp:
                if shred_dmg > best_dmg or crustle_wall:
                    best_name, best_dmg = "Shred", shred_dmg
            if not crustle_wall and 250 > best_dmg:
                best_name, best_dmg = "Rampaging Thunder", 250
        elif bname == "N's Reshiram":
            if not crustle_wall:
                max_hp = int(attacker_obs.get("max_hp", 280)) if attacker_obs else 280
                cur_hp = int(attacker_obs.get("hp", max_hp)) if attacker_obs else max_hp
                rage_dmg = 20 * max(0, (max_hp - cur_hp) // 10)
                if rage_dmg > best_dmg:
                    best_name, best_dmg = "Powerful Rage", rage_dmg
                if 170 > best_dmg:
                    best_name, best_dmg = "Virtuous Flame", 170
        elif bname == "N's Darmanitan":
            if not crustle_wall:
                basic_e_opp_disc = sum(1 for c in opp_discard if "energy" in _norm(c.get("name", "")))
                bd_dmg = 30 * basic_e_opp_disc
                if bd_dmg > best_dmg:
                    best_name, best_dmg = "Back Draft", bd_dmg
                if 90 > best_dmg:
                    best_name, best_dmg = "Flamebody Cannon", 90
        elif bname == "N's Zorua":
            if not crustle_wall and 20 > best_dmg:
                best_name, best_dmg = "Scratch", 20

    return best_name, best_dmg


def estimate_action_attack_damage(
    action: Any,
    obs: dict[str, Any],
) -> tuple[int, int, str]:
    """Universal 21-archetype damage calculator from `obs` + AttackAction.

    Returns `(active_damage, bench_spread_bonus, effective_attack_name)`.
    """
    atk = getattr(action, "attack", None)
    atk_name = str(getattr(atk, "name", ""))
    base_dmg = int(getattr(atk, "damage", 0) or 0)
    src = getattr(action, "source", None)
    src_name = str(getattr(src, "name", ""))
    src_type = getattr(src, "cardType", None)

    self_obs = obs.get("self") or {}
    opp_obs = obs.get("opponent") or {}
    self_active = (self_obs.get("active") or [None])[0]
    opp_active = (opp_obs.get("active") or [None])[0]
    self_bench = self_obs.get("bench") or []
    opp_bench = opp_obs.get("bench") or []
    self_hand = self_obs.get("hand") or []
    self_discard = self_obs.get("discard") or []
    self_board = ([self_active] if self_active else []) + list(self_bench)
    opp_board = ([opp_active] if opp_active else []) + list(opp_bench)

    eff_name = atk_name
    dmg = base_dmg
    spread_bonus = 0

    if atk_name == "Night Joker":
        eff_name, dmg = _night_joker_best_attack(obs, self_active, opp_active)
        if eff_name == "Flamebody Cannon" and opp_bench:
            spread_bonus = 90
    elif atk_name == "Powerful Hand":
        dmg = 20 * len(self_hand)
        return dmg, 0, eff_name
    elif atk_name == "Buddy Blast":
        ethan_adv = sum(1 for c in self_discard if _norm(c.get("name", "")) == "ethan's adventure")
        dmg = 40 + 60 * ethan_adv
    elif atk_name == "Rocket Feathers":
        tr_supps = sum(1 for c in self_hand if "team rocket" in _norm(c.get("name", "")) and any(k in _norm(c.get("name", "")) for k in ("archer", "ariana", "giovanni", "petrel", "proton")))
        dmg = 60 * max(1, tr_supps) if tr_supps > 0 else 0
    elif atk_name == "R Command":
        tr_disc = sum(1 for c in self_discard if "team rocket" in _norm(c.get("name", "")) and any(k in _norm(c.get("name", "")) for k in ("archer", "ariana", "giovanni", "petrel", "proton")))
        dmg = 20 * tr_disc
    elif atk_name == "Vengeful Anchor":
        hns = sum(1 for c in self_discard if _norm(c.get("name", "")) in ("dhelmise", "shuppet", "banette", "mimikyu"))
        dmg = 170 if hns >= 4 else 30
    elif atk_name == "Seek Inspiration":
        # Conservative estimate if deck has attackers (higher when Academy at Night just stacked top card)
        once_turn = (self_obs.get("public_flags") or {}).get("once_used_turn") or {}
        dmg = 180 if once_turn.get("Academy at Night") else 110
    elif atk_name == "Storm Emerald":
        fl_cnt = 0
        for mon in self_board + opp_board:
            for e in mon.get("energy") or []:
                if str(e).lower() in ("fire", "lightning"):
                    fl_cnt += 1
        dmg = 50 * fl_cnt
    elif atk_name == "Hungry Jaws":
        if self_active and int(self_active.get("hp", 300)) < int(self_active.get("max_hp", 300)):
            dmg = 270
        else:
            dmg = 120
    elif atk_name == "Dark Frost":
        has_tr_e = False
        if self_active:
            for att in self_active.get("attachments_detail") or []:
                if _norm(att.get("name", "")) == "team rocket's energy":
                    has_tr_e = True
                    break
        dmg = 120 if has_tr_e else 60
    elif atk_name == "Tenacious Tail":
        ex_cnt = sum(1 for m in opp_board if _is_ex_name_or_obs(m))
        dmg = 60 * ex_cnt
    elif atk_name == "Full Moon Rondo":
        dmg = 20 + 20 * (len(self_bench) + len(opp_bench))
    elif atk_name == "Irritated Burst":
        opp_prizes_left = int(opp_obs.get("prize_count", 6))
        dmg = 60 * max(0, 6 - opp_prizes_left)
    elif atk_name == "Do the Wave":
        dmg = 20 * len(self_bench)
    elif atk_name == "Maximum Drilling":
        e_cnt = len(self_active.get("energy") or []) if self_active else 0
        dmg = 330 if e_cnt >= 5 else 200
    elif atk_name == "Ground Melter":
        dmg = 120 if (obs.get("stadium") or []) else 60
    elif atk_name == "Resentful Refrain":
        dmg = 50 * int(opp_obs.get("hand_count", 0))
    elif atk_name == "Jewel Breaker":
        is_tera = opp_active is not None and _norm(opp_active.get("name", "")) in (
            "dragapult ex",
            "charizard ex",
            "teal mask ogerpon ex",
            "wellspring mask ogerpon ex",
            "cornerstone mask ogerpon ex",
            "hearthflame mask ogerpon ex",
            "terapagos ex",
            "hydreigon ex",
            "pikachu ex",
            "eevee ex",
        )
        dmg = 330 if is_tera else 100
    elif atk_name == "Raging Curse":
        counters = 0
        for b in self_bench:
            if str(b.get("name", "")).startswith("Cynthia's "):
                counters += max(0, (int(b.get("max_hp", 100)) - int(b.get("hp", 100))) // 10)
        dmg = 10 * counters
    elif atk_name == "Phantom Dive":
        spread_bonus = 60 if opp_bench else 0
    elif atk_name == "Jetting Blow":
        spread_bonus = 50 if opp_bench else 0
    elif atk_name == "Ghostly Blow":
        spread_bonus = 50 if opp_bench else 0
    elif atk_name == "Cosmic Beam":
        if not any(_norm(b.get("name", "")) == "lunatone" for b in self_bench):
            return 0, 0, eff_name

    # Crustle Mysterious Rock Inn immunity check
    attacker_is_ex = src_name.endswith(" ex") or getattr(src, "pokemonType", None) == PokemonType.EX
    if _is_crustle_immune(obs, opp_active, attacker_is_ex, eff_name):
        return 0, spread_bonus, eff_name

    if dmg <= 0 or not opp_active:
        return dmg, spread_bonus, eff_name

    # Modifiers before Weakness/Resistance
    self_flags = self_obs.get("public_flags") or {}
    if src_type == CardType.FIGHTING:
        dmg += int(self_obs.get("fighting_damage_bonus", self_flags.get("fighting_damage_bonus", 0)))
    if _is_ex_name_or_obs(opp_active):
        dmg += int(self_flags.get("ex_damage_bonus", 0))
    if not attacker_is_ex:
        dmg += int(self_flags.get("non_rulebox_damage_bonus", 0))

    if not _is_tools_suppressed(obs) and self_active:
        tools = [_norm(t) for t in (self_active.get("tool") or [])]
        is_pois = bool(self_active.get("_is_poisoned") or "POISONED" in (self_active.get("conditions") or []))
        if is_pois and "binding mochi" in tools:
            dmg += 40
        if (not attacker_is_ex) and _is_ex_name_or_obs(opp_active) and "brave bangle" in tools:
            dmg += 30

    if src_name.startswith("Cynthia's "):
        dmg += 30 * sum(1 for m in self_board if _norm(m.get("name", "")) == "cynthia's roserade")
    if src_type == CardType.FIRE and getattr(src, "stage", Stage.BASIC) != Stage.BASIC:
        dmg += 10 * sum(1 for m in self_board if _norm(m.get("name", "")) == "victini")

    # Weakness & Resistance
    if eff_name not in _IGNORES_WEAKNESS_AND_RESISTANCE and src_type is not None:
        opp_name = str(opp_active.get("name", ""))
        weak_set = _WEAKNESS_FALLBACK.get(opp_name, set())
        res_set = _RESISTANCE_FALLBACK.get(opp_name, set())
        if hasattr(action, "target") and getattr(action.target, "weakness", None):
            weak_set = set(action.target.weakness)
        if hasattr(action, "target") and getattr(action.target, "resistance", None):
            res_set = set(action.target.resistance)

        if src_type in weak_set and eff_name != "Raging Curse":
            dmg *= 2
        elif src_type in res_set and eff_name != "Rock Hurl":
            dmg = max(0, dmg - 30)

    return dmg, spread_bonus, eff_name


def _needed_energy_for_mon(mon_obj: Any) -> list[CardType]:
    name = str(getattr(mon_obj, "name", ""))
    if name in _ENERGY_TARGETS:
        return list(_ENERGY_TARGETS[name])
    # Fallback to strongest attack cost
    atks = list(getattr(mon_obj, "attacks", []) or [])
    if atks:
        best_atk = max(atks, key=lambda a: (int(getattr(a, "damage", 0) or 0), len(getattr(a, "cost", []) or [])))
        return list(getattr(best_atk, "cost", []) or [])
    return []


def _energy_attach_fit_score(
    energy_card: Any,
    target_mon: Any,
    obs: dict[str, Any] | None = None,
) -> float:
    """Evaluate how well `energy_card` advances `target_mon`'s attack/evolution energy requirements."""
    t_name = str(getattr(target_mon, "name", ""))
    have = list(getattr(target_mon, "energy", []) or [])
    needed = _needed_energy_for_mon(target_mon)
    provides = list(getattr(energy_card, "provides", []) or [])

    opp_obs = (obs.get("opponent") or {}) if obs else {}
    self_obs = (obs.get("self") or {}) if obs else {}
    opp_has_crustle = any(
        _norm(m.get("name", "")) in ("crustle", "dwebble")
        for m in (opp_obs.get("active") or []) + (opp_obs.get("bench") or [])
    )
    self_active = (self_obs.get("active") or [None])[0] if obs else None

    # Compute missing typed and colorless slots
    rem_needed = list(needed)
    for h in have:
        if h in rem_needed:
            rem_needed.remove(h)
        elif CardType.COLORLESS in rem_needed:
            rem_needed.remove(CardType.COLORLESS)

    specific_missing = [e for e in rem_needed if e != CardType.COLORLESS]
    colorless_missing = sum(1 for e in rem_needed if e == CardType.COLORLESS)

    score = 0.0
    matched_specific = 0
    matched_colorless = 0
    temp_spec = list(specific_missing)
    temp_c = colorless_missing
    for et in provides:
        if et == CardType.ANY and temp_spec:
            temp_spec.pop(0)
            matched_specific += 1
        elif et in temp_spec:
            temp_spec.remove(et)
            matched_specific += 1
        elif temp_c > 0:
            temp_c -= 1
            matched_colorless += 1

    self_board = ((self_obs.get("active") or []) + (self_obs.get("bench") or [])) if obs else []
    self_has_damage = any(int(m.get("hp", 100)) < int(m.get("max_hp", 100)) for m in self_board)
    has_ready_main_attacker = any(
        str(m.get("name", "")) not in (
            "Munkidori", "Budew", "Cleffa", "Tatsugiri", "Dunsparce", "Dudunsparce",
            "Shaymin", "Fezandipiti ex", "Meowth ex", "Lunatone", "Psyduck", "Pecharunt ex", "Yveltal",
        )
        and len(m.get("energy") or []) >= max(1, len(_ENERGY_TARGETS.get(str(m.get("name", "")), [CardType.COLORLESS, CardType.COLORLESS])))
        for m in self_board
    )

    if t_name == "Munkidori":
        if CardType.DARK not in provides:
            return -85.0
        if CardType.DARK in have:
            return -65.0
        if not (self_has_damage or has_ready_main_attacker):
            return -25.0

    if matched_specific > 0:
        score += 105.0 * matched_specific
        if not temp_spec and temp_c == 0:
            score += (185.0 if have else 85.0)  # Strong completion bonus so 2-energy aces finish before spreading!
        elif have:
            score += 22.0 * min(2, len(have))
    elif matched_colorless > 0:
        score += 38.0 * matched_colorless
        if not temp_spec and temp_c == 0:
            score += 45.0
    elif rem_needed:
        # Energy color doesn't satisfy ANY missing specific slot on target!
        score -= 85.0
    elif not needed:
        # Support / 0-energy utility Pokemon should not soak energy away from attackers
        score -= 65.0
    elif len(have) >= max(1, len(needed)):
        # Target already fully energized (stops 1-energy mons like Solrock from soaking extra)
        score -= 55.0

    if t_name in (
        "Mega Lucario ex", "Dragapult ex", "N's Zoroark ex", "Mega Sharpedo ex",
        "Cynthia's Garchomp ex", "Ethan's Typhlosion", "Mega Venusaur ex",
        "Mega Starmie ex", "Mega Excadrill ex", "Mega Rayquaza ex", "Mega Kangaskhan ex",
        "Crustle", "Slowking", "Dipplin", "Alakazam", "Team Rocket's Honchkrow",
    ):
        score += 75.0
    elif t_name in (
        "Riolu", "Dreepy", "Drakloak", "N's Zorua", "Makuhita", "Solrock",
        "Gible", "Gabite", "Cyndaquil", "Ethan's Cyndaquil", "Ethan's Quilava",
        "Carvanha", "Dwebble", "Team Rocket's Murkrow", "Teal Mask Ogerpon ex",
    ):
        score += 42.0
    elif t_name == "N's Zekrom":
        score += 85.0 if opp_has_crustle else -55.0
    elif t_name == "Munkidori":
        score += 45.0 if (CardType.DARK in provides and CardType.DARK not in have and (self_has_damage or has_ready_main_attacker)) else -25.0
    elif t_name in (
        "Fezandipiti ex", "Meowth ex", "Shaymin", "Lunatone", "Tatsugiri",
        "Budew", "Dunsparce", "Dudunsparce", "Cleffa", "Psyduck",
        "N's Reshiram", "Pecharunt ex", "Yveltal",
    ):
        score -= 55.0

    is_bench_tgt = getattr(target_mon, "position", None) != PokemonPosition.ACTIVE
    if is_bench_tgt and self_active is not None:
        sa_name = str(self_active.get("name", ""))
        sa_hp = int(self_active.get("hp", 100))
        active_pivot_or_dying = (
            sa_name in ("Budew", "Cleffa", "Tatsugiri", "Dunsparce", "Psyduck", "Yveltal")
            or (sa_hp <= 70 and sa_name not in ("Solrock", "N's Zekrom"))
        )
        if active_pivot_or_dying and t_name in (
            "Riolu", "Mega Lucario ex", "Dreepy", "Drakloak", "Dragapult ex",
            "N's Zorua", "N's Zoroark ex", "Solrock", "Carvanha", "Mega Sharpedo ex",
            "Ethan's Cyndaquil", "Ethan's Quilava", "Ethan's Typhlosion",
            "Teal Mask Ogerpon ex", "N's Zekrom",
        ):
            score += 28.0

    if getattr(target_mon, "position", None) == PokemonPosition.ACTIVE:
        score += 24.0 if t_name != "Yveltal" else 4.0
        if not temp_spec and temp_c == 0 and needed:
            score += 45.0
    return score


class ActionPriorPolicy:
    """Fast heuristic ordering over main-phase actions for beam expansion & move priors."""

    @staticmethod
    def score_action(action: Any, obs: dict[str, Any], avail: list[Any]) -> float:
        cls_name = type(action).__name__
        self_obs = obs.get("self") or {}
        opp_obs = obs.get("opponent") or {}
        your_prizes = int(self_obs.get("prize_count", 6))
        opp_prizes = int(opp_obs.get("prize_count", 6))
        hand = self_obs.get("hand") or []
        hand_count = len(hand)
        opp_hand_count = int(opp_obs.get("hand_count", 0))
        my_active = (self_obs.get("active") or [None])[0]
        opp_active = (opp_obs.get("active") or [None])[0]
        my_bench = self_obs.get("bench") or []
        opp_bench = opp_obs.get("bench") or []

        self_flags = self_obs.get("public_flags") or {}
        opp_crustle_active = (
            opp_active is not None
            and _norm(opp_active.get("name", "")) == "crustle"
            and not _is_evo_abilities_suppressed(obs)
        )
        opp_has_crustle = any(
            _norm(m.get("name", "")) in ("crustle", "dwebble")
            for m in ([opp_active] if opp_active else []) + list(opp_bench)
        )
        lunatone_in_play = any(
            _norm(m.get("name", "")) == "lunatone"
            for m in ([my_active] if my_active else []) + list(my_bench)
        )
        support_only_names = frozenset(
            {
                "Munkidori", "Budew", "Cleffa", "Tatsugiri", "Dunsparce", "Dudunsparce",
                "Shaymin", "Fezandipiti ex", "Meowth ex", "Lunatone", "Psyduck", "Pecharunt ex",
            }
        )

        def _bench_mon_ready_now(bm: dict[str, Any]) -> bool:
            bn = str(bm.get("name", ""))
            if bn in support_only_names:
                return False
            e_strs = [str(e).lower() for e in (bm.get("energy") or [])]
            if opp_crustle_active and bn.endswith(" ex"):
                if bn != "N's Zoroark ex" or not any(str(x.get("name", "")) == "N's Zekrom" for x in (([my_active] if my_active else []) + list(my_bench))):
                    return False
            if bn == "Solrock":
                return "fighting" in e_strs and lunatone_in_play
            if bn == "Mega Lucario ex":
                return "fighting" in e_strs
            if bn == "Dragapult ex":
                return "fire" in e_strs and "psychic" in e_strs
            if bn == "N's Zekrom":
                return len(e_strs) >= 2
            if bn in ("N's Zoroark ex", "Mega Sharpedo ex", "Cynthia's Garchomp ex", "Ethan's Typhlosion", "Mega Venusaur ex", "Mega Starmie ex", "Mega Excadrill ex", "Mega Rayquaza ex", "Team Rocket's Honchkrow", "Team Rocket's Articuno", "Hariyama", "Crustle", "Slowking", "Dipplin", "Alakazam"):
                req_n = len(_ENERGY_TARGETS.get(bn, []))
                return len(e_strs) >= max(1, req_n if req_n > 0 else 2)
            return False

        active_name = str(my_active.get("name", "")) if my_active else ""
        active_non_atk = bool(
            my_active
            and (
                active_name in (
                    "Budew", "Cleffa", "Tatsugiri", "Dunsparce", "Makuhita", "Riolu",
                    "Dreepy", "Shaymin", "Fezandipiti ex", "Meowth ex", "Lunatone",
                    "Psyduck", "Pecharunt ex",
                )
                or (active_name == "Hariyama" and len(my_active.get("energy") or []) < 3)
            )
        )
        active_effective_atk = any(
            type(a).__name__ == "AttackAction" and estimate_action_attack_damage(a, obs)[0] > 0
            for a in avail
        )
        active_wall_blocked = bool(my_active and opp_crustle_active and _is_ex_name_or_obs(my_active) and not active_effective_atk)
        bench_ready_now = any(_bench_mon_ready_now(b) for b in my_bench)

        # Determine if an immediate game-winning attack is already available
        has_winning_atk = False
        best_ko_attack = False
        if opp_active:
            opp_hp = int(opp_active.get("hp", 999))
            opp_prz = _obs_prize_val(opp_active)
            for a in avail:
                if type(a).__name__ == "AttackAction":
                    dmg, _sp, _en = estimate_action_attack_damage(a, obs)
                    if dmg >= opp_hp and dmg > 0:
                        best_ko_attack = True
                        if opp_prz >= your_prizes:
                            has_winning_atk = True
                            break

        if cls_name == "AttackAction":
            atk = getattr(action, "attack", None)
            atk_name = str(getattr(atk, "name", ""))
            opp_hp = int(opp_active.get("hp", 100)) if opp_active else 100
            opp_prz = _obs_prize_val(opp_active)
            dmg, spread, eff_name = estimate_action_attack_damage(action, obs)

            if atk_name == "Tuck Tail" and not my_bench:
                return -100.0
            if atk_name == "Cosmic Beam" and not any(_norm(b.get("name", "")) == "lunatone" for b in my_bench):
                return -60.0

            if dmg >= opp_hp and dmg > 0 and opp_prz >= your_prizes:
                return 800.0 + dmg

            score = 80.0 + dmg * 0.28 + spread * 0.35
            if dmg >= opp_hp and dmg > 0:
                score += 95.0 + opp_prz * 35.0
            # Penalize self-energy-discard attacks when a cheaper attack already KOs
            if atk_name in ("Draconic Buster", "Thunder Raid", "Flamebody Cannon", "Rampaging Thunder"):
                if dmg < opp_hp and best_ko_attack:
                    score -= 70.0
                elif atk_name == "Draconic Buster" and dmg < opp_hp:
                    score -= 22.0
            if eff_name in ("Phantom Dive", "Mega Brave", "Night Joker", "Shred", "Hungry Jaws", "Buddy Blast", "Powerful Hand"):
                score += 24.0
            if atk_name in ("Itchy Pollen", "Call for Family", "Find a Friend", "Collect", "Allure"):
                score += 45.0
            return score

        if cls_name == "UseAbilityAction":
            ab_name = str(getattr(getattr(action, "ability", None), "name", ""))
            src = getattr(action, "source", None)
            src_name = str(getattr(src, "name", ""))

            if ab_name == "Cursed Blast":
                # Guard: NEVER self-KO Dusknoir/Dusclops when opponent only needs 1 prize!
                if opp_prizes <= 1:
                    return -999.0
                blast_dmg = 130 if src_name == "Dusknoir" else 50
                can_secure_ko = any(
                    int(m.get("hp", 999)) <= blast_dmg
                    or (opp_active is m and int(m.get("hp", 999)) <= blast_dmg + 200)
                    for m in ([opp_active] if opp_active else []) + list(opp_bench)
                )
                return 265.0 if can_secure_ko else -45.0

            if ab_name == "Solar Transfer":
                # Only use Solar Transfer if Active needs Grass Energy to swing and a Bench mon has excess
                if has_winning_atk:
                    return -80.0
                active_e = len(my_active.get("energy") or []) if my_active else 0
                active_name = str(my_active.get("name", "")) if my_active else ""
                needs_more_grass = (active_name == "Mega Venusaur ex" and active_e < 4) or (active_e < 2)
                bench_has_grass = any(
                    any("grass" in str(e).lower() for e in (b.get("energy") or []))
                    for b in my_bench
                )
                uses = int(my_active.get("_solar_transfer_uses", 0) or 0) if my_active else 0
                if needs_more_grass and bench_has_grass and uses < 4:
                    return 210.0
                return -65.0

            if ab_name == "Subjugating Chains":
                if has_winning_atk or int(obs.get("turn_number", 0)) == 0:
                    return -80.0
                active_is_mochi_dark = bool(
                    my_active
                    and "Binding Mochi" in (my_active.get("tool") or [])
                    and my_active.get("name") in ("N's Zoroark ex", "Mega Sharpedo ex", "Roaring Moon ex", "Okidogi ex")
                )
                has_mochi_bench = any(
                    "Binding Mochi" in (b.get("tool") or [])
                    and len(b.get("energy") or []) >= 2
                    and b.get("name") in ("N's Zoroark ex", "Mega Sharpedo ex", "Roaring Moon ex", "Okidogi ex")
                    for b in my_bench
                )
                ready_dark_bench = any(
                    len(b.get("energy") or []) >= 2
                    and b.get("name") in ("N's Zoroark ex", "Mega Sharpedo ex", "Roaring Moon ex", "Okidogi ex")
                    for b in my_bench
                )
                if has_mochi_bench and not active_is_mochi_dark:
                    return 282.0
                if (not active_effective_atk or active_wall_blocked) and ready_dark_bench:
                    return 282.0
                return -55.0

            if ab_name == "Academy at Night":
                active_name = str(my_active.get("name", "")) if my_active else ""
                has_seek = any(
                    type(a).__name__ == "AttackAction"
                    and getattr(getattr(a, "attack", None), "name", "") == "Seek Inspiration"
                    for a in avail
                )
                return 315.0 if (active_name == "Slowking" and has_seek) else -30.0

            if ab_name in _DRAW_ABILITY_NAMES:
                # Strict deck-out guard: stop optional draw abilities when deck is thin!
                deck_left = int(self_obs.get("deck_count", 60))
                if deck_left <= 10:
                    return -120.0
                if deck_left <= 15 and hand_count >= 5:
                    return -45.0
                if ab_name == "Run Away Draw" and not my_bench:
                    return -50.0
                return 346.0

            if ab_name == "Adrena-Brain":
                has_low_opp = any(int(m.get("hp", 999)) <= 30 for m in ([opp_active] if opp_active else []) + list(opp_bench))
                return 268.0 if has_low_opp else 242.0

            return 240.0

        if cls_name == "EvolvePokemonAction":
            tgt_name = str(getattr(action.source, "name", ""))
            tgt_board = getattr(action, "target", None)
            if tgt_name == "Hariyama" and getattr(tgt_board, "position", None) == PokemonPosition.ACTIVE:
                act_e = len(getattr(tgt_board, "energy", []) or [])
                has_bench_setup = any(
                    str(b.get("name", "")) in ("Riolu", "Mega Lucario ex", "Solrock")
                    for b in my_bench
                )
                if act_e < 3 and has_bench_setup:
                    return -40.0
            if tgt_name in ("Drakloak", "N's Zoroark ex", "Dudunsparce", "Thwackey", "Metang", "Team Rocket's Honchkrow"):
                return 356.0
            if tgt_name == "Dusknoir" and opp_prizes <= 1:
                return 90.0
            return 306.0

        if cls_name == "PlayPokemonAction":
            src = action.source
            name = str(getattr(src, "name", ""))
            prizes = int(getattr(src, "prize", 1))
            if opp_prizes <= 2 and prizes >= 2:
                return -35.0
            if opp_prizes <= 3 and prizes >= 3:
                return -45.0
            primary_supp_in_hand = any(
                str(hc.get("name", "")) in (
                    "Lillie's Determination", "Crispin", "Professor's Research",
                    "Ethan's Adventure", "Team Rocket's Ariana",
                )
                for hc in hand
            )
            if name == "Meowth ex":
                has_persistent_draw = any(
                    _norm(m.get("name", "")) in ("lunatone", "drakloak", "n's zoroark ex", "thwackey", "dudunsparce")
                    for m in ([my_active] + list(my_bench))
                    if m
                )
                if (not self_flags.get("supporter_played")) and opp_prizes > 2 and (not primary_supp_in_hand) and ((not has_persistent_draw) or hand_count <= 2):
                    return 245.0
                return -45.0
            if name == "Fezandipiti ex":
                if self_flags.get("has_pokemon_dead") or (hand_count <= 2 and opp_prizes > 3):
                    return 262.0
                return -45.0
            if name == "Squawkabilly ex":
                if int(obs.get("turn_number", 0)) <= 1 and hand_count <= 4 and (not primary_supp_in_hand):
                    return 220.0
                return -45.0
            if name == "Pecharunt ex":
                ready_dark = any(
                    len(b.get("energy") or []) >= 2
                    and b.get("name") in ("N's Zoroark ex", "Mega Sharpedo ex", "Roaring Moon ex", "Okidogi ex")
                    for b in my_bench
                )
                if ready_dark and (not active_effective_atk or active_wall_blocked):
                    return 255.0
                return -45.0
            if name in ("N's Zekrom", "N's Reshiram"):
                has_zoro = any("zoroark" in _norm(m.get("name", "")) for m in ([my_active] if my_active else []) + list(my_bench))
                if name == "N's Zekrom" and opp_has_crustle:
                    return 298.0 if has_zoro else 170.0
                return 260.0 if has_zoro else 120.0
            return 296.0 if prizes == 1 else 240.0

        if cls_name == "AttachEnergyAction":
            fit = _energy_attach_fit_score(action.source, action.target, obs=obs)
            return max(110.0, min(290.0, 225.0 + 0.25 * fit))

        if cls_name == "UseToolAction":
            tool_name = str(getattr(action.source, "name", ""))
            tgt_name = str(getattr(action.target, "name", ""))
            if tool_name == "Hero's Cape":
                ace_capes = (
                    "N's Zoroark ex", "N's Zekrom", "Crustle", "Mega Kangaskhan ex",
                    "Dragapult ex", "Mega Lucario ex", "Mega Sharpedo ex",
                    "Cynthia's Garchomp ex", "Ethan's Typhlosion", "Mega Venusaur ex",
                    "Mega Starmie ex", "Mega Excadrill ex", "Mega Rayquaza ex",
                )
                return 242.0 if tgt_name in ace_capes else -40.0
            if tool_name == "Binding Mochi" and tgt_name in ("N's Zoroark ex", "Mega Sharpedo ex", "Pecharunt ex"):
                return 235.0
            if tool_name == "Air Balloon":
                return 216.0 + len(getattr(action.target, "retreat", []) or []) * 12.0
            if tool_name == "Brave Bangle" and not tgt_name.endswith(" ex"):
                return 220.0
            if tool_name == "Cynthia's Power Weight" and tgt_name.startswith("Cynthia's "):
                return 224.0
            return 175.0

        if cls_name == "UseItemAction":
            name = str(getattr(action.source, "name", ""))
            active_is_alakazam = my_active is not None and my_active.get("name") == "Alakazam"
            self_discard = self_obs.get("discard") or []
            if name == "Night Stretcher":
                energy_played = bool(self_flags.get("energy_played", False))
                hand_has_energy = any("energy" in _norm(c.get("name", "")) for c in hand)
                has_useful_e = (not energy_played) and (not hand_has_energy) and any(
                    "energy" in _norm(c.get("name", "")) for c in self_discard
                )
                has_useful_mon = any(
                    str(c.get("name", "")) not in ("Shaymin", "Budew", "Cleffa", "Tatsugiri", "Dunsparce", "Psyduck")
                    and (
                        len(_ENERGY_TARGETS.get(str(c.get("name", "")), [])) > 0
                        or str(c.get("name", "")) in ("Drakloak", "Dudunsparce", "Lunatone", "N's Zekrom", "N's Darmanitan", "Thwackey", "Metang")
                    )
                    for c in self_discard
                )
                return 318.0 if (has_useful_e or has_useful_mon) else -45.0
            if name in (
                "Buddy-Buddy Poffin", "Fighting Gong", "Poké Pad", "Poke Pad",
                "Nest Ball", "Bug Catching Set", "Team Rocket's Transceiver",
                "Rare Candy", "N's PP Up", "Earthen Vessel", "Terra Orb",
                "Hyper Aroma", "Precious Trolley", "Super Rod",
            ):
                return 334.0
            if name in ("Ultra Ball", "Secret Box"):
                if active_is_alakazam:
                    return 105.0
                if name == "Ultra Ball" and hand_count <= 3:
                    skipped_self = False
                    other_cards = []
                    for hc in hand:
                        if not skipped_self and str(hc.get("name", "")) == "Ultra Ball":
                            skipped_self = True
                            continue
                        other_cards.append(hc)
                    discardable_cnt = sum(
                        1 for hc in other_cards
                        if float(_DISCARD_PENALTY.get(str(hc.get("name", "")), 5.0)) >= 0.0
                    )
                    has_evolved_board = any(
                        str(m.get("name", "")) in (
                            "N's Zoroark ex", "Dragapult ex", "Mega Lucario ex", "Mega Sharpedo ex",
                            "Drakloak", "Hariyama", "Ethan's Typhlosion", "Crustle", "Alakazam",
                            "Mega Venusaur ex", "Team Rocket's Honchkrow", "Cynthia's Garchomp ex",
                        )
                        for m in ([my_active] if my_active else []) + list(my_bench)
                    )
                    if discardable_cnt < 2 and has_evolved_board:
                        return -40.0
                return 318.0
            if name == "Unfair Stamp":
                if opp_hand_count >= 5 and hand_count <= 4:
                    return 318.0
                if hand_count >= 7 and opp_hand_count <= 3:
                    return 45.0
                return 170.0
            if name == "Premium Power Pro":
                ppp_cnt = sum(1 for c in hand if _norm(c.get("name", "")) == "premium power pro")
                boost = 30 * min(2, max(1, ppp_cnt))
                flips_ko = bool(
                    opp_active
                    and any(
                        type(a).__name__ == "AttackAction"
                        and getattr(getattr(a, "source", None), "cardType", None) == CardType.FIGHTING
                        and 0 < estimate_action_attack_damage(a, obs)[0] < int(opp_active.get("hp", 999)) <= estimate_action_attack_damage(a, obs)[0] + boost
                        for a in avail
                    )
                )
                return 278.0 if flips_ko else -45.0
            if name == "Switch":
                if has_winning_atk:
                    return -80.0
                if my_active is not None and my_active.get("name") == "Crustle":
                    return -65.0
                if (active_non_atk or active_wall_blocked or not active_effective_atk) and bench_ready_now:
                    return 274.0
                return -35.0
            return 185.0

        if cls_name == "UseSupporterAction":
            name = str(getattr(action.source, "name", ""))
            max_atk_dmg = max(
                (estimate_action_attack_damage(a, obs)[0] for a in avail if type(a).__name__ == "AttackAction"),
                default=0,
            )
            if name == "Boss's Orders":
                if has_winning_atk:
                    return -80.0
                has_ko_gust = bool(
                    max_atk_dmg > 0
                    and any(int(b.get("hp", 999)) <= max_atk_dmg for b in opp_bench)
                )
                crustle_bypass_gust = bool(active_wall_blocked and any(_norm(b.get("name", "")) != "crustle" for b in opp_bench))
                if has_ko_gust or crustle_bypass_gust:
                    return 295.0
                return -45.0
            if name == "Black Belt's Training":
                flips_ex_ko = bool(
                    opp_active
                    and _is_ex_name_or_obs(opp_active)
                    and any(
                        type(a).__name__ == "AttackAction"
                        and 0 < estimate_action_attack_damage(a, obs)[0] < int(opp_active.get("hp", 999)) <= estimate_action_attack_damage(a, obs)[0] + 40
                        for a in avail
                    )
                )
                return 285.0 if flips_ex_ko else -45.0
            if name == "Ethan's Adventure":
                return 334.0
            if name in ("Lillie's Determination", "Professor's Research", "Team Rocket's Ariana"):
                if int(self_obs.get("deck_count", 60)) <= 5:
                    return -90.0
                return 328.0
            if name == "Team Rocket's Proton":
                return 328.0 if (int(obs.get("turn_number", 0)) <= 1 or len(my_bench) < 2) else 292.0
            if name in ("Crispin", "Rosa's Encouragement", "Salvatore", "Ciphermaniac's Codebreaking"):
                return 320.0
            if name == "Cyrano":
                ex_on_board = sum(1 for m in ([my_active] if my_active else []) + list(my_bench) if _is_ex_name_or_obs(m))
                return 320.0 if ex_on_board < 2 else -35.0
            if name == "Team Rocket's Archer":
                return 320.0 if (hand_count <= 4 or your_prizes > opp_prizes) else 110.0
            if name == "Team Rocket's Petrel":
                return 292.0
            if name == "Judge":
                if opp_hand_count >= 5 and hand_count <= 5:
                    return 190.0
                return -35.0
            if name == "Wally's Compassion":
                if has_winning_atk:
                    return -80.0
                if my_active and int(my_active.get("hp", 340)) <= 140:
                    return 225.0
                for b in my_bench:
                    if _obs_prize_val(b) >= 2 and int(b.get("hp", 340)) <= 190:
                        return 250.0
                return -35.0
            return 180.0

        if cls_name == "PutStadiumAction":
            st_name = str(getattr(action.source, "name", ""))
            if st_name == "Legendary Pyroduct":
                return 228.0
            if st_name == "Festival Grounds":
                return 245.0
            if st_name == "Team Rocket's Factory":
                return 230.0
            return 190.0

        if cls_name == "RetreatAction":
            if has_winning_atk or not my_active:
                return -80.0
            my_prz = _obs_prize_val(my_active)
            my_hp = int(my_active.get("hp", 100))
            has_balloon = "Air Balloon" in (my_active.get("tool") or [])
            ret_mon = getattr(action, "active_pokemon", None) or getattr(action, "source", None)
            raw_ret_cost = len(getattr(ret_mon, "retreat", []) or [])
            ns_castle = any(
                "n's castle" in _norm(st.get("name", "")) for st in (obs.get("stadium") or [])
            ) and active_name.startswith("N's ")
            paid_cost = 0 if ns_castle else max(0, raw_ret_cost - (2 if has_balloon else 0))

            if my_prz == 3 and opp_prizes <= 3 and my_hp <= 150:
                return 250.0
            if paid_cost > 1:
                return -45.0
            if (active_non_atk or active_wall_blocked or not active_effective_atk) and bench_ready_now:
                return 280.0 if paid_cost == 0 else 274.0
            if active_name in ("Budew", "Cleffa"):
                return -90.0
            return -25.0

        if cls_name == "PassTurn":
            has_any_atk = any(type(a).__name__ == "AttackAction" for a in avail)
            if has_any_atk:
                return -50.0
            return 0.0

        return 50.0


class StrategicChoicePolicy:
    """Legal-info choice resolver for ChooseCardAction prompts across all 21 archetypes."""

    @staticmethod
    def select_index(avail: list[Any], obs: dict[str, Any], tips: str = "") -> int:
        if len(avail) <= 1:
            return 0
        tips_low = (tips or "").lower()
        sample_chosen = getattr(avail[0], "chosen", []) or []
        if getattr(avail[0], "hidden", False) or "prize" in tips_low:
            return 0

        # Limit combinatorial explosion on very large search prompts deterministically
        step = max(1, len(avail) // 160)
        cand_indices = range(0, len(avail), step)

        best_idx = 0
        best_score = -1e12
        for idx in cand_indices:
            sc = StrategicChoicePolicy.score_choice(avail[idx], obs, tips_low)
            if sc > best_score:
                best_score = sc
                best_idx = idx
        return best_idx

    @staticmethod
    def score_choice(action: Any, obs: dict[str, Any], tips: str) -> float:
        chosen = list(getattr(action, "chosen", []) or [])
        self_obs = obs.get("self") or {}
        opp_obs = obs.get("opponent") or {}
        your_prizes = int(self_obs.get("prize_count", 6))
        opp_prizes = int(opp_obs.get("prize_count", 6))
        my_active = (self_obs.get("active") or [None])[0]
        opp_active = (opp_obs.get("active") or [None])[0]

        if len(chosen) == 1 and hasattr(chosen[0], "mode_key"):
            mk = chosen[0].mode_key
            if mk == "attack_again":
                return 300.0
            if mk == "go_second":
                return 120.0
            if mk == "go_first":
                return 100.0
            return 90.0

        # Night Joker / Seek Inspiration copied attack
        if len(chosen) == 1 and hasattr(chosen[0], "copied_attack"):
            atk = chosen[0].copied_attack
            aname = str(getattr(atk, "name", ""))
            opp_name = str(opp_active.get("name", "")) if opp_active else ""
            opp_hp = int(opp_active.get("hp", 150)) if opp_active else 150
            if opp_name == "Crustle" and aname in _BYPASSES_ACTIVE_EFFECTS:
                return 500.0
            if aname == "Trifrost":
                return 290.0 if len(opp_obs.get("bench") or []) >= 1 else 210.0
            if aname in ("Thunder Raid", "Flamebody Cannon"):
                return 260.0
            if aname == "Rampaging Thunder":
                return 280.0 if opp_hp > 170 else 210.0
            if aname in ("Jewel Breaker", "Virtuous Flame", "Ghostly Blow", "Back Draft"):
                return 230.0
            return float(getattr(atk, "damage", 0) or 0) + 40.0

        # Adrena-Brain counter count
        if len(chosen) == 1 and hasattr(chosen[0], "damage_counters"):
            return float(chosen[0].damage_counters) * 15.0

        # Rocket Feathers: discard minimum Team Rocket Supporters needed for KO (or cap to avoid wasting)
        if "rocket feathers" in tips:
            opp_hp = int(opp_active.get("hp", 120)) if opp_active else 120
            cnt = len(chosen)
            dmg = 60 * cnt
            if dmg >= opp_hp and opp_hp > 0:
                return 500.0 - cnt * 5.0
            return float(dmg)

        # Solar Transfer source vs dest
        if "solar transfer" in tips and "from" in tips:
            if not chosen:
                return -100.0
            mon = chosen[0]
            if getattr(mon, "position", None) == PokemonPosition.ACTIVE:
                return -80.0
            return 80.0 + len(getattr(mon, "energy", []) or []) * 15.0
        if "solar transfer" in tips and "to" in tips:
            if not chosen:
                return -100.0
            mon = chosen[0]
            if getattr(mon, "position", None) == PokemonPosition.ACTIVE:
                return 160.0
            return 40.0

        # Setup bench: avoid benching high-liability 2-prizers or clunky 3-retreaters on T0
        if "setup (bench" in tips:
            if not chosen:
                return 0.0
            hold = {"Meowth ex", "Fezandipiti ex", "Squawkabilly ex", "Bloodmoon Ursaluna ex", "Pecharunt ex", "N's Zekrom", "N's Reshiram"}
            total = 0.0
            for c in chosen:
                nm = str(getattr(c, "name", ""))
                total += -45.0 if nm in hold else 45.0
            return total

        # Gust opponent bench (Boss's Orders / Heave-Ho Catcher - MUST run before Own switch!)
        if ("opponent" in tips and ("switch" in tips or "active" in tips)) or "heave-ho" in tips:
            if not chosen:
                return 25.0
            tgt = chosen[0]
            tgt_name = str(getattr(tgt, "name", ""))
            if tgt_name == "Crustle":
                return -220.0
            prz = int(getattr(tgt, "prize", 1))
            hp = int(getattr(tgt, "hp", 100))
            tgt_e = len(getattr(tgt, "energy", []) or [])
            tgt_retreat = len(getattr(tgt, "retreat", []) or [])

            # Conservative ready-attack upper bound from our board
            f_bonus = int(self_obs.get("fighting_damage_bonus", 0) or 0)
            has_luna = any(_norm(b.get("name", "")) == "lunatone" for b in ((self_obs.get("active") or []) + (self_obs.get("bench") or [])))
            has_zek = any(str(b.get("name", "")) == "N's Zekrom" for b in (self_obs.get("bench") or []))
            max_ready_dmg = 0
            for idx_b, bm in enumerate((self_obs.get("active") or []) + (self_obs.get("bench") or [])):
                bn = str(bm.get("name", ""))
                be = len(bm.get("energy") or [])
                if be == 0:
                    continue
                is_act = idx_b == 0
                est = 0
                if bn == "Mega Lucario ex":
                    est = (270 if be >= 2 else 130) + f_bonus
                elif bn == "Hariyama" and be >= 3:
                    est = 210 + f_bonus
                elif bn == "Solrock" and has_luna and be >= 1:
                    est = 70 + f_bonus
                elif bn == "Dragapult ex" and be >= 2:
                    est = 200
                elif bn == "N's Zoroark ex" and be >= 2:
                    est = 250 if has_zek else 170
                elif bn == "Mega Sharpedo ex" and be >= 2:
                    est = 270
                elif bn == "Cynthia's Garchomp ex" and be >= 2:
                    est = 260
                elif bn == "Ethan's Typhlosion" and be >= 1:
                    est = 220
                elif bn == "Mega Venusaur ex" and be >= 4:
                    est = 240
                elif bn == "Alakazam" and be >= 1:
                    est = 20 * len(self_obs.get("hand") or [])
                elif bn == "Crustle" and be >= 3:
                    est = 120
                if not is_act:
                    est = int(est * 0.9)
                if est > max_ready_dmg:
                    max_ready_dmg = est

            if max_ready_dmg > 0 and hp <= max_ready_dmg:
                return 300.0 + prz * 50.0 + (200.0 if prz >= your_prizes else 0.0)
            if hp >= 270 or prz >= 3:
                return -180.0
            support_trap = tgt_name in (
                "Fezandipiti ex", "Pecharunt ex", "Meowth ex", "Lunatone",
                "Squawkabilly ex", "Shaymin", "Munkidori", "Genesect", "Dudunsparce",
            )
            trap_sc = (120.0 if support_trap else 30.0) + tgt_retreat * 20.0 - tgt_e * 25.0 + prz * 15.0
            return trap_sc

        # Own switch / retreat / KO promotion (MUST run BEFORE Opening active!)
        if (
            ("retreat" in tips or "knocked out" in tips or "switch" in tips or "subjugating chains" in tips)
            and "opponent" not in tips
            and "heave-ho" not in tips
        ):
            if not chosen:
                return -30.0
            mon = chosen[0]
            if "discard some energies" in tips:
                return -float(len(chosen))
            support_only = {
                "Munkidori", "Budew", "Cleffa", "Tatsugiri", "Dunsparce", "Dudunsparce",
                "Shaymin", "Fezandipiti ex", "Meowth ex", "Lunatone", "Psyduck", "Pecharunt ex",
            }
            nm = str(getattr(mon, "name", ""))
            prz = int(getattr(mon, "prize", 1))
            hp = int(getattr(mon, "hp", 100))
            e_list = list(getattr(mon, "energy", []) or [])
            e_cnt = len(e_list)
            needed = _needed_energy_for_mon(mon)
            board_all = (self_obs.get("active") or []) + (self_obs.get("bench") or [])
            has_luna = any(_norm(b.get("name", "")) == "lunatone" for b in board_all)
            has_meganium = any(_norm(b.get("name", "")) == "meganium" for b in board_all)
            grass_cnt = sum(1 for e in e_list if e == CardType.GRASS)
            eff_e_cnt = (e_cnt + grass_cnt) if has_meganium else e_cnt
            can_swing_ready = (nm not in support_only) and bool(
                (needed and eff_e_cnt >= len(needed))
                or (nm == "Mega Venusaur ex" and (grass_cnt >= 2 if has_meganium else e_cnt >= 4))
                or (nm == "Mega Lucario ex" and CardType.FIGHTING in e_list)
                or (nm == "Solrock" and CardType.FIGHTING in e_list and has_luna)
                or (nm == "Dragapult ex" and CardType.FIRE in e_list and CardType.PSYCHIC in e_list)
            )
            sc = (eff_e_cnt * 38.0 if nm not in support_only else 0.0) + hp * 0.14
            if can_swing_ready:
                sc += 260.0 + eff_e_cnt * 20.0
            elif nm in support_only:
                sc -= 50.0
            elif hp >= 100 or len(getattr(mon, "retreat", []) or []) == 0:
                sc += 95.0

            if ("retreat" in tips or "switch" in tips) and my_active and nm == str(my_active.get("name", "")):
                sc -= 200.0
            if nm == "Budew" and hp <= 40:
                sc -= 90.0
            if nm in ("Fezandipiti ex", "Meowth ex", "Pecharunt ex", "Squawkabilly ex") and opp_prizes <= 3:
                sc -= 160.0
            elif nm in ("Fezandipiti ex", "Meowth ex", "Pecharunt ex", "Squawkabilly ex"):
                sc -= 60.0
            if prz >= 3 and opp_prizes <= 3 and (not can_swing_ready or hp <= 180):
                sc -= 160.0
            if len(getattr(mon, "retreat", []) or []) == 0:
                sc += 20.0
            return sc

        # Opening active (strictly T0 starter selection; never intercepts retreat/switch/gust!)
        if (
            ("game start" in tips or "active spot" in tips)
            and "retreat" not in tips
            and "switch" not in tips
            and "knocked out" not in tips
            and "subjugating" not in tips
            and "opponent" not in tips
            and "heave-ho" not in tips
        ):
            if not chosen:
                return -50.0
            nm = str(getattr(chosen[0], "name", ""))
            prefs = {
                "Budew": 100.0,
                "Tatsugiri": 96.0,
                "Solrock": 92.0,
                "Yveltal": 88.0,
                "Dreepy": 85.0,
                "Riolu": 84.0,
                "N's Zorua": 86.0,
                "Dwebble": 82.0,
                "Lunatone": 72.0,
                "N's Zekrom": 20.0,
                "N's Reshiram": 25.0,
                "Pecharunt ex": 10.0,
                "Meowth ex": 10.0,
                "Fezandipiti ex": 10.0,
            }
            return prefs.get(nm, 50.0 if int(getattr(chosen[0], "prize", 1)) == 1 else 15.0)

        # Damage counters placement (Adrena-Brain / Phantom Dive)
        if "damage counter" in tips:
            if not chosen:
                return -50.0
            tgt = chosen[0]
            if "move damage counters from" in tips:
                mhp = int(getattr(tgt, "max_hp", getattr(tgt, "hp", 100)))
                dmg = max(0, mhp - int(getattr(tgt, "hp", mhp)))
                return dmg * 1.5 + int(getattr(tgt, "prize", 1)) * 25.0
            hp = int(getattr(tgt, "hp", 100))
            prz = int(getattr(tgt, "prize", 1))
            sc = prz * 45.0 + max(0, 140 - hp) * 1.3
            if hp <= 60:
                sc += 110.0
            if hp <= 10:
                sc += 160.0
            return sc

        # Discard cost (context-aware energy preservation & full-bench fodder)
        if "discard" in tips and "from your discard" not in tips and "opponent" not in tips:
            self_flags = self_obs.get("public_flags") or {}
            energy_played = bool(self_flags.get("energy_played", False))
            hand_cards = list(self_obs.get("hand") or [])
            my_bench = list(self_obs.get("bench") or [])
            board_mons = (self_obs.get("active") or []) + my_bench
            hand_energy_cnt = sum(1 for hc in hand_cards if "energy" in _norm(hc.get("name", "")))
            has_pp_up_and_target = any(_norm(hc.get("name", "")) == "n's pp up" for hc in hand_cards) and any(
                str(b.get("name", "")).startswith("N's ") for b in my_bench
            )
            total_disc = 0.0
            for c in chosen:
                cname = str(getattr(c, "name", ""))
                cnorm = _norm(cname)
                if "energy" in cnorm:
                    prov = list(getattr(c, "provides", []) or [])
                    board_needs_type = any(
                        len(bm.get("energy") or []) < max(2, len(_ENERGY_TARGETS.get(str(bm.get("name", "")), [])))
                        and any(p == req for p in prov for req in _ENERGY_TARGETS.get(str(bm.get("name", "")), []))
                        for bm in board_mons
                    )
                    if (not energy_played) and hand_energy_cnt <= 1 and (not has_pp_up_and_target) and board_needs_type:
                        total_disc += -22.0
                    else:
                        total_disc += float(_DISCARD_PENALTY.get(cname, 5.0))
                elif len(my_bench) >= 4 and cname in ("Buddy-Buddy Poffin", "Nest Ball"):
                    total_disc += 32.0
                else:
                    total_disc += float(_DISCARD_PENALTY.get(cname, 5.0))
            return total_disc

        # Crispin Prompt 1: leave the immediately-needed attach type in deck if energyPlayedTurn is True
        if "crispin" in tips and "into your hand" in tips and chosen:
            e_card = chosen[0]
            prov = list(getattr(e_card, "provides", []) or [])
            if prov:
                board_mons = (self_obs.get("active") or []) + (self_obs.get("bench") or [])
                # Check if an attacker only lacks 1 specific type right now; if so, prefer attaching that type in Prompt 2
                urgent_types: set[CardType] = set()
                for bm in board_mons:
                    bname = str(bm.get("name", ""))
                    if bname not in _ENERGY_TARGETS:
                        continue
                    have_strs = [str(e).lower() for e in (bm.get("energy") or [])]
                    req = list(_ENERGY_TARGETS[bname])
                    for hs in have_strs:
                        for rt in list(req):
                            if rt.name.lower() == hs:
                                req.remove(rt)
                                break
                    if len(req) == 1 and req[0] != CardType.COLORLESS:
                        urgent_types.add(req[0])
                if urgent_types and prov[0] in urgent_types:
                    # Prefer putting a different needed type into hand so Prompt 2 can attach the urgent type!
                    return 60.0
                if urgent_types and prov[0] not in urgent_types:
                    return 135.0

        # Energy attachment from deck/discard (N's PP Up / Crispin / Aura Jab / Rosa's Encouragement)
        if "attach" in tips and "to" in tips and "from your discard" not in tips:
            if not chosen:
                return -10.0
            mon = chosen[0]
            inferred_ct: CardType | None = None
            for kw, ct in (
                ("fire", CardType.FIRE),
                ("psychic", CardType.PSYCHIC),
                ("darkness", CardType.DARK),
                ("dark", CardType.DARK),
                ("fighting", CardType.FIGHTING),
                ("grass", CardType.GRASS),
                ("water", CardType.WATER),
                ("lightning", CardType.LIGHTNING),
                ("metal", CardType.METAL),
            ):
                if kw in tips:
                    inferred_ct = ct
                    break
            if inferred_ct is not None:
                class _DummyEnergy:
                    provides = [inferred_ct]
                return 100.0 + _energy_attach_fit_score(_DummyEnergy(), mon, obs=obs)
            e_cnt = len(getattr(mon, "energy", []) or [])
            needed = _needed_energy_for_mon(mon)
            rem = max(0, len(needed) - e_cnt)
            sc = 60.0 + (75.0 if rem > 0 else -40.0)
            nm = str(getattr(mon, "name", ""))
            if nm in ("Dragapult ex", "Mega Lucario ex", "N's Zoroark ex", "Mega Sharpedo ex", "Cynthia's Garchomp ex", "Ethan's Typhlosion", "Mega Venusaur ex", "Mega Starmie ex", "Mega Excadrill ex", "Mega Rayquaza ex"):
                sc += 65.0
            elif nm in ("Drakloak", "Dreepy", "Riolu", "N's Zorua", "Solrock", "N's Zekrom", "N's Darmanitan", "N's Reshiram"):
                sc += 42.0
            elif nm == "Munkidori":
                self_board = (self_obs.get("active") or []) + (self_obs.get("bench") or [])
                self_has_damage = any(int(m.get("hp", 100)) < int(m.get("max_hp", 100)) for m in self_board)
                has_ready_main = any(
                    str(m.get("name", "")) not in (
                        "Munkidori", "Budew", "Cleffa", "Tatsugiri", "Dunsparce", "Dudunsparce",
                        "Shaymin", "Fezandipiti ex", "Meowth ex", "Lunatone", "Psyduck", "Pecharunt ex", "Yveltal",
                    )
                    and len(m.get("energy") or []) >= max(1, len(_ENERGY_TARGETS.get(str(m.get("name", "")), [CardType.COLORLESS, CardType.COLORLESS])))
                    for m in self_board
                )
                if CardType.DARK not in (getattr(mon, "energy", []) or []) and (self_has_damage or has_ready_main):
                    sc += 45.0
                else:
                    sc -= 40.0
            elif nm in ("Fezandipiti ex", "Meowth ex", "Shaymin", "Lunatone"):
                sc -= 35.0
            if getattr(mon, "position", None) == PokemonPosition.ACTIVE:
                sc += 18.0
            return sc

        if not chosen:
            return -5.0
        # Context-aware energy / Pokemon search scoring
        board_mons = (self_obs.get("active") or []) + (self_obs.get("bench") or [])
        opp_mons = (opp_obs.get("active") or []) + (opp_obs.get("bench") or [])
        opp_has_crustle = any(_norm(m.get("name", "")) in ("crustle", "dwebble") for m in opp_mons)
        missing_types: set[str] = set()
        for bm in board_mons:
            bname = str(bm.get("name", ""))
            have_strs = [str(e).lower() for e in (bm.get("energy") or [])]
            for req_ct in _ENERGY_TARGETS.get(bname, []):
                req_low = req_ct.name.lower()
                if req_low not in have_strs:
                    missing_types.add(req_low)
        board_names = {str(bm.get("name", "")) for bm in board_mons}
        hand_cards = list(self_obs.get("hand") or [])
        hand_names = {str(c.get("name", "")) for c in hand_cards}
        board_and_hand = board_names | hand_names
        bh_counts: dict[str, int] = {}
        for bm in board_mons:
            bn = str(bm.get("name", ""))
            bh_counts[bn] = bh_counts.get(bn, 0) + 1
        for hc in hand_cards:
            hn = str(hc.get("name", ""))
            bh_counts[hn] = bh_counts.get(hn, 0) + 1

        hand_energy_types = {
            kw
            for hc in hand_cards
            for kw in ("fighting", "fire", "psychic", "dark", "grass", "water", "lightning", "metal")
            if "energy" in _norm(hc.get("name", "")) and kw in _norm(hc.get("name", ""))
        }

        total = len(chosen) * 28.0
        for c in chosen:
            nm = str(getattr(c, "name", ""))
            base_val = _HIGH_VALUE_SEARCH.get(nm, 45.0)
            prov = getattr(c, "provides", None)
            if prov:
                needs_type = any(p.name.lower() in missing_types for p in prov)
                hand_lacks_type = any(p.name.lower() in missing_types and p.name.lower() not in hand_energy_types for p in prov)
                if needs_type and hand_lacks_type:
                    base_val += 16.0
                else:
                    base_val -= 12.0
            else:
                if nm in _EVO_BASIC_MAP:
                    base_basic = _EVO_BASIC_MAP[nm]
                    stage1_for_s2 = {
                        "Dragapult ex": "Drakloak",
                        "Alakazam": "Kadabra",
                        "Ethan's Typhlosion": "Ethan's Quilava",
                        "Cynthia's Garchomp ex": "Cynthia's Gabite",
                        "Metagross": "Metang",
                        "Mega Venusaur ex": "Ivysaur",
                        "Meganium": "Bayleef",
                        "Arboliva ex": "Dolliv",
                    }.get(nm)
                    has_prevo_on_board = (base_basic in board_names) or (stage1_for_s2 is not None and stage1_for_s2 in board_names)
                    has_basic_anywhere = (base_basic in board_and_hand) or (stage1_for_s2 is not None and stage1_for_s2 in board_and_hand)
                    if not has_basic_anywhere:
                        base_val -= 65.0
                    elif has_prevo_on_board and nm not in hand_names:
                        base_val += 42.0
                elif nm in _SETUP_BASICS_PRIORITY:
                    family = _FAMILY_BY_MEMBER.get(nm, (nm,))
                    family_cnt = sum(bh_counts.get(m, 0) for m in family)
                    has_evo_in_hand = any(
                        evo_name in hand_names and basic_name == nm
                        for evo_name, basic_name in _EVO_BASIC_MAP.items()
                    )
                    if family_cnt == 0:
                        base_val += 64.0 if has_evo_in_hand else 48.0
                    elif family_cnt == 1:
                        base_val += 14.0
                elif nm == "Lunatone" and "Solrock" in board_and_hand and "Lunatone" not in board_and_hand:
                    base_val += 14.0
                elif nm == "Solrock" and "Lunatone" in board_and_hand and "Solrock" not in board_and_hand:
                    base_val += 14.0

                if opp_has_crustle:
                    if nm == "N's Zekrom" and "N's Zekrom" not in board_and_hand:
                        base_val += 42.0
                    elif nm == "Munkidori":
                        base_val += 45.0
                    elif nm == "Pecharunt ex":
                        base_val -= 25.0
                    elif not nm.endswith(" ex") and nm != "N's Zekrom" and nm in _ENERGY_TARGETS and len(_ENERGY_TARGETS[nm]) > 0:
                        base_val += 35.0
            total += base_val
        return total


class StrategicRolloutPolicy:
    """Fast greedy rollout policy for determinized beam completion & self-play."""

    @staticmethod
    def select_action_index(obs: dict[str, Any], info: dict[str, Any]) -> int:
        avail = info.get("raw_available_actions") or []
        if len(avail) <= 1:
            return 0
        if info.get("is_choosing_card"):
            prompt = info.get("prompt")
            tips = str(getattr(prompt, "tips", "") or "")
            return StrategicChoicePolicy.select_index(avail, obs, tips)

        best_idx = 0
        best_score = -1e12
        for idx, act in enumerate(avail):
            sc = ActionPriorPolicy.score_action(act, obs, avail)
            if sc > best_score:
                best_score = sc
                best_idx = idx
        return best_idx
