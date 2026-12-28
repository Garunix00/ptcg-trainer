from __future__ import annotations

import copy
import json
import random
import sys
import unicodedata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from ptcg.core.card import EnergyCard, PokemonCard, StadiumCard, ToolCard
from ptcg.core.card_registry import registry
from ptcg.core.enums import CardPosition, PlayerId, PokemonPosition, Stage
from ptcg.core.envs import PokemonTCG
from ptcg.core.player import Player
from ptcg.core.state import State
from ptcg.utils.checker import StateCheckError
from ptcg.utils.load_deck import load_deck

from src.cards.engine_cards.stage2_batch3 import apply_gravity_mountain_to_pokemon
from src.cards.plugin_loader import register_trainer_cards
from src.web.card_art import resolve_card_image_url

ENERGY_ID_BY_KEY: dict[str, str] = {
    "grass": "SVE-001",
    "fire": "SVE-002",
    "water": "SVE-003",
    "lightning": "SVE-004",
    "psychic": "SVE-005",
    "fighting": "SVE-006",
    "dark": "SVE-007",
    "darkness": "SVE-007",
    "metal": "SVE-008",
}

ENERGY_NAME_BY_KEY: dict[str, str] = {
    "grass": "Grass Energy",
    "fire": "Fire Energy",
    "water": "Water Energy",
    "lightning": "Lightning Energy",
    "psychic": "Psychic Energy",
    "fighting": "Fighting Energy",
    "dark": "Darkness Energy",
    "darkness": "Darkness Energy",
    "metal": "Metal Energy",
}

TOOL_ID_BY_NAME: dict[str, str] = {
    "air balloon": "ASC-181",
}

STADIUM_ID_BY_NAME: dict[str, str] = {
    "gravity mountain": "SSP-177",
    "risky ruins": "MEG-127",
}

