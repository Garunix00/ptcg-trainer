from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
ENGINE_SRC = ROOT / "external" / "ptcg-engine" / "src"
if str(ENGINE_SRC) not in sys.path:
    sys.path.insert(0, str(ENGINE_SRC))

from ptcg.core.card import Card
from ptcg.core.card_registry import CardList, _CardMeta, _normalize_name, registry

_REGISTERED = False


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
    """Register audited bug-fixed overrides and custom H/I/J cards into ptcg-engine."""
    global _REGISTERED
    if _REGISTERED and not force:
        return

    registry._ensure_loaded()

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

    # 1. Override buggy upstream Stage 2 cards
    for cls in (
        TWM200DragapultEXFixed,
        TWM095MunkidoriFixed,
        TEF129DudunsparceFixed,
        TEF128DunsparceFixed,
        SFA092FezandipitiEXFixed,
        SCR133CrispinFixed,
        TWM165UnfairStampFixed,
        TEF144BuddyBuddyPoffinFixed,
    ):
        _register_class(cls)

    # 2. Register confirmed same-text H/I/J printing aliases so decklists load natively
    alias_specs = [
        ("TWM-200", "TWM", "130"),   # Dragapult ex (regular art)
        ("PRE-004", "ASC", "016"),   # Budew
        ("SFA-092", "ASC", "142"),   # Fezandipiti ex
        ("ASC-192", "MEG", "119"),   # Lillie's Determination
    ]
    for base_id, alias_set, alias_num in alias_specs:
        base_cls = registry.get(base_id)
        if base_cls is not None:
            _register_class(_make_printing_alias(base_cls, alias_set, alias_num))

    # Invalidate cached CardList proxy so it sees overrides and aliases
    if hasattr(CardList, "_cached"):
        CardList._cached = None  # type: ignore[attr-defined]

    _REGISTERED = True
