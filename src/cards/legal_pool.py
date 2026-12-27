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

# Optional TCG Live set-code -> TCGdex ID prefix hints (extend as you verify sets)
SET_CODE_TO_PREFIX: dict[str, tuple[str, ...]] = {
    "MEE": ("base", "sve"),
}


@dataclass(frozen=True)
class PoolCheckResult:
    name: str
    catalog_legal: bool
    reason: str            # "EXACT_PRINTING" | "REPRINT_SAME_NAME" | "NOT_IN_POOL"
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


def _normalize_num(num: str) -> str:
    return num.lstrip("0") if num.isdigit() else num


def check_card(
    name: str,
    pool: dict | None = None,
    printing_id: str = "",
    set_code: str = "",
    number: str = "",
) -> PoolCheckResult:
    pool = pool if pool is not None else load_legal_pool()
    verified, spec_only = _load_verified_names()
    low = name.lower()

    if low in verified:
        eng_status = "VERIFIED"
    elif low in spec_only:
        eng_status = "SPEC_ONLY"
    else:
        eng_status = "NOT_IMPLEMENTED"

    by_id: dict = pool.get("by_id", {})
    legal_names: dict = pool.get("legal_names", {})
    candidate_ids: list[str] = legal_names.get(low, [])

    # 1. Direct ID match
    if printing_id and printing_id in by_id:
        return PoolCheckResult(
            name=name,
            catalog_legal=True,
            reason="EXACT_PRINTING",
            engine_status=eng_status,
            legal_printings=[printing_id],
        )

    # 2. Exact set/number match against cached H/I/J printings for this card name
    code = set_code.strip().upper()
    norm_num = _normalize_num(number.strip())
    if code and norm_num and candidate_ids:
        prefixes = SET_CODE_TO_PREFIX.get(code, ())
        exact_hits: list[str] = []
        for cid in candidate_ids:
            cid_low = str(cid).lower()
            suffix = cid_low.rsplit("-", 1)[-1] if "-" in cid_low else ""
            num_match = (_normalize_num(suffix) == norm_num)
            prefix_match = (not prefixes) or any(cid_low.startswith(p) for p in prefixes)
            if num_match and prefix_match and prefixes:
                exact_hits.append(cid)
        if exact_hits:
            return PoolCheckResult(
                name=name,
                catalog_legal=True,
                reason="EXACT_PRINTING",
                engine_status=eng_status,
                legal_printings=exact_hits,
            )

    # 3. Same-name reprint match in H/I/J pool
    if candidate_ids:
        return PoolCheckResult(
            name=name,
            catalog_legal=True,
            reason="REPRINT_SAME_NAME",
            engine_status=eng_status,
            legal_printings=candidate_ids,
        )

    return PoolCheckResult(
        name=name,
        catalog_legal=False,
        reason="NOT_IN_POOL",
        engine_status=eng_status,
        legal_printings=[],
    )