BUILTIN_PRESETS: dict[str, dict[str, Any]] = {
    "mega_lucario_lethal_puzzle": {
        "preset_id": "mega_lucario_lethal_puzzle",
        "name": "Mega Lucario ex Lethal Math (2 vs 3 Prizes)",
        "description": "Dragapult ex is Active at 300 HP. Find the winning line with Fighting Energy, Premium Power Pro, or Boss's Orders.",
        "player_deck": "mega_lucario_hariyama_las_vegas",
        "opp_deck": "dragapult_ex_las_vegas",
        "turn_number": 6,
        "active_turn": "you",
        "stadium": "Risky Ruins",
        "your_prizes": 2,
        "opp_prizes": 3,
        "your_fighting_bonus": 0,
        "your_pokemon_ko_last_turn": False,
        "opp_hand_size": 5,
        "you": {
            "active": {
                "name": "Mega Lucario ex",
                "damage": 70,
                "energy": ["fighting"],
                "tools": ["Air Balloon"],
            },
            "bench": [
                {"name": "Lunatone", "damage": 0, "energy": [], "tools": []},
                {"name": "Solrock", "damage": 0, "energy": [], "tools": []},
                {"name": "Riolu", "damage": 20, "energy": ["fighting"], "tools": []},
                {"name": "Hariyama", "damage": 0, "energy": ["fighting", "fighting"], "tools": []},
            ],
            "hand": [
                "Fighting Energy",
                "Premium Power Pro",
                "Boss's Orders",
                "Ultra Ball",
                "Wally's Compassion",
            ],
            "discard": [
                "Fighting Energy",
                "Fighting Energy",
                "Lillie's Determination",
            ],
        },
        "opponent": {
            "active": {
                "name": "Dragapult ex",
                "damage": 20,
                "energy": ["fire", "psychic"],
                "tools": [],
            },
            "bench": [
                {"name": "Drakloak", "damage": 0, "energy": [], "tools": []},
                {"name": "Drakloak", "damage": 0, "energy": ["fire"], "tools": []},
                {"name": "Munkidori", "damage": 0, "energy": ["dark"], "tools": []},
            ],
            "hand": [],
            "discard": [
                "Buddy-Buddy Poffin",
                "Lillie's Determination",
            ],
        },
    },
    "dragapult_gravity_munki_endgame": {
        "preset_id": "dragapult_gravity_munki_endgame",
        "name": "Dragapult ex + Munkidori 4-Prize Checkmate",
        "description": "Gravity Mountain is in play (290 max HP). Use Munkidori Adrena-Brain counter math + Phantom Dive to close out 4 prizes.",
        "player_deck": "dragapult_ex_las_vegas",
        "opp_deck": "mega_lucario_hariyama_las_vegas",
        "turn_number": 8,
        "active_turn": "you",
        "stadium": "Gravity Mountain",
        "your_prizes": 4,
        "opp_prizes": 2,
        "your_fighting_bonus": 0,
        "your_pokemon_ko_last_turn": True,
        "opp_hand_size": 4,
        "you": {
            "active": {
                "name": "Dragapult ex",
                "damage": 30,
                "energy": ["fire", "psychic"],
                "tools": [],
            },
            "bench": [
                {"name": "Drakloak", "damage": 0, "energy": ["fire"], "tools": []},
                {"name": "Drakloak", "damage": 0, "energy": [], "tools": []},
                {"name": "Munkidori", "damage": 0, "energy": ["dark"], "tools": []},
                {"name": "Fezandipiti ex", "damage": 0, "energy": [], "tools": []},
            ],
            "hand": [
                "Boss's Orders",
                "Night Stretcher",
                "Risky Ruins",
                "Crushing Hammer",
                "Poke Pad",
            ],
            "discard": [
                "Dreepy",
                "Budew",
                "Lillie's Determination",
            ],
        },
        "opponent": {
            "active": {
                "name": "Mega Lucario ex",
                "damage": 120,
                "energy": ["fighting", "fighting"],
                "tools": ["Air Balloon"],
            },
            "bench": [
                {"name": "Hariyama", "damage": 90, "energy": [], "tools": []},
                {"name": "Riolu", "damage": 20, "energy": ["fighting"], "tools": []},
                {"name": "Lunatone", "damage": 0, "energy": [], "tools": []},
            ],
            "hand": [],
            "discard": [
                "Fighting Gong",
                "Premium Power Pro",
                "Gravity Mountain",
            ],
        },
    },
    "early_bench_denial_spot": {
        "preset_id": "early_bench_denial_spot",
        "name": "Turn 3 Bench Denial Check (60 HP Basics vs Phantom Dive)",
        "description": "Practice spotting multi-prize bench leaks under Risky Ruins before Dragapult ex starts swinging.",
        "player_deck": "mega_lucario_hariyama_las_vegas",
        "opp_deck": "dragapult_ex_las_vegas",
        "turn_number": 3,
        "active_turn": "you",
        "stadium": "Risky Ruins",
        "your_prizes": 6,
        "opp_prizes": 6,
        "your_fighting_bonus": 0,
        "your_pokemon_ko_last_turn": False,
        "opp_hand_size": 5,
        "you": {
            "active": {
                "name": "Mega Lucario ex",
                "damage": 0,
                "energy": ["fighting"],
                "tools": [],
            },
            "bench": [
                {"name": "Riolu", "damage": 20, "energy": [], "tools": []},
                {"name": "Makuhita", "damage": 20, "energy": [], "tools": []},
                {"name": "Lunatone", "damage": 0, "energy": [], "tools": []},
                {"name": "Solrock", "damage": 0, "energy": [], "tools": []},
            ],
            "hand": [
                "Hariyama",
                "Fighting Energy",
                "Poke Pad",
                "Ultra Ball",
                "Lillie's Determination",
            ],
            "discard": ["Fighting Gong"],
        },
        "opponent": {
            "active": {
                "name": "Budew",
                "damage": 0,
                "energy": [],
                "tools": [],
            },
            "bench": [
                {"name": "Drakloak", "damage": 0, "energy": ["fire"], "tools": []},
                {"name": "Drakloak", "damage": 0, "energy": [], "tools": []},
                {"name": "Munkidori", "damage": 0, "energy": ["dark"], "tools": []},
            ],
            "hand": [],
            "discard": ["Buddy-Buddy Poffin"],
        },
    },
}


def _norm_name(name: str) -> str:
    raw = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode("ascii")
    cleaned = " ".join(raw.strip().lower().split())
    if cleaned.startswith("basic ") and cleaned.endswith(" energy"):
        cleaned = cleaned.removeprefix("basic ").strip()
    return cleaned


