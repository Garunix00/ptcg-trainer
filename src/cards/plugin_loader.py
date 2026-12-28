from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
ENGINE_SRC = ROOT / "external" / "ptcg-engine" / "src"
if str(ENGINE_SRC) not in sys.path:
    sys.path.insert(0, str(ENGINE_SRC))

import ptcg.core.reducer as ptcg_reducer
import ptcg.utils.utils as ptcg_utils
from ptcg.core.card import Card, PokemonCard
from ptcg.core.card_registry import CardList, _CardMeta, _normalize_name, registry
from ptcg.core.enums import CardPosition, PokemonPosition

_REGISTERED = False
_HOOKS_INSTALLED = False


def _trigger_bench_entry_stadiums(card: object, state) -> None:
    if not getattr(state, "stadium", None):
        return
    if not isinstance(card, PokemonCard):
        return
    for stadium in list(state.stadium):
        hook = getattr(stadium, "on_pokemon_benched", None)
        if callable(hook):
            hook(card, state)


def _install_engine_hooks() -> None:
    """Install clone-safe runtime hooks (e.g., bench-entry stadiums like Risky Ruins)."""
    global _HOOKS_INSTALLED
    if _HOOKS_INSTALLED:
        return

    orig_play_pokemon = ptcg_reducer.reduce_play_pokemon_action
    orig_move_cards = ptcg_utils.move_cards

    def wrapped_play_pokemon(action, state):
        orig_play_pokemon(action, state)
        if action.position == PokemonPosition.BENCH:
            _trigger_bench_entry_stadiums(action.source, state)

    def wrapped_move_cards(cards, source_pos, target_pos, state):
        orig_move_cards(cards, source_pos, target_pos, state)
        if target_pos[1] == CardPosition.BENCH and source_pos[1] in (
            CardPosition.HAND,
            CardPosition.LEFT,
            CardPosition.DISCARD,
        ):
            moved = cards if isinstance(cards, (list, tuple)) else [cards]
            for card in moved:
                _trigger_bench_entry_stadiums(card, state)

    ptcg_reducer.reduce_play_pokemon_action = wrapped_play_pokemon
    ptcg_utils.move_cards = wrapped_move_cards

    # Propagate hooks to any already-imported ptcg card modules that bound them directly
    for mod_name, mod in list(sys.modules.items()):
        if mod is None:
            continue
        if not (mod_name.startswith("ptcg.") or mod_name.startswith("src.cards.engine_cards.")):
            continue
        if getattr(mod, "reduce_play_pokemon_action", None) is orig_play_pokemon:
            setattr(mod, "reduce_play_pokemon_action", wrapped_play_pokemon)
        if getattr(mod, "move_cards", None) is orig_move_cards:
            setattr(mod, "move_cards", wrapped_move_cards)

    _HOOKS_INSTALLED = True


def _make_printing_alias(base_cls: type[Card], set_code: str, number: str) -> type[Card]:
    padded = number.zfill(3) if number.isdigit() else number.upper()
    alias_id = f"{set_code.upper()}-{padded}"

    class _AliasedCard(base_cls):  # type: ignore[valid-type, misc]
        def __init__(self) -> None:
            super().__init__()
            self.set_name = set_code.upper()
            self.number = padded
            self.id = alias_id

    _AliasedCard.__name__ = f"{set_code.upper()}{padded}_{base_cls.__name__}"
    return _AliasedCard


def _register_class(card_cls: type[Card]) -> None:
    inst = card_cls()
    cid = inst.id
    registry._cards[cid] = card_cls
    registry._meta[cid] = _CardMeta(
        card_id=cid,
        name=inst.name,
        normalized_name=_normalize_name(inst.name),
        set_name=inst.set_name,
        number=inst.number,
        supertype=inst.superType,
        card_type=inst.cardType,
        trainer_type=getattr(inst, "trainerType", None),
        energy_type=getattr(inst, "energyType", None),
    )


def register_trainer_cards(force: bool = False) -> None:
    """Register audited overrides, custom H/I/J cards, and engine hooks into ptcg-engine."""
    global _REGISTERED
    if _REGISTERED and not force:
        return

    registry._ensure_loaded()

    from src.cards.engine_cards.stage2_batch2 import (
        DRI010Shaymin,
        MEG127RiskyRuins,
        POR062MeowthEX,
        POR071CrushingHammer,
        POR076Judge,
        POR081PokePad,
        POR084RosasEncouragement,
    )
    from src.cards.engine_cards.stage2_overrides import (
        SCR133CrispinFixed,
        SFA092FezandipitiEXFixed,
        TEF128DunsparceFixed,
        TEF129DudunsparceFixed,
        TEF144BuddyBuddyPoffinFixed,
        TWM095MunkidoriFixed,
        TWM165UnfairStampFixed,
        TWM200DragapultEXFixed,
    )

    # 1. Register Batch 1 bug-fixed overrides + Batch 2 new cards
    for cls in (
        TWM200DragapultEXFixed,
        TWM095MunkidoriFixed,
        TEF129DudunsparceFixed,
        TEF128DunsparceFixed,
        SFA092FezandipitiEXFixed,
        SCR133CrispinFixed,
        TWM165UnfairStampFixed,
        TEF144BuddyBuddyPoffinFixed,
        POR062MeowthEX,
        DRI010Shaymin,
        POR084RosasEncouragement,
        POR076Judge,
        POR081PokePad,
        POR071CrushingHammer,
        MEG127RiskyRuins,
    ):
        _register_class(cls)

    # 2. Register confirmed same-text H/I/J printing aliases
    alias_specs = [
        ("TWM-200", "TWM", "130"),   # Dragapult ex
        ("PRE-004", "ASC", "016"),   # Budew
        ("SFA-092", "ASC", "142"),   # Fezandipiti ex
        ("ASC-192", "MEG", "119"),   # Lillie's Determination
        ("POR-062", "POR", "121"),   # Meowth ex SIR
        ("DRI-010", "DRI", "185"),   # Shaymin IR
        ("POR-084", "POR", "123"),   # Rosa's Encouragement SIR
        ("POR-076", "SVI", "176"),   # Judge
        ("POR-081", "ASC", "198"),   # Pok? Pad
        ("POR-071", "SVI", "168"),   # Crushing Hammer
    ]
    for base_id, alias_set, alias_num in alias_specs:
        base_cls = registry.get(base_id)
        if base_cls is not None:
            _register_class(_make_printing_alias(base_cls, alias_set, alias_num))

    # 3. Install runtime hooks after all card modules are loaded
    _install_engine_hooks()

    if hasattr(CardList, "_cached"):
        CardList._cached = None  # type: ignore[attr-defined]

    _REGISTERED = True
