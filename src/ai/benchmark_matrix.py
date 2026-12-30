from __future__ import annotations

import csv
import gc
import hashlib
import io
import json
import math
import os
import re
import sys
import time
import traceback
import uuid
from collections import deque
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from ptcg.core.enums import PlayerId
from ptcg.utils.checker import StateCheckError

from src.ai.baseline_agent import BaselineAgent
from src.cards.plugin_loader import register_trainer_cards
from src.engine_adapter.match_adapter import (
    PLAYABLE_DECKS,
    EngineSession,
    load_config_deck_lines,
    resolve_deck_key_from_name,
)

BENCHMARKS_DIR = ROOT / "data" / "benchmarks"
SCHEMA_VERSION = "stage5a.v1"

CORE_FOCUS_DECKS: tuple[str, ...] = (
    "dragapult_ex_las_vegas",
    "n_zoroark_ex",
    "mega_lucario_hariyama_las_vegas",
)

VALID_AI_LEVELS: tuple[str, ...] = ("master", "strong", "basic", "random")
VALID_FOCUS_MODES: tuple[str, ...] = ("full", "core", "custom")


def _validate_move_budget(move_budget: float) -> float:
    if isinstance(move_budget, bool):
        raise BenchmarkValidationError(f"Invalid move_budget {move_budget!r}: must be a finite number.")
    try:
        mb = float(move_budget)
    except (TypeError, ValueError) as exc:
        raise BenchmarkValidationError(f"Invalid move_budget {move_budget!r}: must be a finite number.") from exc
    if not math.isfinite(mb):
        raise BenchmarkValidationError(f"Invalid move_budget {move_budget!r}: must be finite.")
    return max(0.05, min(20.0, mb))


def _build_seat_agent(
    level: str,
    self_deck_lines: list[str],
    opp_deck_lines: list[str],
    seed: int,
    move_budget: float = 0.5,
) -> Any:
    if level == "master":
        from src.ai.master_agent import MasterAgent

        clamped = _validate_move_budget(move_budget)
        return MasterAgent(
            self_deck_lines=self_deck_lines,
            opp_deck_lines=opp_deck_lines,
            seed=seed,
            time_budget_seconds=clamped,
            max_determinizations=3,
        )
    return BaselineAgent(level=level, seed=seed)

MAX_WORKERS = 2
GC_INTERVAL_GAMES = 25
MAX_SAMPLE_GAMES_PER_PAIRING = 20
MAX_ANOMALIES_PER_RUN = 100
MAX_LAST_ACTIONS = 12
MAX_ACTION_LABEL_LEN = 120
MAX_ERROR_MSG_LEN = 300
MAX_TRACEBACK_TAIL_LEN = 1500
MAX_SUMMARY_JSON_BYTES = 10 * 1024 * 1024
HIGH_CAP_WARN_RATE = 0.25

RUN_ID_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]{0,79}\Z")
WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

_WORKER_DECK_CACHE: dict[str, list[str]] = {}


class BenchmarkValidationError(ValueError):
    """Raised for invalid run IDs, bad config arguments, or fingerprint mismatches."""


