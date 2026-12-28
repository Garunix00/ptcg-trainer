from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from src.cards.legal_pool import check_card, load_legal_pool
from src.cards.registry_bridge import card_exists_in_engine


@dataclass
class DeckEntry:
    qty: int
    name: str
    set_code: str = ""
    number: str = ""
    confirmed: bool = False
    catalog_status: str = "NOT_IN_POOL"
    engine_status: str = "NOT_IMPLEMENTED"
    status: str = "PENDING"

    @property
    def is_playable(self) -> bool:
        return self.catalog_status.startswith("LEGAL") and self.engine_status == "ENGINE_VERIFIED"


LINE_RE = re.compile(r"^(\d+)\s+(.+?)(?:\s+([A-Z0-9]{2,5})\s+([0-9A-Za-z]+))?$")
BASIC_ENERGY_TYPES = {
    "fire",
    "psychic",
    "darkness",
    "fighting",
    "water",
    "lightning",
    "grass",
    "metal",
}


def _is_basic_energy_name(lower_name: str) -> bool:
    cleaned = lower_name.removeprefix("basic ").removesuffix(" energy").strip()
    return lower_name.endswith(" energy") and cleaned in BASIC_ENERGY_TYPES


def parse_tcglive_text(text: str) -> list[DeckEntry]:
    entries: list[DeckEntry] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.lower().startswith(("pok?mon:", "pokemon:", "trainer:", "energy:", "total cards:")):
            continue
        m = LINE_RE.match(line)
        if not m:
            entries.append(
                DeckEntry(
                    qty=0,
                    name=line,
                    confirmed=False,
                    catalog_status="NOT_IN_POOL",
                    engine_status="NOT_IMPLEMENTED",
                    status="UNVERIFIED",
                )
            )
            continue
        qty = int(m.group(1))
        name = m.group(2).strip()
        set_code = (m.group(3) or "").strip()
        number = (m.group(4) or "").strip()
        entries.append(DeckEntry(qty=qty, name=name, set_code=set_code, number=number))
    return entries


def _lookup_pool_category(pool: dict, printing_ids: list[str]) -> str:
    by_id = pool.get("by_id", {})
    for pid in printing_ids:
        rec = by_id.get(pid)
        if isinstance(rec, dict) and rec.get("category"):
            return str(rec["category"]).lower()
    return ""


def check_entries_legality(entries: list[DeckEntry], format_path: Path) -> list[DeckEntry]:
    fmt = json.loads(format_path.read_text(encoding="utf-8"))
    banned = {b.lower() for b in fmt.get("banned_cards", [])}

    unreleased_path = ROOT / "config" / "formats" / "unreleased_flowing_fists.json"
    unreleased_names: set[str] = set()
    if unreleased_path.exists():
        u_data = json.loads(unreleased_path.read_text(encoding="utf-8"))
        unreleased_names = {c["name"].lower() for c in u_data.get("cards", [])}

    pool = load_legal_pool()

    for e in entries:
        low = e.name.lower()
        is_basic_energy = _is_basic_energy_name(low)
        pool_res = check_card(e.name, pool=pool, set_code=e.set_code, number=e.number)
        category = "energy" if is_basic_energy else _lookup_pool_category(pool, pool_res.legal_printings)

        # 1. Catalog Legality
        if low in unreleased_names:
            e.catalog_status = "UNRELEASED"
        elif low in banned:
            e.catalog_status = "BANNED"
        elif is_basic_energy:
            e.catalog_status = "LEGAL (BASIC ENERGY)"
        elif pool_res.catalog_legal:
            if pool_res.reason == "REPRINT_SAME_NAME":
                e.catalog_status = "LEGAL (REPRINT)" if "trainer" in category else "LEGAL (UNMAPPED SET)"
            else:
                e.catalog_status = "LEGAL"
        else:
            e.catalog_status = "NOT_IN_POOL"

        # 2. Truthful Engine Status (exact match only, no substring guessing)
        in_engine = card_exists_in_engine(
            e.name, set_code=e.set_code, number=e.number, category=category
        )
        if pool_res.engine_status == "ENGINE_VERIFIED" and in_engine:
            e.engine_status = "ENGINE_VERIFIED"
        elif in_engine:
            e.engine_status = "ENGINE_UNVERIFIED"
        elif pool_res.engine_status == "SPEC_ONLY":
            e.engine_status = "SPEC_ONLY"
        else:
            e.engine_status = "NOT_IMPLEMENTED"

        # 3. Summary status
        if e.catalog_status in ("UNRELEASED", "BANNED", "NOT_IN_POOL"):
            e.status = e.catalog_status
        elif e.engine_status == "ENGINE_VERIFIED":
            e.status = "LEGAL"
        elif e.engine_status == "ENGINE_UNVERIFIED":
            e.status = "ENGINE_UNVERIFIED"
        else:
            e.status = "UNVERIFIED"

    return entries


def validate_deck_for_play(cards: list[dict]) -> tuple[bool, list[dict], list[str]]:
    """Block unfinished, unverified, unreleased, banned, or non-60-card decks."""
    blocked: list[dict] = []
    errors: list[str] = []

    total_qty = sum(int(c.get("qty", 0)) for c in cards)
    if total_qty != 60:
        errors.append(f"Deck must have exactly 60 cards (currently {total_qty}).")

    for c in cards:
        cat_status = str(c.get("catalog_status", "NOT_IN_POOL"))
        eng_status = str(c.get("engine_status", "NOT_IMPLEMENTED"))
        reasons = []
        if not cat_status.startswith("LEGAL"):
            reasons.append(f"Catalog: {cat_status}")
        if eng_status != "ENGINE_VERIFIED":
            reasons.append(f"Engine: {eng_status}")
        if reasons:
            blocked.append({
                "qty": int(c.get("qty", 0)),
                "name": str(c.get("name", "")),
                "set_code": str(c.get("set_code", "")),
                "number": str(c.get("number", "")),
                "reason": " | ".join(reasons),
            })

    if blocked:
        errors.append(f"{len(blocked)} card line(s) are unverified or illegal and blocked from play.")

    return (len(errors) == 0), blocked, errors


def ocr_image_to_entries(image_path: Path) -> tuple[list[DeckEntry], str]:
    """Best-effort offline OCR using rapidocr_onnxruntime if installed."""
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore

        engine = RapidOCR()
        result, _ = engine(str(image_path))
        if not result:
            return [], "OCR returned no text; verify every card manually."
        lines = [item[1] for item in result if len(item) >= 2]
        raw_text = "\n".join(lines)
        return parse_tcglive_text(raw_text), raw_text
    except Exception as exc:
        return [], f"Offline OCR unavailable ({exc}). Paste TCG Live text and confirm every card."