def _stage2_deck_card_index() -> dict[str, tuple[str, str, str]]:
    """Map normalized card name -> (display_name, set_code, number) from Stage 2 decks."""
    deck_file = ROOT / "config" / "decks" / "stage2_matchup.json"
    data = json.loads(deck_file.read_text(encoding="utf-8"))
    out: dict[str, tuple[str, str, str]] = {}
    for dk in ("mega_lucario_hariyama_las_vegas", "dragapult_ex_las_vegas"):
        for _qty, name, sc, num in data[dk]["cards"]:
            key = _norm_name(name)
            if key not in out:
                out[key] = (name, sc, str(num))
    return out


def _instantiate_by_name(name: str) -> Any:
    """Instantiate a fresh registered ptcg-engine Card by display name."""
    register_trainer_cards()
    norm = _norm_name(name)

    # Energy shortcuts
    for e_key, e_id in ENERGY_ID_BY_KEY.items():
        if norm in (e_key, f"{e_key} energy", _norm_name(ENERGY_NAME_BY_KEY[e_key])):
            return registry.get(e_id)()

    # Tool / Stadium shortcuts
    if norm in TOOL_ID_BY_NAME:
        return registry.get(TOOL_ID_BY_NAME[norm])()
    if norm in STADIUM_ID_BY_NAME:
        return registry.get(STADIUM_ID_BY_NAME[norm])()

    # Exact lookup from Stage 2 decks via registry
    idx = _stage2_deck_card_index()
    if norm in idx:
        disp_name, sc, num = idx[norm]
        norm_num = num.zfill(3) if num.isdigit() else num
        for cid in (f"{sc}-{norm_num}", f"{sc}-{num}"):
            try:
                return registry.get(cid)()
            except Exception:
                pass
        # Fallback: scan registry by card name
        for cid in list(getattr(registry, "_cards", {}).keys()):
            cls = registry.get(cid)
            try:
                inst = cls()
                if _norm_name(getattr(inst, "name", "")) == norm:
                    return inst
            except Exception:
                continue

    raise ValueError(f"Unknown or unregistered card name: '{name}'")


def _pull_or_create(pool: list[Any], name: str) -> Any:
    norm = _norm_name(name)
    for i, card in enumerate(pool):
        if _norm_name(getattr(card, "name", "")) == norm:
            return pool.pop(i)
    return _instantiate_by_name(name)


def _pull_or_create_energy(pool: list[Any], energy_key: str) -> EnergyCard:
    k = str(energy_key or "").strip().lower()
    if k not in ENERGY_ID_BY_KEY:
        raise ValueError(f"Unknown energy type '{energy_key}'.")
    target_name = ENERGY_NAME_BY_KEY[k]
    card = _pull_or_create(pool, target_name)
    if not isinstance(card, EnergyCard):
        card = registry.get(ENERGY_ID_BY_KEY[k])()
    return card


def _reindex_player(player: Player) -> None:
    zone_map = [
        ("active", CardPosition.ACTIVE),
        ("bench", CardPosition.BENCH),
        ("hand", CardPosition.HAND),
        ("left", CardPosition.LEFT),
        ("discard", CardPosition.DISCARD),
        ("prize", CardPosition.PRIZE),
    ]
    for attr, cpos in zone_map:
        cards = getattr(player, attr)
        for idx, card in enumerate(cards, 1):
            card.cardPosition = cpos
            card.index = idx
            if attr == "active":
                card.position = PokemonPosition.ACTIVE
                for att in getattr(card, "attachment", []):
                    att.cardPosition = CardPosition.ACTIVE_ATTACHMENT
                    att.index = idx
            elif attr == "bench":
                card.position = PokemonPosition.BENCH
                for att in getattr(card, "attachment", []):
                    att.cardPosition = CardPosition.BENCH_ATTACHMENT
                    att.index = idx


