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

from src.cards.registry_bridge import REPRINT_ALIASES


@dataclass
class DeckEntry:
    qty: int
    name: str
    set_code: str = ""
    number: str = ""
    confirmed: bool = False
    status: str = "PENDING"  # LEGAL | ENGINE_UNVERIFIED | UNVERIFIED | UNRELEASED | ROTATED | BANNED


LINE_RE = re.compile(r"^(\d+)\s+(.+?)(?:\s+([A-Z0-9]{2,5})\s+([0-9A-Za-z]+))?$")


def parse_tcglive_text(text: str) -> list[DeckEntry]:
    entries: list[DeckEntry] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.lower().startswith(("pokémon:", "pokemon:", "trainer:", "energy:", "total cards:")):
            continue
        m = LINE_RE.match(line)
        if not m:
            entries.append(DeckEntry(qty=0, name=line, confirmed=False, status="UNVERIFIED"))
            continue
        qty = int(m.group(1))
        name = m.group(2).strip()
        set_code = (m.group(3) or "").strip()
        number = (m.group(4) or "").strip()
        entries.append(DeckEntry(qty=qty, name=name, set_code=set_code, number=number))
    return entries


def _load_engine_card_names() -> set[str]:
    names: set[str] = set()
    try:
        from ptcg.core.card_registry import CardRegistry

        reg = CardRegistry()
        reg._ensure_loaded()
        for key, card in getattr(reg, "_cards", {}).items():
            names.add(str(key).lower())
            card_name = getattr(card, "name", None)
            if card_name:
                names.add(str(card_name).lower())
    except Exception:
        pass
    for k in REPRINT_ALIASES:
        names.add(k.lower())
    return names


def check_entries_legality(entries: list[DeckEntry], format_path: Path) -> list[DeckEntry]:
    fmt = json.loads(format_path.read_text(encoding="utf-8-sig"))
    legal_marks = set(fmt.get("legal_regulation_marks", []))
    banned = {b.lower() for b in fmt.get("banned_cards", [])}

    unreleased_path = ROOT / "config" / "formats" / "unreleased_flowing_fists.json"
    unreleased_names = set()
    if unreleased_path.exists():
        u_data = json.loads(unreleased_path.read_text(encoding="utf-8-sig"))
        unreleased_names = {c["name"].lower() for c in u_data.get("cards", [])}

    manifest_path = ROOT / "src" / "cards" / "stage2_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    manifest_lower = {k.lower(): v for k, v in manifest.items()}

    engine_names = _load_engine_card_names()

    for e in entries:
        low = e.name.lower()
        normalized_energy = low.replace("basic ", "").replace(" energy", "")

        if low in unreleased_names:
            e.status = "UNRELEASED"
        elif low in banned:
            e.status = "BANNED"
        elif low in manifest_lower:
            rec = manifest_lower[low]
            mark = rec.get("regulation_mark")
            if mark and mark not in legal_marks:
                e.status = "ROTATED"
            elif rec.get("verified_by_unit_test"):
                e.status = "LEGAL"
            else:
                e.status = "ENGINE_UNVERIFIED"
        elif (
            low in engine_names
            or any(low in k for k in engine_names)
            or (low.startswith("basic ") and low.endswith(" energy") and normalized_energy in {"fire", "psychic", "darkness", "fighting", "water", "lightning", "grass", "metal"})
        ):
            e.status = "ENGINE_UNVERIFIED"
        else:
            e.status = "UNVERIFIED"
    return entries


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