class BenchmarkCorruptError(ValueError):
    """Raised when a stored benchmark summary/checkpoint is corrupt or exceeds size limits."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _is_reparse_link(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())


def validate_run_id(run_id: str) -> str:
    """Strictly validate a benchmark run_id against traversal, syntax, and Windows reserved names."""
    if not isinstance(run_id, str) or not run_id:
        raise BenchmarkValidationError("run_id must be a non-empty string.")
    if ".." in run_id or "/" in run_id or "\\" in run_id or run_id.endswith("."):
        raise BenchmarkValidationError(f"Invalid run_id {run_id!r}: forbidden path characters.")
    if not RUN_ID_RE.fullmatch(run_id):
        raise BenchmarkValidationError(
            f"Invalid run_id {run_id!r}: must match ^[A-Za-z0-9][A-Za-z0-9._-]{{0,79}}$."
        )
    stem = run_id.split(".", 1)[0].upper()
    if stem in WINDOWS_RESERVED_NAMES:
        raise BenchmarkValidationError(f"Invalid run_id {run_id!r}: Windows reserved device name.")
    return run_id


def resolve_run_dir(
    run_id: str,
    benchmarks_dir: Path | None = None,
    *,
    must_exist: bool = False,
) -> Path:
    """Resolve and validate a run directory under benchmarks_dir without following symlinks/junctions."""
    validated = validate_run_id(run_id)
    base_dir = (benchmarks_dir if benchmarks_dir is not None else BENCHMARKS_DIR).resolve()
    candidate = base_dir / validated
    if _is_reparse_link(candidate):
        raise BenchmarkValidationError(f"Invalid run_id {validated!r}: symlinked directory rejected.")
    resolved = candidate.resolve()
    if not resolved.is_relative_to(base_dir) or resolved == base_dir:
        raise BenchmarkValidationError(f"Invalid run_id {validated!r}: escapes benchmarks directory.")
    if must_exist and not resolved.is_dir():
        raise FileNotFoundError(f"Benchmark run {validated!r} not found.")
    return resolved


def _atomic_write_text(path: Path, text: str) -> None:
    """Atomically write UTF-8 text using temp file + fsync + os.replace with Windows retry."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        last_err: PermissionError | None = None
        for attempt in range(6):
            try:
                os.replace(tmp_path, path)
                last_err = None
                break
            except PermissionError as exc:
                last_err = exc
                time.sleep(0.02 * (attempt + 1))
        if last_err is not None:
            raise last_err
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    _atomic_write_text(path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


def _csv_safe(value: Any) -> str:
    """Defuse spreadsheet formula injection by prefixing risky leading characters with apostrophe."""
    text = "" if value is None else str(value)
    if text and (
        text.startswith(CSV_FORMULA_PREFIXES)
        or text.startswith("\n")
        or text.lstrip(" \t\r\n").startswith(("=", "+", "-", "@"))
    ):
        return f"'{text}"
    return text


def canonical_pair_key(
    deck_a: str,
    deck_b: str,
    *,
    asymmetric: bool = False,
) -> tuple[str, str, str]:
    """Return ordered (deck_a, deck_b, 'deck_a__vs__deck_b'), sorted only when symmetric."""
    if asymmetric:
        return deck_a, deck_b, f"{deck_a}__vs__{deck_b}"
    a, b = sorted((deck_a, deck_b))
    return a, b, f"{a}__vs__{b}"


def build_pairings(
    focus: str = "full",
    decks: list[str] | None = None,
    opponents: list[str] | None = None,
    *,
    asymmetric: bool = False,
) -> list[tuple[str, str, str]]:
    """Build deterministic pairings; preserve ordered deck_a->deck_b when asymmetric=True."""
    if focus not in VALID_FOCUS_MODES:
        raise BenchmarkValidationError(
            f"Invalid focus {focus!r}: must be one of {', '.join(VALID_FOCUS_MODES)}."
        )

    all_keys = list(PLAYABLE_DECKS.keys())
    seen: set[str] = set()
    pairs: list[tuple[str, str, str]] = []

    def _add(k1: str, k2: str) -> None:
        a, b, pk = canonical_pair_key(k1, k2, asymmetric=asymmetric)
        if pk not in seen:
            seen.add(pk)
            pairs.append((a, b, pk))

    if focus == "full":
        if asymmetric:
            for k1 in all_keys:
                for k2 in all_keys:
                    _add(k1, k2)
        else:
            for idx, k1 in enumerate(all_keys):
                for k2 in all_keys[idx:]:
                    _add(k1, k2)
    elif focus == "core":
        for k1 in CORE_FOCUS_DECKS:
            for k2 in all_keys:
                _add(k1, k2)
    else:
        if not decks:
            raise BenchmarkValidationError("Custom focus requires at least one deck in --decks.")
        try:
            resolved_decks = [resolve_deck_key_from_name(d, fallback=None) for d in decks]
            opp_inputs = opponents if opponents else decks
            resolved_opps = [resolve_deck_key_from_name(o, fallback=None) for o in opp_inputs]
        except ValueError as exc:
            raise BenchmarkValidationError(str(exc)) from exc
        for k1 in resolved_decks:
            for k2 in resolved_opps:
                _add(k1, k2)

    pairs.sort(key=lambda item: item[2])
    return pairs


def derive_game_seed(
    base_seed: int,
    deck_a: str,
    deck_b: str,
    game_index: int,
    *,
    asymmetric: bool = False,
) -> int:
    """Derive a deterministic 32-bit unsigned seed via BLAKE2b over pair key and game_index."""
    a, b, _ = canonical_pair_key(deck_a, deck_b, asymmetric=asymmetric)
    payload = f"{int(base_seed)}|{a}|{b}|{int(game_index)}".encode("utf-8")
    digest = hashlib.blake2b(payload, digest_size=4).digest()
    return int.from_bytes(digest, "big", signed=False)


def compute_config_fingerprint(
    *,
    ai_level: str,
    base_seed: int,
    max_steps: int,
    schema_version: str = SCHEMA_VERSION,
    opp_ai_level: str | None = None,
    move_budget: float = 0.5,
) -> str:
    """Compute a deterministic fingerprint verified across --resume runs."""
    clamped_budget = _validate_move_budget(move_budget)
    payload: dict[str, Any] = {
        "ai_level": str(ai_level),
        "base_seed": int(base_seed),
        "max_steps": int(max_steps),
        "schema_version": str(schema_version),
    }
    if opp_ai_level is not None and str(opp_ai_level) != str(ai_level):
        payload["opp_ai_level"] = str(opp_ai_level)
    if abs(clamped_budget - 0.5) > 1e-9 and ("master" in (ai_level, opp_ai_level)):
        payload["move_budget"] = round(clamped_budget, 4)
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _get_deck_lines(deck_key: str, cache: dict[str, list[str]] | None = None) -> list[str]:
    if cache is not None and deck_key in cache:
        return cache[deck_key]
    lines, _counts = load_config_deck_lines(deck_key)
    if cache is not None:
        cache[deck_key] = lines
    return lines


def play_single_game(
    deck_a: str,
    deck_b: str,
    game_index: int,
    *,
    base_seed: int = 2028,
    ai_level: str = "strong",
    opp_ai_level: str | None = None,
    move_budget: float = 0.5,
    max_steps: int = 1200,
    explicit_seed: int | None = None,
    force_seat_order: tuple[str, str] | None = None,
    p1_ai: str | None = None,
    p2_ai: str | None = None,
    deck_lines_cache: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """Play a single masked-observation game through EngineSession(..., mode='regular')."""
    if ai_level not in VALID_AI_LEVELS:
        raise BenchmarkValidationError(
            f"Invalid ai_level {ai_level!r}: must be one of {', '.join(VALID_AI_LEVELS)}."
        )
    effective_opp = ai_level if opp_ai_level is None else str(opp_ai_level)
    if effective_opp not in VALID_AI_LEVELS:
        raise BenchmarkValidationError(
            f"Invalid opp_ai_level {effective_opp!r}: must be one of {', '.join(VALID_AI_LEVELS)}."
        )
    if max_steps < 1:
        raise BenchmarkValidationError("max_steps must be >= 1.")
    clamped_budget = _validate_move_budget(move_budget)

    asymmetric = effective_opp != ai_level
    a_canon, b_canon, pair_key = canonical_pair_key(deck_a, deck_b, asymmetric=asymmetric)
    if force_seat_order is not None:
        seat_p1, seat_p2 = force_seat_order
        swapped = seat_p1 != a_canon
        eff_p1_ai = ai_level if p1_ai is None else str(p1_ai)
        eff_p2_ai = effective_opp if p2_ai is None else str(p2_ai)
    else:
        swapped = (int(game_index) % 2) == 1
        seat_p1, seat_p2 = (b_canon, a_canon) if swapped else (a_canon, b_canon)
        eff_p1_ai = effective_opp if swapped else ai_level
        eff_p2_ai = ai_level if swapped else effective_opp

    if eff_p1_ai not in VALID_AI_LEVELS:
        raise BenchmarkValidationError(f"Invalid p1_ai {eff_p1_ai!r}: must be one of {', '.join(VALID_AI_LEVELS)}.")
    if eff_p2_ai not in VALID_AI_LEVELS:
        raise BenchmarkValidationError(f"Invalid p2_ai {eff_p2_ai!r}: must be one of {', '.join(VALID_AI_LEVELS)}.")

    seed = (
        int(explicit_seed)
        if explicit_seed is not None
        else derive_game_seed(base_seed, a_canon, b_canon, game_index, asymmetric=asymmetric)
    )

    d1_lines = _get_deck_lines(seat_p1, deck_lines_cache)
    d2_lines = _get_deck_lines(seat_p2, deck_lines_cache)

    a1 = _build_seat_agent(eff_p1_ai, d1_lines, d2_lines, (seed * 3 + 1) & 0xFFFFFFFF, clamped_budget)
    a2 = _build_seat_agent(eff_p2_ai, d2_lines, d1_lines, (seed * 3 + 2) & 0xFFFFFFFF, clamped_budget)

    last_actions: deque[str] = deque(maxlen=MAX_LAST_ACTIONS)
    steps = 0
    turns = 0
    outcome = "crash"
    winner_deck: str | None = None
    seat_winner: str | None = None
    crash_kind: str | None = None
    error_message: str | None = None
    traceback_tail: str | None = None

    t0 = time.perf_counter()
    session: EngineSession | None = None
    try:
        session = EngineSession(
            d1_lines,
            d2_lines,
            seed=seed,
            mode="regular",
            deck1_name=seat_p1,
            deck2_name=seat_p2,
        )
        if "full_state" in session.last_info:
            raise RuntimeError("Masked observation invariant violated: full_state leaked")

        empty_actions_hit = False
        while not session.done and steps < max_steps:
            avail = session.available_actions
            if not avail:
                outcome = "crash"
                crash_kind = "empty_actions"
                error_message = "No legal available actions while game is not done."
                traceback_tail = ""
                empty_actions_hit = True
                break

            actor = session.acting_player
            obs = session.observe(actor)
            agent = a1 if actor == PlayerId.PLAYER1 else a2
            idx = agent.select_action_index(obs, session.last_info)

            actor_tag = "P1" if actor == PlayerId.PLAYER1 else "P2"
            try:
                action_desc = session.describe_action(avail[idx])
            except Exception:
                action_desc = f"action_index={idx}"
            last_actions.append(f"[{actor_tag}] {action_desc}"[:MAX_ACTION_LABEL_LEN])

            _obs, _done, info = session.step_index(idx, elapsed_seconds=0)
            if "full_state" in info:
                raise RuntimeError("Masked observation invariant violated: full_state leaked")
            steps += 1

        if not empty_actions_hit:
            if session.done:
                if session.winner == PlayerId.PLAYER1:
                    seat_winner = "p1"
                    winner_deck = seat_p1
                    outcome = "b_win" if swapped else "a_win"
                elif session.winner == PlayerId.PLAYER2:
                    seat_winner = "p2"
                    winner_deck = seat_p2
                    outcome = "a_win" if swapped else "b_win"
                else:
                    outcome = "engine_draw"
            else:
                outcome = "step_cap"
    except StateCheckError as exc:
        outcome = "crash"
        crash_kind = "state_check"
        error_message = str(exc)[:MAX_ERROR_MSG_LEN]
        traceback_tail = traceback.format_exc()[-MAX_TRACEBACK_TAIL_LEN:]
    except Exception as exc:
        outcome = "crash"
        crash_kind = "runtime_exception"
        error_message = f"{type(exc).__name__}: {exc}"[:MAX_ERROR_MSG_LEN]
        traceback_tail = traceback.format_exc()[-MAX_TRACEBACK_TAIL_LEN:]
    finally:
        if session is not None:
            env = getattr(session, "env", None)
            gs = getattr(env, "gamestate", None) if env is not None else None
            turns = int(getattr(gs, "turn_number", 0) or 0)
            reducer = getattr(env, "reducer", None) if env is not None else None
            if reducer is not None and hasattr(reducer, "close"):
                try:
                    reducer.close()
                except Exception:
                    pass

    elapsed = time.perf_counter() - t0
    return {
        "pair_key": pair_key,
        "deck_a": a_canon,
        "deck_b": b_canon,
        "game_index": int(game_index),
        "seed": seed,
        "seat_p1": seat_p1,
        "seat_p2": seat_p2,
        "swapped": swapped,
        "p1_ai": eff_p1_ai,
        "p2_ai": eff_p2_ai,
        "ai_level": ai_level,
        "opp_ai_level": effective_opp,
        "move_budget": clamped_budget,
        "outcome": outcome,
        "winner_deck": winner_deck,
        "seat_winner": seat_winner,
        "steps": steps,
        "turns": turns,
        "elapsed_seconds": round(elapsed, 4),
        "crash_kind": crash_kind,
        "error_message": error_message,
        "traceback_tail": traceback_tail,
        "last_actions": list(last_actions),
    }


def _worker_init() -> None:
    """ProcessPoolExecutor worker initializer: register custom cards once per process."""
    global _WORKER_DECK_CACHE
    _WORKER_DECK_CACHE = {}
    register_trainer_cards()


def _run_pairing_worker(task: dict[str, Any]) -> dict[str, Any]:
    """Run games [start_index, target_games) for one canonical pairing."""
    deck_a = str(task["deck_a"])
    deck_b = str(task["deck_b"])
    pair_key = str(task["pair_key"])
    start_index = int(task["start_index"])
    target_games = int(task["target_games"])
    base_seed = int(task["base_seed"])
    ai_level = str(task["ai_level"])
    opp_ai_level = task.get("opp_ai_level")
    move_budget = float(task.get("move_budget", 0.5))
    max_steps = int(task["max_steps"])

    results: list[dict[str, Any]] = []
    for offset, game_index in enumerate(range(start_index, target_games), start=1):
        res = play_single_game(
            deck_a,
            deck_b,
            game_index,
            base_seed=base_seed,
            ai_level=ai_level,
            opp_ai_level=opp_ai_level,
            move_budget=move_budget,
            max_steps=max_steps,
            deck_lines_cache=_WORKER_DECK_CACHE,
        )
        results.append(res)
        if offset % GC_INTERVAL_GAMES == 0:
            gc.collect()
    gc.collect()

    return {
        "pair_key": pair_key,
        "deck_a": deck_a,
        "deck_b": deck_b,
        "games": results,
    }


def _empty_pairing_record(
    deck_a: str,
    deck_b: str,
    pair_key: str,
    *,
    asymmetric: bool = False,
) -> dict[str, Any]:
    return {
        "pair_key": pair_key,
        "deck_a": deck_a,
        "deck_b": deck_b,
        "is_mirror": False if asymmetric else (deck_a == deck_b),
        "games": 0,
        "a_wins": 0,
        "b_wins": 0,
        "seat1_wins": 0,
        "seat2_wins": 0,
        "engine_draws": 0,
        "step_caps": 0,
        "crashes": 0,
        "crash_breakdown": {
            "state_check": 0,
            "empty_actions": 0,
            "runtime_exception": 0,
        },
        "decided_games": 0,
        "a_decided_win_rate": None,
        "a_overall_win_rate": None,
        "total_steps": 0,
        "total_turns": 0,
        "avg_steps": 0.0,
        "avg_turns": 0.0,
        "elapsed_seconds": 0.0,
        "sample_games": [],
        "anomalies": [],
    }


def _merge_games_into_pairing(record: dict[str, Any], games: list[dict[str, Any]]) -> None:
    """Merge game results in ascending game_index order and recompute pairing aggregates."""
    sorted_games = sorted(games, key=lambda g: int(g["game_index"]))
    for g in sorted_games:
        record["games"] += 1
        outcome = g["outcome"]
        if outcome == "a_win":
            record["a_wins"] += 1
        elif outcome == "b_win":
            record["b_wins"] += 1
        elif outcome == "engine_draw":
            record["engine_draws"] += 1
        elif outcome == "step_cap":
            record["step_caps"] += 1
        elif outcome == "crash":
            record["crashes"] += 1
            ck = g.get("crash_kind") or "runtime_exception"
            if ck not in record["crash_breakdown"]:
                ck = "runtime_exception"
            record["crash_breakdown"][ck] += 1

        if g.get("seat_winner") == "p1":
            record["seat1_wins"] += 1
        elif g.get("seat_winner") == "p2":
            record["seat2_wins"] += 1

        record["total_steps"] += int(g.get("steps", 0))
        record["total_turns"] += int(g.get("turns", 0))
        record["elapsed_seconds"] = round(
            float(record["elapsed_seconds"]) + float(g.get("elapsed_seconds", 0.0)), 4
        )

        if len(record["sample_games"]) < MAX_SAMPLE_GAMES_PER_PAIRING:
            record["sample_games"].append(
                {
                    "game_index": int(g["game_index"]),
                    "seed": int(g["seed"]),
                    "seat_p1": g["seat_p1"],
                    "seat_p2": g["seat_p2"],
                    "swapped": bool(g.get("swapped", False)),
                    "p1_ai": g.get("p1_ai"),
                    "p2_ai": g.get("p2_ai"),
                    "ai_level": g.get("ai_level"),
                    "opp_ai_level": g.get("opp_ai_level"),
                    "move_budget": g.get("move_budget"),
                    "outcome": outcome,
                    "winner_deck": g.get("winner_deck"),
                    "seat_winner": g.get("seat_winner"),
                    "steps": int(g.get("steps", 0)),
                    "turns": int(g.get("turns", 0)),
                }
            )

        if outcome in ("step_cap", "crash") and len(record["anomalies"]) < MAX_ANOMALIES_PER_RUN:
            record["anomalies"].append(
                {
                    "pair_key": record["pair_key"],
                    "deck_a": record["deck_a"],
                    "deck_b": record["deck_b"],
                    "game_index": int(g["game_index"]),
                    "seed": int(g["seed"]),
                    "seat_p1": g["seat_p1"],
                    "seat_p2": g["seat_p2"],
                    "swapped": bool(g.get("swapped", False)),
                    "p1_ai": g.get("p1_ai"),
                    "p2_ai": g.get("p2_ai"),
                    "ai_level": g.get("ai_level"),
                    "opp_ai_level": g.get("opp_ai_level"),
                    "move_budget": g.get("move_budget"),
                    "kind": outcome,
                    "crash_kind": g.get("crash_kind"),
                    "steps": int(g.get("steps", 0)),
                    "turns": int(g.get("turns", 0)),
                    "error_message": (g.get("error_message") or "")[:MAX_ERROR_MSG_LEN] or None,
                    "traceback_tail": (g.get("traceback_tail") or "")[-MAX_TRACEBACK_TAIL_LEN:] or None,
                    "last_actions": list(g.get("last_actions") or [])[-MAX_LAST_ACTIONS:],
                }
            )

    decided = int(record["a_wins"]) + int(record["b_wins"])
    record["decided_games"] = decided
    if record["is_mirror"]:
        record["a_decided_win_rate"] = None
        record["a_overall_win_rate"] = None
    else:
        record["a_decided_win_rate"] = round(record["a_wins"] / decided, 6) if decided > 0 else None
        record["a_overall_win_rate"] = (
            round(record["a_wins"] / record["games"], 6) if record["games"] > 0 else None
        )
    record["avg_steps"] = (
        round(record["total_steps"] / record["games"], 2) if record["games"] > 0 else 0.0
    )
    record["avg_turns"] = (
        round(record["total_turns"] / record["games"], 2) if record["games"] > 0 else 0.0
    )


def get_oriented_cell(
    pairings_map: dict[str, dict[str, Any]],
    row_deck: str,
    col_deck: str,
    *,
    asymmetric: bool = False,
) -> dict[str, Any] | None:
    """Return the oriented matchup cell from row_deck's perspective against col_deck."""
    a, b, pk = canonical_pair_key(row_deck, col_deck, asymmetric=asymmetric)
    rec = pairings_map.get(pk)
    if rec is None:
        return None
    games = int(rec["games"])
    engine_draws = int(rec["engine_draws"])
    step_caps = int(rec["step_caps"])
    crashes = int(rec["crashes"])
    seat1_wins = int(rec["seat1_wins"])
    seat2_wins = int(rec["seat2_wins"])

    if row_deck == col_deck and not asymmetric:
        return {
            "row_deck": row_deck,
            "col_deck": col_deck,
            "pair_key": pk,
            "is_mirror": True,
            "games": games,
            "wins": None,
            "losses": None,
            "decided_games": int(rec["decided_games"]),
            "decided_win_rate": None,
            "overall_win_rate": None,
            "seat1_wins": seat1_wins,
            "seat2_wins": seat2_wins,
            "engine_draws": engine_draws,
            "step_caps": step_caps,
            "crashes": crashes,
            "avg_steps": rec["avg_steps"],
            "avg_turns": rec["avg_turns"],
        }

    if row_deck == a:
        wins = int(rec["a_wins"])
        losses = int(rec["b_wins"])
    else:
        wins = int(rec["b_wins"])
        losses = int(rec["a_wins"])
    decided = wins + losses
    return {
        "row_deck": row_deck,
        "col_deck": col_deck,
        "pair_key": pk,
        "is_mirror": False,
        "games": games,
        "wins": wins,
        "losses": losses,
        "decided_games": decided,
        "decided_win_rate": round(wins / decided, 6) if decided > 0 else None,
        "overall_win_rate": round(wins / games, 6) if games > 0 else None,
        "seat1_wins": seat1_wins,
        "seat2_wins": seat2_wins,
        "engine_draws": engine_draws,
        "step_caps": step_caps,
        "crashes": crashes,
        "avg_steps": rec["avg_steps"],
        "avg_turns": rec["avg_turns"],
    }


def _collect_sorted_anomalies(
    pairings_map: dict[str, dict[str, Any]],
    planned_pair_keys: list[str],
) -> tuple[list[dict[str, Any]], bool]:
    """Deterministically collect anomalies in canonical (pairing_idx, game_index) order."""
    ordered_keys = list(planned_pair_keys)
    extra_keys = sorted(k for k in pairings_map.keys() if k not in set(ordered_keys))
    ordered_keys.extend(extra_keys)

    collected: list[dict[str, Any]] = []
    total_anomalies = 0
    for pk in ordered_keys:
        rec = pairings_map.get(pk)
        if not rec:
            continue
        total_anomalies += int(rec["step_caps"]) + int(rec["crashes"])
        for anom in sorted(rec.get("anomalies") or [], key=lambda a: int(a["game_index"])):
            if len(collected) < MAX_ANOMALIES_PER_RUN:
                collected.append(anom)
    return collected, total_anomalies > len(collected)


def build_summary_payload(
    *,
    run_id: str,
    created_at: str,
    updated_at: str,
    status: str,
    config: dict[str, Any],
    config_fingerprint: str,
    planned_pair_keys: list[str],
    pairings_map: dict[str, dict[str, Any]],
    wall_elapsed_seconds: float,
) -> dict[str, Any]:
    """Build the complete summary.json payload with symmetric matrix, leaderboard, and Core-3 spotlight."""
    all_deck_keys = list(PLAYABLE_DECKS.keys())
    present_decks_set: set[str] = set()
    for rec in pairings_map.values():
        present_decks_set.add(rec["deck_a"])
        present_decks_set.add(rec["deck_b"])
    ordered_decks = [k for k in all_deck_keys if k in present_decks_set]
    if not ordered_decks:
        ordered_decks = list(all_deck_keys)

    # Totals across all canonical pairings (uncapped counts)
    total_games = 0
    total_decided = 0
    total_draws = 0
    total_caps = 0
    total_crashes = 0
    total_crash_breakdown = {"state_check": 0, "empty_actions": 0, "runtime_exception": 0}
    total_steps = 0
    total_turns = 0

    for pk in planned_pair_keys:
        rec = pairings_map.get(pk)
        if not rec:
            continue
        total_games += int(rec["games"])
        total_decided += int(rec["decided_games"])
        total_draws += int(rec["engine_draws"])
        total_caps += int(rec["step_caps"])
        total_crashes += int(rec["crashes"])
        for ck in total_crash_breakdown:
            total_crash_breakdown[ck] += int(rec["crash_breakdown"].get(ck, 0))
        total_steps += int(rec["total_steps"])
        total_turns += int(rec["total_turns"])

    anomalies, anomalies_truncated = _collect_sorted_anomalies(pairings_map, planned_pair_keys)

    opp_ai_cfg = str(config.get("opp_ai_level") or config.get("ai_level") or "strong")
    asymmetric = opp_ai_cfg != str(config.get("ai_level") or "strong")

    # Symmetric (or ordered asymmetric) oriented matrix
    matrix: dict[str, dict[str, dict[str, Any] | None]] = {}
    for row_k in ordered_decks:
        row_dict: dict[str, dict[str, Any] | None] = {}
        for col_k in ordered_decks:
            row_dict[col_k] = get_oriented_cell(pairings_map, row_k, col_k, asymmetric=asymmetric)
        matrix[row_k] = row_dict

    # Leaderboard excluding mirrors (unless asymmetric tier duel)
    leaderboard: list[dict[str, Any]] = []
    for dk in ordered_decks:
        wins = 0
        losses = 0
        draws = 0
        caps = 0
        crashes = 0
        games = 0
        opps_played = 0
        fav = 0
        even = 0
        unfav = 0
        for opp_k in ordered_decks:
            if opp_k == dk and not asymmetric:
                continue
            cell = matrix[dk].get(opp_k)
            if not cell or cell["games"] == 0:
                continue
            opps_played += 1
            wins += int(cell["wins"] or 0)
            losses += int(cell["losses"] or 0)
            draws += int(cell["engine_draws"])
            caps += int(cell["step_caps"])
            crashes += int(cell["crashes"])
            games += int(cell["games"])
            wr = cell["decided_win_rate"]
            if wr is not None:
                if wr >= 0.55:
                    fav += 1
                elif wr <= 0.45:
                    unfav += 1
                else:
                    even += 1
        decided = wins + losses
        meta = PLAYABLE_DECKS[dk]
        leaderboard.append(
            {
                "deck_key": dk,
                "label": meta["label"],
                "short": meta["short"],
                "is_core": dk in CORE_FOCUS_DECKS,
                "opponents_played": opps_played,
                "games": games,
                "decided_games": decided,
                "wins": wins,
                "losses": losses,
                "engine_draws": draws,
                "step_caps": caps,
                "crashes": crashes,
                "decided_win_rate": round(wins / decided, 6) if decided > 0 else None,
                "overall_win_rate": round(wins / games, 6) if games > 0 else None,
                "favorable_matchups": fav,
                "even_matchups": even,
                "unfavorable_matchups": unfav,
            }
        )

    leaderboard.sort(
        key=lambda row: (
            row["decided_win_rate"] is None,
            -(row["decided_win_rate"] if row["decided_win_rate"] is not None else -1.0),
            -row["wins"],
            row["deck_key"],
        )
    )

    # Core-3 Worlds Prep Spotlight
    lb_by_key = {row["deck_key"]: row for row in leaderboard}
    core_spotlight: list[dict[str, Any]] = []
    for ck in CORE_FOCUS_DECKS:
        meta = PLAYABLE_DECKS[ck]
        matchups_list: list[dict[str, Any]] = []
        for opp_k in all_deck_keys:
            cell = get_oriented_cell(pairings_map, ck, opp_k, asymmetric=asymmetric)
            if cell is None:
                continue
            if cell["is_mirror"]:
                continue
            if cell["decided_win_rate"] is not None:
                matchups_list.append(
                    {
                        "opponent": opp_k,
                        "opponent_short": PLAYABLE_DECKS[opp_k]["short"],
                        "wins": cell["wins"],
                        "losses": cell["losses"],
                        "games": cell["games"],
                        "decided_win_rate": cell["decided_win_rate"],
                        "overall_win_rate": cell["overall_win_rate"],
                    }
                )
        best_3 = sorted(
            matchups_list,
            key=lambda m: (-m["decided_win_rate"], -m["wins"], m["opponent"]),
        )[:3]
        worst_3 = sorted(
            matchups_list,
            key=lambda m: (m["decided_win_rate"], m["wins"], m["opponent"]),
        )[:3]
        lb_row = lb_by_key.get(ck)
        core_spotlight.append(
            {
                "deck_key": ck,
                "label": meta["label"],
                "short": meta["short"],
                "decided_win_rate": lb_row["decided_win_rate"] if lb_row else None,
                "overall_win_rate": lb_row["overall_win_rate"] if lb_row else None,
                "wins": lb_row["wins"] if lb_row else 0,
                "losses": lb_row["losses"] if lb_row else 0,
                "games": lb_row["games"] if lb_row else 0,
                "best_matchups": best_3,
                "worst_matchups": worst_3,
            }
        )

    # High-cap pairings (>25% step cap rate)
    high_cap_pairings: list[dict[str, Any]] = []
    for pk in planned_pair_keys:
        rec = pairings_map.get(pk)
        if not rec or rec["games"] <= 0:
            continue
        cap_rate = rec["step_caps"] / rec["games"]
        if cap_rate > HIGH_CAP_WARN_RATE:
            high_cap_pairings.append(
                {
                    "pair_key": pk,
                    "deck_a": rec["deck_a"],
                    "deck_b": rec["deck_b"],
                    "games": rec["games"],
                    "step_caps": rec["step_caps"],
                    "step_cap_rate": round(cap_rate, 4),
                }
            )
    high_cap_pairings.sort(key=lambda r: (-r["step_cap_rate"], r["pair_key"]))

    # Public pairings map (strip internal per-pairing anomaly copy to avoid bloating summary.json)
    public_pairings: dict[str, dict[str, Any]] = {}
    for pk in sorted(pairings_map.keys()):
        rec = dict(pairings_map[pk])
        rec.pop("anomalies", None)
        public_pairings[pk] = rec

    decks_meta = [
        {
            "key": k,
            "label": PLAYABLE_DECKS[k]["label"],
            "short": PLAYABLE_DECKS[k]["short"],
            "is_core": k in CORE_FOCUS_DECKS,
        }
        for k in ordered_decks
    ]

    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "created_at": created_at,
        "updated_at": updated_at,
        "status": status,
        "config": config,
        "config_fingerprint": config_fingerprint,
        "core_focus_decks": list(CORE_FOCUS_DECKS),
        "decks": decks_meta,
        "totals": {
            "planned_pairings": len(planned_pair_keys),
            "completed_pairings": sum(
                1 for pk in planned_pair_keys if pk in pairings_map and pairings_map[pk]["games"] >= config["games_per_pairing"]
            ),
            "games": total_games,
            "decided_games": total_decided,
            "engine_draws": total_draws,
            "step_caps": total_caps,
            "crashes": total_crashes,
            "crash_breakdown": total_crash_breakdown,
            "anomalies_recorded": len(anomalies),
            "anomalies_truncated": anomalies_truncated,
            "avg_steps": round(total_steps / total_games, 2) if total_games > 0 else 0.0,
            "avg_turns": round(total_turns / total_games, 2) if total_games > 0 else 0.0,
            "wall_elapsed_seconds": round(float(wall_elapsed_seconds), 3),
        },
        "leaderboard": leaderboard,
        "core_spotlight": core_spotlight,
        "high_cap_pairings": high_cap_pairings,
        "matrix": matrix,
        "pairings": public_pairings,
        "anomalies": anomalies,
    }


def _fmt_pct(rate: float | None, *, na_label: str = "N/A") -> str:
    if rate is None:
        return na_label
    return f"{rate * 100.0:.1f}%"


def render_matrix_csv(summary: dict[str, Any]) -> str:
    """Render the symmetric matchup matrix CSV with MIRROR diagonal, N/A for 0 decided, and formula safety."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    decks = [d["key"] for d in summary["decks"]]
    matrix = summary["matrix"]

    header = [_csv_safe("deck_key")] + [_csv_safe(k) for k in decks]
    writer.writerow(header)
    for row_k in decks:
        row_vals = [_csv_safe(row_k)]
        for col_k in decks:
            cell = (matrix.get(row_k) or {}).get(col_k)
            if row_k == col_k and (cell is None or cell.get("is_mirror", True)):
                val = "MIRROR"
            elif cell is None or cell["decided_win_rate"] is None:
                val = "N/A"
            else:
                val = _fmt_pct(cell["decided_win_rate"])
            row_vals.append(_csv_safe(val))
        writer.writerow(row_vals)
    return buf.getvalue()


def render_markdown_report(summary: dict[str, Any]) -> str:
    """Render report.md with Core-3 Worlds Prep Spotlight, Leaderboard, Full Matrix, and Diagnostics."""
    cfg = summary["config"]
    totals = summary["totals"]
    decks = summary["decks"]
    deck_keys = [d["key"] for d in decks]
    matrix = summary["matrix"]
    pairings = summary["pairings"]
    opp_ai_lbl = cfg.get("opp_ai_level") or cfg["ai_level"]
    mb_lbl = cfg.get("move_budget", 0.5)
    asymmetric = str(opp_ai_lbl) != str(cfg["ai_level"])

    lines: list[str] = []
    lines.append(f"# Stage 5A Matchup Matrix Report — `{summary['run_id']}`")
    lines.append("")
    lines.append(
        f"- **Focus:** `{cfg['focus']}` | **AI Level:** `{cfg['ai_level']}` | "
        f"**Opp AI Level:** `{opp_ai_lbl}` | **Move Budget:** `{mb_lbl}s` | "
        f"**Games/Pairing:** `{cfg['games_per_pairing']}` | **Base Seed:** `{cfg['base_seed']}` | "
        f"**Max Steps:** `{cfg['max_steps']}`"
    )
    lines.append(
        f"- **Pairings:** {totals['completed_pairings']}/{totals['planned_pairings']} | "
        f"**Total Games:** {totals['games']} (Decided: {totals['decided_games']}, "
        f"Draws: {totals['engine_draws']}, Step Caps: {totals['step_caps']}, Crashes: {totals['crashes']})"
    )
    lines.append(
        f"- **Avg Steps/Game:** {totals['avg_steps']} | **Avg Turns/Game:** {totals['avg_turns']} | "
        f"**Elapsed:** {totals['wall_elapsed_seconds']}s | **Updated:** `{summary['updated_at']}`"
    )
    if int(cfg["games_per_pairing"]) % 2 == 1:
        lines.append(
            "- **Note (Odd Games per Pairing):** `games_per_pairing` is odd, so Seat 1 / Seat 2 counts differ by 1 per pairing. Use an even number (e.g., 4, 10, 20) for strict seat balance."
        )
    lines.append("")

    # Section 1: Core-3 Worlds Prep Spotlight
    lines.append("## 1. Core-3 Worlds Prep Spotlight")
    lines.append("")
    core_headers = [PLAYABLE_DECKS[ck]["short"] for ck in CORE_FOCUS_DECKS]
    lines.append("| Opponent | " + " | ".join(f"{h} WR" for h in core_headers) + " |")
    lines.append("| --- | " + " | ".join("---:" for _ in CORE_FOCUS_DECKS) + " |")
    for opp_k in PLAYABLE_DECKS.keys():
        opp_short = PLAYABLE_DECKS[opp_k]["short"]
        row_cells = []
        for ck in CORE_FOCUS_DECKS:
            cell = get_oriented_cell(pairings, ck, opp_k, asymmetric=asymmetric)
            if ck == opp_k and (cell is None or cell.get("is_mirror", True)):
                row_cells.append("MIR")
            elif cell is None or cell["decided_win_rate"] is None:
                row_cells.append("N/A")
            else:
                row_cells.append(f"{_fmt_pct(cell['decided_win_rate'])} ({cell['wins']}-{cell['losses']})")
        lines.append(f"| {opp_short} | " + " | ".join(row_cells) + " |")
    lines.append("")

    for spot in summary["core_spotlight"]:
        lines.append(
            f"### {spot['label']} — Overall Decided WR: **{_fmt_pct(spot['decided_win_rate'])}** "
            f"({spot['wins']}-{spot['losses']} across {spot['games']} non-mirror games)"
        )
        best_txt = ", ".join(
            f"{m['opponent_short']} ({_fmt_pct(m['decided_win_rate'])}, {m['wins']}-{m['losses']})"
            for m in spot["best_matchups"]
        ) or "None"
        worst_txt = ", ".join(
            f"{m['opponent_short']} ({_fmt_pct(m['decided_win_rate'])}, {m['wins']}-{m['losses']})"
            for m in spot["worst_matchups"]
        ) or "None"
        lines.append(f"- **Best 3 Matchups:** {best_txt}")
        lines.append(f"- **Worst 3 Matchups:** {worst_txt}")
        lines.append("")

    # Section 2: Full Field Power Rankings (excluding mirrors)
    lines.append("## 2. Full Field Power Rankings (Excl. Mirrors)")
    lines.append("")
    lines.append("| Rank | Deck | Core | Decided WR | Overall WR | W-L | Draws | Caps | Crashes | Games |")
    lines.append("| ---: | --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for rank, row in enumerate(summary["leaderboard"], start=1):
        core_tag = "YES" if row["is_core"] else ""
        lines.append(
            f"| {rank} | {row['label']} | {core_tag} | {_fmt_pct(row['decided_win_rate'])} | "
            f"{_fmt_pct(row['overall_win_rate'])} | {row['wins']}-{row['losses']} | "
            f"{row['engine_draws']} | {row['step_caps']} | {row['crashes']} | {row['games']} |"
        )
    lines.append("")

    # Section 3: Full Matchup Matrix
    lines.append("## 3. Full Matchup Matrix (Row Decided WR vs Column)")
    lines.append("")
    short_cols = [PLAYABLE_DECKS[k]["short"] for k in deck_keys]
    lines.append("| Deck | " + " | ".join(short_cols) + " |")
    lines.append("| --- | " + " | ".join("---:" for _ in deck_keys) + " |")
    for rk in deck_keys:
        vals = []
        for ck in deck_keys:
            cell = (matrix.get(rk) or {}).get(ck)
            if rk == ck and (cell is None or cell.get("is_mirror", True)):
                vals.append("MIR")
            elif cell is None or cell["decided_win_rate"] is None:
                vals.append("N/A")
            else:
                vals.append(_fmt_pct(cell["decided_win_rate"]))
        lines.append(f"| {PLAYABLE_DECKS[rk]['short']} | " + " | ".join(vals) + " |")
    lines.append("")

    # Section 4: Anomalies & High-Cap Diagnostics
    lines.append("## 4. Anomalies & High-Cap (>25%) Diagnostics")
    lines.append("")
    cb = totals["crash_breakdown"]
    lines.append(
        f"- **Uncapped Totals:** step_caps={totals['step_caps']}, crashes={totals['crashes']} "
        f"(state_check={cb['state_check']}, empty_actions={cb['empty_actions']}, "
        f"runtime_exception={cb['runtime_exception']})"
    )
    if totals["anomalies_truncated"]:
        lines.append(
            f"- **Truncation Notice:** Recorded {totals['anomalies_recorded']} of "
            f"{totals['step_caps'] + totals['crashes']} total anomalies (cap={MAX_ANOMALIES_PER_RUN})."
        )
    lines.append("")

    high_caps = summary.get("high_cap_pairings") or []
    if high_caps:
        lines.append("### High Step-Cap Pairings (>25%)")
        lines.append("")
        lines.append("| Pairing | Step Caps | Games | Cap Rate |")
        lines.append("| --- | ---: | ---: | ---: |")
        for hc in high_caps:
            lines.append(
                f"| `{hc['pair_key']}` | {hc['step_caps']} | {hc['games']} | {_fmt_pct(hc['step_cap_rate'])} |"
            )
        lines.append("")
    else:
        lines.append("No pairings exceeded the 25% step-cap threshold.")
        lines.append("")

    anomalies = summary.get("anomalies") or []
    if anomalies:
        lines.append("### Recorded Anomalies (Sample with Repro Commands)")
        lines.append("")
        for anom in anomalies[:25]:
            kind_lbl = anom["kind"]
            if anom.get("crash_kind"):
                kind_lbl = f"{kind_lbl}:{anom['crash_kind']}"
            p1_ai = anom.get("p1_ai") or (opp_ai_lbl if anom.get("swapped") else cfg["ai_level"])
            p2_ai = anom.get("p2_ai") or (cfg["ai_level"] if anom.get("swapped") else opp_ai_lbl)
            mb_val = anom.get("move_budget") if anom.get("move_budget") is not None else mb_lbl
            repro_cmd = (
                f"python scripts/bench_stage5_matrix.py "
                f"--repro-p1 {anom['seat_p1']} --repro-p2 {anom['seat_p2']} "
                f"--repro-seed {anom['seed']} --ai-level {cfg['ai_level']} "
                f"--opp-ai-level {opp_ai_lbl} --p1-ai {p1_ai} --p2-ai {p2_ai} "
                f"--move-budget {mb_val} --max-steps {cfg['max_steps']}"
            )
            err_snippet = f" — `{anom['error_message']}`" if anom.get("error_message") else ""
            lines.append(
                f"- `{anom['pair_key']}` g={anom['game_index']} (`{kind_lbl}`, steps={anom['steps']}, turns={anom['turns']}){err_snippet}"
            )
            lines.append(f"  - Repro: `{repro_cmd}`")
        lines.append("")
    else:
        lines.append("Zero crashes or step-cap anomalies recorded.")
        lines.append("")

    return "\n".join(lines)


def _write_run_outputs(run_dir: Path, summary: dict[str, Any]) -> None:
    """Atomically write summary.json, matrix.csv, and report.md."""
    _atomic_write_json(run_dir / "summary.json", summary)
    _atomic_write_text(run_dir / "matrix.csv", render_matrix_csv(summary))
    _atomic_write_text(run_dir / "report.md", render_markdown_report(summary))


def _read_bounded_json(path: Path, *, max_bytes: int = MAX_SUMMARY_JSON_BYTES) -> dict[str, Any]:
    """Read and parse a JSON object file while rejecting links, oversized files, and corrupt JSON."""
    if _is_reparse_link(path):
        raise BenchmarkValidationError(f"Symlinked benchmark file rejected: {path.name}")
    if not path.is_file():
        raise FileNotFoundError(f"Missing benchmark file: {path.name}")
    try:
        st = path.stat()
    except OSError as exc:
        raise FileNotFoundError(f"Cannot stat benchmark file: {path.name}") from exc
    if st.st_size > max_bytes:
        raise BenchmarkCorruptError(
            f"Benchmark JSON {path.name} exceeds max size ({st.st_size} > {max_bytes} bytes)."
        )
    try:
        with open(path, "rb") as fh:
            raw_bytes = fh.read(max_bytes + 1)
    except OSError as exc:
        reason = exc.strerror or type(exc).__name__
        raise BenchmarkCorruptError(f"Unable to read benchmark JSON {path.name}: {reason}") from exc
    if len(raw_bytes) > max_bytes:
        raise BenchmarkCorruptError(
            f"Benchmark JSON {path.name} exceeds max size (>{max_bytes} bytes)."
        )
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise BenchmarkCorruptError(f"Corrupt benchmark JSON in {path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise BenchmarkCorruptError(f"Corrupt benchmark JSON in {path.name}: root must be an object.")
    return data


def resolve_latest_run_id(benchmarks_dir: Path | None = None) -> str:
    """Find the most recently updated valid benchmark run directory containing checkpoint.json."""
    base_dir = benchmarks_dir if benchmarks_dir is not None else BENCHMARKS_DIR
    if not base_dir.is_dir():
        raise FileNotFoundError("No benchmark runs directory exists yet.")
    candidates: list[tuple[str, float, str]] = []
    for entry in base_dir.iterdir():
        if _is_reparse_link(entry) or not entry.is_dir():
            continue
        try:
            rid = validate_run_id(entry.name)
        except BenchmarkValidationError:
            continue
        ckpt_path = entry / "checkpoint.json"
        if not ckpt_path.is_file() or _is_reparse_link(ckpt_path):
            continue
        updated_at = ""
        try:
            data = _read_bounded_json(ckpt_path)
            updated_at = str(data.get("updated_at") or data.get("created_at") or "")
        except (BenchmarkCorruptError, BenchmarkValidationError, FileNotFoundError):
            continue
        mtime = ckpt_path.stat().st_mtime
        candidates.append((updated_at, mtime, rid))
    if not candidates:
        raise FileNotFoundError("No resumable benchmark runs found.")
    candidates.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    return candidates[0][2]


def run_benchmark_matrix(
    *,
    focus: str = "full",
    decks: list[str] | None = None,
    opponents: list[str] | None = None,
    games_per_pairing: int = 4,
    ai_level: str = "strong",
    opp_ai_level: str | None = None,
    move_budget: float = 0.5,
    base_seed: int = 2028,
    max_steps: int = 1200,
    workers: int = 1,
    run_id: str | None = None,
    resume: str | None = None,
    benchmarks_dir: Path | None = None,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Run or resume a Stage 5A/5B matchup matrix benchmark and write all 4 run artifacts."""
    if ai_level not in VALID_AI_LEVELS:
        raise BenchmarkValidationError(
            f"Invalid ai_level {ai_level!r}: must be one of {', '.join(VALID_AI_LEVELS)}."
        )
    effective_opp = ai_level if opp_ai_level is None else str(opp_ai_level)
    if effective_opp not in VALID_AI_LEVELS:
        raise BenchmarkValidationError(
            f"Invalid opp_ai_level {effective_opp!r}: must be one of {', '.join(VALID_AI_LEVELS)}."
        )
    clamped_budget = _validate_move_budget(move_budget)
    if games_per_pairing < 1:
        raise BenchmarkValidationError("games_per_pairing must be >= 1.")
    if max_steps < 1:
        raise BenchmarkValidationError("max_steps must be >= 1.")
    if workers < 1 or workers > MAX_WORKERS:
        raise BenchmarkValidationError(f"workers must be between 1 and {MAX_WORKERS}, got {workers}.")

    asymmetric = effective_opp != ai_level
    base_dir = benchmarks_dir if benchmarks_dir is not None else BENCHMARKS_DIR
    base_dir.mkdir(parents=True, exist_ok=True)

    fingerprint = compute_config_fingerprint(
        ai_level=ai_level,
        base_seed=base_seed,
        max_steps=max_steps,
        schema_version=SCHEMA_VERSION,
        opp_ai_level=opp_ai_level,
        move_budget=clamped_budget,
    )

    created_at = _utc_now_iso()
    pairings_map: dict[str, dict[str, Any]] = {}
    planned_pairs: list[tuple[str, str, str]] = []
    config: dict[str, Any] = {}

    if resume is not None:
        target_run_id = resolve_latest_run_id(base_dir) if resume == "latest" else validate_run_id(resume)
        run_dir = resolve_run_dir(target_run_id, base_dir, must_exist=True)
        ckpt = _read_bounded_json(run_dir / "checkpoint.json")
        stored_fp = ckpt.get("config_fingerprint")
        if stored_fp != fingerprint:
            raise BenchmarkValidationError(
                "Config fingerprint mismatch on --resume: ai_level, base_seed, max_steps, "
                "and schema_version must match the checkpointed run."
            )
        active_run_id = target_run_id
        created_at = str(ckpt.get("created_at") or created_at)
        stored_cfg = dict(ckpt.get("config") or {})
        effective_games = max(int(games_per_pairing), int(stored_cfg.get("games_per_pairing", 1)))
        config = {
            **stored_cfg,
            "games_per_pairing": effective_games,
            "workers": int(workers),
        }
        planned_keys = list(ckpt.get("planned_pair_keys") or [])
        for pk in planned_keys:
            if "__vs__" not in pk:
                raise BenchmarkCorruptError(f"Corrupt pair_key in checkpoint: {pk!r}")
            a, b = pk.split("__vs__", 1)
            planned_pairs.append((a, b, pk))
        stored_pairings = ckpt.get("pairings") or {}
        if not isinstance(stored_pairings, dict):
            raise BenchmarkCorruptError("Corrupt pairings map in checkpoint.json.")
        pairings_map = {str(k): dict(v) for k, v in stored_pairings.items()}
    else:
        planned_pairs = build_pairings(focus=focus, decks=decks, opponents=opponents, asymmetric=asymmetric)
        if run_id is None:
            ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            active_run_id = f"stage5a_{focus}_{ts}"
        else:
            active_run_id = validate_run_id(run_id)
        run_dir = resolve_run_dir(active_run_id, base_dir, must_exist=False)
        run_dir.mkdir(parents=True, exist_ok=True)
        config = {
            "focus": focus,
            "decks": list(decks) if decks else None,
            "opponents": list(opponents) if opponents else None,
            "games_per_pairing": int(games_per_pairing),
            "ai_level": ai_level,
            "opp_ai_level": effective_opp,
            "move_budget": clamped_budget,
            "base_seed": int(base_seed),
            "max_steps": int(max_steps),
            "workers": int(workers),
        }

    planned_pair_keys = [pk for _, _, pk in planned_pairs]
    target_games = int(config["games_per_pairing"])

    # Ensure every planned pairing has a record and collect pending tasks in canonical order
    pending_tasks: list[dict[str, Any]] = []
    for a, b, pk in planned_pairs:
        rec = pairings_map.get(pk)
        if rec is None:
            rec = _empty_pairing_record(a, b, pk, asymmetric=asymmetric)
            pairings_map[pk] = rec
        done_games = int(rec["games"])
        if done_games < target_games:
            pending_tasks.append(
                {
                    "pair_key": pk,
                    "deck_a": a,
                    "deck_b": b,
                    "start_index": done_games,
                    "target_games": target_games,
                    "base_seed": int(base_seed),
                    "ai_level": ai_level,
                    "opp_ai_level": effective_opp,
                    "move_budget": clamped_budget,
                    "max_steps": int(max_steps),
                }
            )

    def _save_checkpoint(status_val: str) -> str:
        now_iso = _utc_now_iso()
        remaining_anom = MAX_ANOMALIES_PER_RUN
        bounded_pairings: dict[str, dict[str, Any]] = {}
        for pk in planned_pair_keys:
            if pk not in pairings_map:
                continue
            rec_copy = dict(pairings_map[pk])
            rec_anoms = sorted(rec_copy.get("anomalies") or [], key=lambda a: int(a["game_index"]))
            if remaining_anom > 0:
                kept = rec_anoms[:remaining_anom]
                remaining_anom -= len(kept)
            else:
                kept = []
            rec_copy["anomalies"] = kept
            bounded_pairings[pk] = rec_copy

        ckpt_payload = {
            "schema_version": SCHEMA_VERSION,
            "run_id": active_run_id,
            "created_at": created_at,
            "updated_at": now_iso,
            "status": status_val,
            "config": config,
            "config_fingerprint": fingerprint,
            "planned_pair_keys": planned_pair_keys,
            "pairings": bounded_pairings,
        }
        _atomic_write_json(run_dir / "checkpoint.json", ckpt_payload)
        return now_iso

    t_wall_start = time.perf_counter()
    completed_count = sum(
        1 for pk in planned_pair_keys if pairings_map[pk]["games"] >= target_games
    )
    _save_checkpoint("in_progress")

    def _record_result(res: dict[str, Any]) -> None:
        nonlocal completed_count
        _merge_games_into_pairing(pairings_map[res["pair_key"]], res["games"])
        completed_count += 1
        _save_checkpoint("in_progress")
        if progress_cb is not None:
            progress_cb(
                {
                    "pair_key": res["pair_key"],
                    "completed_pairings": completed_count,
                    "total_pairings": len(planned_pair_keys),
                    "pairing": pairings_map[res["pair_key"]],
                }
            )

    if pending_tasks:
        if workers == 1:
            _worker_init()
            for task in pending_tasks:
                _record_result(_run_pairing_worker(task))
        else:
            with ProcessPoolExecutor(max_workers=workers, initializer=_worker_init) as pool:
                future_map = {pool.submit(_run_pairing_worker, task): task["pair_key"] for task in pending_tasks}
                for fut in as_completed(future_map):
                    _record_result(fut.result())

    wall_elapsed = time.perf_counter() - t_wall_start
    updated_at = _save_checkpoint("completed")

    summary = build_summary_payload(
        run_id=active_run_id,
        created_at=created_at,
        updated_at=updated_at,
        status="completed",
        config=config,
        config_fingerprint=fingerprint,
        planned_pair_keys=planned_pair_keys,
        pairings_map=pairings_map,
        wall_elapsed_seconds=wall_elapsed,
    )
    _write_run_outputs(run_dir, summary)
    return summary


def list_benchmark_runs(benchmarks_dir: Path | None = None) -> list[dict[str, Any]]:
    """Read-only listing of valid benchmark runs sorted newest-first."""
    base_dir = benchmarks_dir if benchmarks_dir is not None else BENCHMARKS_DIR
    if not base_dir.is_dir():
        return []
    runs: list[dict[str, Any]] = []
    for entry in base_dir.iterdir():
        if _is_reparse_link(entry) or not entry.is_dir():
            continue
        try:
            rid = validate_run_id(entry.name)
            run_dir = resolve_run_dir(rid, base_dir, must_exist=True)
            data = _read_bounded_json(run_dir / "summary.json")
        except (BenchmarkValidationError, BenchmarkCorruptError, FileNotFoundError):
            continue
        cfg_raw = data.get("config")
        totals_raw = data.get("totals")
        if (cfg_raw is not None and not isinstance(cfg_raw, dict)) or (
            totals_raw is not None and not isinstance(totals_raw, dict)
        ):
            continue
        cfg = cfg_raw or {}
        totals = totals_raw or {}
        runs.append(
            {
                "run_id": rid,
                "status": data.get("status", "unknown"),
                "created_at": data.get("created_at", ""),
                "updated_at": data.get("updated_at", ""),
                "focus": cfg.get("focus", ""),
                "ai_level": cfg.get("ai_level", ""),
                "opp_ai_level": cfg.get("opp_ai_level", cfg.get("ai_level", "")),
                "move_budget": cfg.get("move_budget", 0.5),
                "games_per_pairing": cfg.get("games_per_pairing", 0),
                "base_seed": cfg.get("base_seed", 0),
                "planned_pairings": totals.get("planned_pairings", 0),
                "completed_pairings": totals.get("completed_pairings", 0),
                "games": totals.get("games", 0),
                "step_caps": totals.get("step_caps", 0),
                "crashes": totals.get("crashes", 0),
            }
        )
    runs.sort(key=lambda r: (str(r["updated_at"]), str(r["created_at"]), str(r["run_id"])), reverse=True)
    return runs


def load_benchmark_summary(
    run_id: str,
    benchmarks_dir: Path | None = None,
) -> dict[str, Any]:
    """Read-only loader for <benchmarks_dir>/<run_id>/summary.json with strict validation."""
    run_dir = resolve_run_dir(run_id, benchmarks_dir, must_exist=True)
    summary_path = run_dir / "summary.json"
    if _is_reparse_link(summary_path):
        raise BenchmarkValidationError(f"Symlinked summary.json rejected for run_id {run_id!r}.")
    return _read_bounded_json(summary_path)