def _build_pokemon_slot(
    slot_spec: dict[str, Any],
    pool: list[Any],
    is_active: bool,
    slot_index: int,
    has_gravity_mountain: bool,
) -> PokemonCard:
    name = str(slot_spec.get("name", "")).strip()
    if not name:
        raise ValueError("Pokemon slot is missing 'name'.")
    card = _pull_or_create(pool, name)
    if not isinstance(card, PokemonCard):
        raise ValueError(f"'{name}' is not a Pokemon card.")

    card.position = PokemonPosition.ACTIVE if is_active else PokemonPosition.BENCH
    card.cardPosition = CardPosition.ACTIVE if is_active else CardPosition.BENCH
    card.index = slot_index
    card.energy = []
    card.attachment = []
    card.evolved = []

    if has_gravity_mountain:
        apply_gravity_mountain_to_pokemon(card)

    damage = max(0, int(slot_spec.get("damage", 0)))
    # Round to nearest 10 if non-multiple, clamp so Pokemon is still alive (>= 10 HP)
    max_hp = int(getattr(card, "max_hp", type(card)().hp))
    if damage >= max_hp:
        raise ValueError(f"{card.name} has {damage} damage, which is >= its max HP ({max_hp}).")
    card.hp = max_hp - damage

    # Attach energies
    for e_key in slot_spec.get("energy", []) or []:
        e_card = _pull_or_create_energy(pool, str(e_key))
        card.energy.extend(e_card.provides)
        e_card.cardPosition = CardPosition.ACTIVE_ATTACHMENT if is_active else CardPosition.BENCH_ATTACHMENT
        e_card.index = slot_index
        card.attachment.append(e_card)

    # Attach tools (max 1 per Pokemon)
    tools = list(slot_spec.get("tools", []) or [])
    if len(tools) > 1:
        raise ValueError(f"{card.name} cannot have more than 1 Pokemon Tool attached.")
    for t_name in tools:
        t_clean = str(t_name or "").strip()
        if not t_clean:
            continue
        t_card = _pull_or_create(pool, t_clean)
        if not isinstance(t_card, ToolCard):
            raise ValueError(f"'{t_clean}' is not a Pokemon Tool card.")
        t_card.hasAttached = True
        t_card.attachedTo = [card]
        t_card.cardPosition = CardPosition.ACTIVE_ATTACHMENT if is_active else CardPosition.BENCH_ATTACHMENT
        t_card.index = slot_index
        card.attachment.append(t_card)

    return card


def _resume_game_loop(env: PokemonTCG):
    """Generator matching PokemonTCG._game_loop() starting directly after setup."""
    action = yield env._yield_initial_state()
    while True:
        action = env._validate_action(action)
        env._log_action(action)
        yield from env._execute_action(action)
        obs, reward, done, info = env._prepare_step_result()
        if done:
            env._handle_game_end(info)
        else:
            env.state_checker.check(env.gamestate)
        action = yield (obs, reward, done, info)


