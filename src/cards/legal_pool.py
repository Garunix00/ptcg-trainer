from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

POOL_PATH = ROOT / "data" / "tcgdex_cache" / "legal_pool_hij.json"
MANIFEST_PATH = ROOT / "src" / "cards" / "stage2_manifest.json"


@dataclass(frozen=True)
class PoolCheckResult:
    name: str
    catalog_legal: bool
    reason: str            # "EXACT_MARK" | "REPRINT_SAME_NAME" | "NOT_IN_POOL"
    engine_status: str     # "VERIFIED" | "SPEC_ONLY" | "NOT_IMPLEMENTED"
    legal_printings: list[str]


def load_legal_pool(path: Path = POOL_PATH) -> dict:
    if not path.exists():
        return {"legal_marks": ["H", "I", "J"], "by_id": {}, "legal_names": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def _load_verified_names() -> tuple[set[str], set[str]]:
    verified: set[str] = set()
    spec_only: set[str] = set()

    if MANIFEST_PATH.exists():
        m = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        for name, rec in m.items():
            if rec.get("verified_by_unit_test"):
                verified.add(name.lower())
            else:
                spec_only.add(name.lower())

    try:
        from src.cards.n_zoroark_cards import N_ZOROARK_CARD_SPECS
        for name in N_ZOROARK_CARD_SPECS:
            if name.lower() not in verified:
                spec_only.add(name.lower())
    except Exception:
        pass

    return verified, spec_only


def check_card(name: str, pool: dict | None = None, printing_id: str = "") -> PoolCheckResult:
    pool = pool if pool is not None else load_legal_pool()
    verified, spec_only = _load_verified_names()
    low = name.lower()

    if low in verified:
        eng_status = "VERIFIED"
    elif low in spec_only:
        eng_status = "SPEC_ONLY"
    else:
        eng_status = "NOT_IMPLEMENTED"

    # 1. Exact printing ID check
    by_id = pool.get("by_id", {})
    if printing_id and printing_id in by_id:
        return PoolCheckResult(
            name=name,
            catalog_legal=True,
            reason="EXACT_MARK",
            engine_status=eng_status,
            legal_printings=[printing_id],
        )

    # 2. Same-name reprint check (handles older Ultra Ball, Boss's Orders, Judge, etc.)
    legal_names = pool.get("legal_names", {})
    if low in legal_names:
        return PoolCheckResult(
            name=name,
            catalog_legal=True,
            reason="REPRINT_SAME_NAME",
            engine_status=eng_status,
            legal_printings=legal_names[low],
        )

    return PoolCheckResult(
        name=name,
        catalog_legal=False,
        reason="NOT_IN_POOL",
        engine_status=eng_status,
        legal_printings=[],
    )
