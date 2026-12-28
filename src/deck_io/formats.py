from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
FORMATS_DIR = ROOT / "config" / "formats"

FORMAT_FILES: dict[str, str] = {
    "standard_2026_27": "standard_2026_27.json",
    "forecast_post_h_2027": "forecast_post_h_2027.json",
    "unreleased_flowing_fists": "unreleased_flowing_fists.json",
}


def load_format_meta(format_id: str) -> dict[str, Any]:
    if format_id not in FORMAT_FILES:
        raise ValueError(f"Unknown format_id: {format_id}")
    path = FORMATS_DIR / FORMAT_FILES[format_id]
    data = json.loads(path.read_text(encoding="utf-8"))

    if format_id == "unreleased_flowing_fists":
        return {
            "format_id": format_id,
            "name": f"Standard H-I-J + {data.get('set_name', 'Flowing Fists')} (UNRELEASED)",
            "status": str(data.get("status", "UNRELEASED")),
            "legal_regulation_marks": ["H", "I", "J"],
            "effective_date": str(data.get("projected_legal_date", "TBD")),
            "notes": f"Includes {len(data.get('cards', []))} early-reveal cards from {data.get('set_name', 'Flowing Fists')} (not tournament legal yet).",
            "banned_cards": [],
            "unreleased_cards": data.get("cards", []),
            "path": str(path),
        }

    return {
        "format_id": str(data.get("format_id", format_id)),
        "name": str(data.get("name", format_id)),
        "status": str(data.get("status", "OFFICIAL")),
        "legal_regulation_marks": list(data.get("legal_regulation_marks", ["H", "I", "J"])),
        "effective_date": str(data.get("effective_date", "TBD")),
        "notes": str(data.get("notes", "")),
        "banned_cards": list(data.get("banned_cards", [])),
        "unreleased_cards": [],
        "path": str(path),
    }


def list_formats() -> list[dict[str, Any]]:
    return [load_format_meta(fid) for fid in FORMAT_FILES]


def check_deck_text_for_format(deck_text: str, format_id: str = "standard_2026_27") -> dict[str, Any]:
    """Parse TCG Live text and evaluate legality against the selected format."""
    from src.cards.legal_pool import load_legal_pool
    from src.deck_io.importer import check_entries_legality, parse_tcglive_text

    meta = load_format_meta(format_id)
    std_path = FORMATS_DIR / "standard_2026_27.json"
    fmt_path = FORMATS_DIR / FORMAT_FILES[format_id] if format_id != "unreleased_flowing_fists" else std_path

    entries = check_entries_legality(parse_tcglive_text(deck_text), fmt_path)
    allowed_marks = set(meta["legal_regulation_marks"])
    pool = load_legal_pool()
    by_name_lower = {k.lower(): v for k, v in pool.get("by_name", {}).items()}
    by_id = pool.get("by_id", {})

    rows: list[dict[str, Any]] = []
    total_cards = 0
    playable_lines = 0

    for e in entries:
        total_cards += int(e.qty)
        cat_status = e.catalog_status

        # Enforce format-specific regulation marks (e.g. Post-H Forecast rotates Mark H out)
        if cat_status.startswith("LEGAL") and not cat_status.endswith("(BASIC ENERGY)"):
            pids = by_name_lower.get(e.name.lower(), [])
            marks = set()
            for pid in pids:
                rec = by_id.get(pid)
                if isinstance(rec, dict):
                    m = (
                        rec.get("regulationMark")
                        or rec.get("regulation_mark")
                        or rec.get("mark")
                        or ""
                    )
                    if m:
                        marks.add(str(m).upper())
            if not marks and format_id == "forecast_post_h_2027":
                # Fallback for Mark-H staples when cached pool omits regulationMark
                if e.name.lower() in {"dragapult ex", "dreepy", "drakloak", "budew", "munkidori", "fezandipiti ex"}:
                    marks = {"H"}
            if marks and not (marks & allowed_marks):
                rotated = ",".join(sorted(marks))
                cat_status = f"ROTATED ({rotated})"

        # Under Flowing Fists preview, highlight unreleased overlay cards explicitly
        if format_id == "unreleased_flowing_fists" and cat_status == "UNRELEASED":
            cat_status = "PREVIEW (UNRELEASED)"

        is_playable = cat_status.startswith("LEGAL") and e.engine_status == "ENGINE_VERIFIED"
        if is_playable:
            playable_lines += 1

        rows.append(
            {
                "qty": int(e.qty),
                "name": e.name,
                "set_code": e.set_code,
                "number": e.number,
                "catalog_status": cat_status,
                "engine_status": e.engine_status,
                "is_playable": is_playable,
            }
        )

    return {
        "format": meta,
        "total_cards": total_cards,
        "line_count": len(rows),
        "playable_lines": playable_lines,
        "all_playable": total_cards == 60 and playable_lines == len(rows) and len(rows) > 0,
        "entries": rows,
    }