def build_custom_env(
    spec: dict[str, Any],
    deck1_lines: list[str],
    deck2_lines: list[str],
    seed: int = 42,
) -> tuple[PokemonTCG, dict[str, Any], bool, dict[str, Any]]:
    """Build and StateChecker-validate a real playable PokemonTCG env from a position spec."""
    register_trainer_cards()

    you_spec = spec.get("you") or {}
    opp_spec = spec.get("opponent") or {}

    if not you_spec.get("active") or not str(you_spec["active"].get("name", "")).strip():
        raise ValueError("Your Active Pokemon is required.")
    if not opp_spec.get("active") or not str(opp_spec["active"].get("name", "")).strip():
        raise ValueError("Opponent Active Pokemon is required.")

    you_bench_specs = list(you_spec.get("bench") or [])
    opp_bench_specs = list(opp_spec.get("bench") or [])
    if len(you_bench_specs) > 5:
        raise ValueError(f"Your Bench cannot exceed 5 Pokemon (got {len(you_bench_specs)}).")
    if len(opp_bench_specs) > 5:
        raise ValueError(f"Opponent Bench cannot exceed 5 Pokemon (got {len(opp_bench_specs)}).")

    your_prizes = int(spec.get("your_prizes", 6))
    opp_prizes = int(spec.get("opp_prizes", 6))
    if not (1 <= your_prizes <= 6):
        raise ValueError(f"Your prizes must be between 1 and 6 (got {your_prizes}).")
    if not (1 <= opp_prizes <= 6):
        raise ValueError(f"Opponent prizes must be between 1 and 6 (got {opp_prizes}).")

    env = PokemonTCG(
        seed=int(seed),
        deck1=list(deck1_lines),
        deck2=list(deck2_lines),
        record_game=False,
        expose_full_state=False,
    )
    deck1_obj = load_deck(list(deck1_lines))
    deck2_obj = load_deck(list(deck2_lines))
    deck1_obj.validate()
    deck2_obj.validate()

    # Create players cleanly, then replace every zone with cards drawn from their real 60-card pools
    p1 = Player(deck1_obj)
    p2 = Player(deck2_obj)
    p1.id = PlayerId.PLAYER1
    p2.id = PlayerId.PLAYER2

    pool1 = list(getattr(deck1_obj, "cards", None) or (list(p1.hand) + list(p1.prize) + list(p1.left) + list(p1.discard)))
    pool2 = list(getattr(deck2_obj, "cards", None) or (list(p2.hand) + list(p2.prize) + list(p2.left) + list(p2.discard)))
    for pl in (p1, p2):
        pl.active = []
        pl.bench = []
        pl.hand = []
        pl.prize = []
        pl.left = []
        pl.discard = []

    state = State(
        p1,
        p2,
        rng=env.rng,
        invalid_action_policy=env.invalid_action_policy,
        expose_full_state=env.expose_full_state,
    )
    env.gamestate = state
    env.winner = None
    env.cur_available_actions = []
    env.recorder = None  # type: ignore
    env.start_stage = False

    # Stadium
    stadium_name = str(spec.get("stadium") or "").strip()
    has_gravity_mountain = _norm_name(stadium_name) == "gravity mountain"
    if stadium_name and _norm_name(stadium_name) != "none":
        stad_card = None
        for pool_ref, owner_id in ((pool1, PlayerId.PLAYER1), (pool2, PlayerId.PLAYER2)):
            for i, c in enumerate(pool_ref):
                if _norm_name(getattr(c, "name", "")) == _norm_name(stadium_name):
                    stad_card = pool_ref.pop(i)
                    stad_card.playedFrom = owner_id
                    break
            if stad_card is not None:
                break
        if stad_card is None:
            stad_card = _instantiate_by_name(stadium_name)
            stad_card.playedFrom = PlayerId.PLAYER1
        if not isinstance(stad_card, StadiumCard):
            raise ValueError(f"'{stadium_name}' is not a Stadium card.")
        stad_card.cardPosition = CardPosition.STADIUM
        state.stadium = [stad_card]
    else:
        state.stadium = []

    # Active & Bench Pokemon
    p1.active = [_build_pokemon_slot(you_spec["active"], pool1, True, 1, has_gravity_mountain)]
    p1.bench = [
        _build_pokemon_slot(b, pool1, False, idx, has_gravity_mountain)
        for idx, b in enumerate(you_bench_specs, 1)
    ]

    p2.active = [_build_pokemon_slot(opp_spec["active"], pool2, True, 1, has_gravity_mountain)]
    p2.bench = [
        _build_pokemon_slot(b, pool2, False, idx, has_gravity_mountain)
        for idx, b in enumerate(opp_bench_specs, 1)
    ]

    # Explicit Hand & Discard
    for cname in you_spec.get("hand") or []:
        if str(cname).strip():
            p1.hand.append(_pull_or_create(pool1, str(cname)))
    for cname in you_spec.get("discard") or []:
        if str(cname).strip():
            p1.discard.append(_pull_or_create(pool1, str(cname)))

    for cname in opp_spec.get("hand") or []:
        if str(cname).strip():
            p2.hand.append(_pull_or_create(pool2, str(cname)))
    for cname in opp_spec.get("discard") or []:
        if str(cname).strip():
            p2.discard.append(_pull_or_create(pool2, str(cname)))

    # Shuffle remaining pools deterministically
    env.rng.shuffle(pool1)
    env.rng.shuffle(pool2)

    # Deal Prizes (1..6)
    for _ in range(your_prizes):
        if not pool1:
            raise ValueError("Not enough cards left in Your deck pool to deal Prizes.")
        p1.prize.append(pool1.pop())
    for _ in range(opp_prizes):
        if not pool2:
            raise ValueError("Not enough cards left in Opponent deck pool to deal Prizes.")
        p2.prize.append(pool2.pop())

    # Top up opponent hand to opp_hand_size if specified
    target_opp_hand = max(0, int(spec.get("opp_hand_size", 5)))
    while len(p2.hand) < target_opp_hand and len(pool2) > 1:
        p2.hand.append(pool2.pop())

    # Put remaining pool into each player's Deck (left)
    p1.left = pool1
    p2.left = pool2

    # Re-index all zones cleanly
    _reindex_player(p1)
    _reindex_player(p2)

    # Turn / per-turn flags
    active_turn = str(spec.get("active_turn", "you")).strip().lower()
    state.turn = PlayerId.PLAYER2 if active_turn == "opponent" else PlayerId.PLAYER1
    state.turn_number = max(2, int(spec.get("turn_number", 4)))
    for pl in (p1, p2):
        pl.firstTurn = False
        pl.supporterPlayedTurn = False
        pl.energyAttachedTurn = False
        pl.stadiumPlayedTurn = False
        pl.retreatedTurn = False
        pl.onceUsedTurn = {}
        pl.fighting_damage_bonus = 0
        pl.hasPokemonDead = False

    p1.fighting_damage_bonus = max(0, int(spec.get("your_fighting_bonus", 0)))
    p1.hasPokemonDead = bool(spec.get("your_pokemon_ko_last_turn", False))

    # Validate against official ptcg-engine StateChecker!
    try:
        env.state_checker.check(state)
    except StateCheckError as exc:
        raise ValueError(f"StateChecker validation failed: {exc}") from exc

    env.reducer = _resume_game_loop(env)
    result = env.reducer.send(None)
    env._remember_available_actions(result)
    obs, _reward, done, info = result
    return env, obs, bool(done), info


def get_editor_catalog() -> dict[str, Any]:
    """Return all Stage 2 Pokemon, Energies, Tools, Stadiums, Cards, and Presets for the UI."""
    register_trainer_cards()
    deck_file = ROOT / "config" / "decks" / "stage2_matchup.json"
    data = json.loads(deck_file.read_text(encoding="utf-8"))

    pokemon_map: dict[str, dict[str, Any]] = {}
    cards_map: dict[str, dict[str, Any]] = {}
    tools_list: list[dict[str, Any]] = []
    stadiums_list: list[dict[str, Any]] = []
    seen_tools: set[str] = set()
    seen_stadiums: set[str] = set()

    for dk in ("mega_lucario_hariyama_las_vegas", "dragapult_ex_las_vegas"):
        for _qty, name, sc, num in data[dk]["cards"]:
            norm = _norm_name(name)
            try:
                inst = _instantiate_by_name(name)
            except Exception:
                continue
            disp_name = getattr(inst, "name", name)
            img = resolve_card_image_url(disp_name, sc, str(num))

            if norm not in cards_map:
                cards_map[norm] = {
                    "name": disp_name,
                    "deck_name": name,
                    "set_code": sc,
                    "number": str(num),
                    "image_url": img,
                    "decks": [dk],
                }
            elif dk not in cards_map[norm]["decks"]:
                cards_map[norm]["decks"].append(dk)

            if isinstance(inst, PokemonCard) and norm not in pokemon_map:
                pokemon_map[norm] = {
                    "name": disp_name,
                    "max_hp": int(getattr(inst, "max_hp", inst.hp)),
                    "stage": getattr(inst.stage, "name", "BASIC"),
                    "prizes": int(getattr(inst, "prize", 1)),
                    "image_url": img,
                }
            elif isinstance(inst, ToolCard) and norm not in seen_tools:
                seen_tools.add(norm)
                tools_list.append({"name": disp_name, "image_url": img})
            elif isinstance(inst, StadiumCard) and norm not in seen_stadiums:
                seen_stadiums.add(norm)
                stadiums_list.append({"name": disp_name, "image_url": img})

    energies = [
        {"key": "fighting", "label": "Fighting", "name": "Fighting Energy"},
        {"key": "fire", "label": "Fire", "name": "Fire Energy"},
        {"key": "psychic", "label": "Psychic", "name": "Psychic Energy"},
        {"key": "dark", "label": "Darkness", "name": "Darkness Energy"},
    ]

    presets_summary = [
        {
            "preset_id": pid,
            "name": p["name"],
            "description": p["description"],
            "spec": copy.deepcopy(p),
        }
        for pid, p in BUILTIN_PRESETS.items()
    ]

    return {
        "pokemon": sorted(pokemon_map.values(), key=lambda x: x["name"]),
        "energies": energies,
        "tools": sorted(tools_list, key=lambda x: x["name"]),
        "stadiums": sorted(stadiums_list, key=lambda x: x["name"]),
        "cards": sorted(cards_map.values(), key=lambda x: x["name"]),
        "presets": presets_summary,
    }
