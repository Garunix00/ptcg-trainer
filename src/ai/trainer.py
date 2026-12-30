from __future__ import annotations

import gc
import json
import math
import os
import random
import signal
import sys
import time
import uuid
from collections import deque
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Pin BLAS/OMP threads BEFORE importing numpy to keep worker memory and CPU safe.
for _env_var in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
):
    os.environ.setdefault(_env_var, "1")

import numpy as np

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from ptcg.core.enums import PlayerId

from src.ai.baseline_agent import BaselineAgent
from src.ai.evaluator import (
    CHAMPION_V5B_JSON,
    FEATURE_DIM,
    MODELS_DIR,
    NumPyValueNet,
    ValueWeights,
    _is_reparse_link,
    _validate_sha256,
    _validate_weights_filename,
    extract_strategic_features,
    load_active_value_net,
    load_champion_pointer,
    save_champion_pointer,
    score_features,
)
from src.ai.master_agent import MasterAgent
from src.engine_adapter.match_adapter import (
    PLAYABLE_DECKS,
    EngineSession,
    load_config_deck_lines,
)

CHECKPOINT_PATH = MODELS_DIR / "checkpoint.json"
TRAJ_SCHEMA_V5B = "ptcg.traj.v1"
PROMOTION_THRESHOLD_V5B = 0.55

_STOP_REQUESTED = False


def _request_stop(_signum: int, _frame: Any) -> None:
    global _STOP_REQUESTED
    _STOP_REQUESTED = True


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _atomic_write_text(path: Path, text: str) -> None:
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
                return
            except PermissionError as exc:
                last_err = exc
                time.sleep(0.02 * (attempt + 1))
        if last_err is not None:
            raise last_err
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


# =========================================================================
# Legacy Stage 5A/early functions preserved for backwards compatibility
# =========================================================================

def _simulate_outcome(weights: ValueWeights, rng: random.Random) -> float:
    """Fast proxy matchup rollout used to validate the training & promotion pipeline."""
    feats = {
        "prize_diff": rng.uniform(-2.0, 2.0),
        "mega_lethal_risk": rng.choice([0.0, 1.0]),
        "low_hp_bench_risk": rng.uniform(0.0, 2.0),
        "active_hp_ratio": rng.uniform(0.2, 1.0),
        "opp_active_hp_ratio": rng.uniform(0.2, 1.0),
        "gust_threat": rng.uniform(0.0, 0.85),
        "board_advantage": rng.uniform(-2.0, 2.0),
    }
    pred = 1.0 / (1.0 + math.exp(-score_features(feats, weights)))
    true_signal = (
        1.5 * feats["prize_diff"]
        - 2.4 * feats["mega_lethal_risk"]
        - 0.7 * feats["low_hp_bench_risk"]
        - 0.9 * feats["gust_threat"]
        + 0.4 * feats["active_hp_ratio"]
    )
    target = 1.0 if (true_signal + rng.gauss(0.0, 0.8)) > 0 else 0.0
    return (target - pred), feats


def run_resumable_training(games_this_session: int = 200, lr: float = 0.03, seed: int = 123) -> dict:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    if CHECKPOINT_PATH.exists():
        state = json.loads(CHECKPOINT_PATH.read_text(encoding="utf-8"))
        weights = ValueWeights(**state["weights"])
        total_games = int(state["total_games"])
    else:
        weights = ValueWeights(version="v1_candidate")
        total_games = 0

    rng = random.Random(seed + total_games)
    for _ in range(games_this_session):
        err, feats = _simulate_outcome(weights, rng)
        weights.w_prize_diff += lr * err * feats["prize_diff"]
        weights.w_mega_lethal_risk += lr * err * feats["mega_lethal_risk"]
        weights.w_low_hp_bench_risk += lr * err * feats["low_hp_bench_risk"]
        weights.w_active_hp_ratio += lr * err * feats["active_hp_ratio"]
        weights.w_opp_active_hp_ratio += lr * err * feats["opp_active_hp_ratio"]
        weights.w_gust_threat += lr * err * feats["gust_threat"]
        weights.w_board_advantage += lr * err * feats["board_advantage"]
        total_games += 1

    CHECKPOINT_PATH.write_text(
        json.dumps({"total_games": total_games, "weights": weights.__dict__}, indent=2),
        encoding="utf-8",
    )
    return {"total_games": total_games, "weights": weights}


def evaluate_and_promote(champion: ValueWeights, candidate: ValueWeights, n_games: int = 400) -> dict:
    """Candidate replaces champion ONLY if win rate exceeds 54% on the fixed suite."""
    rng = random.Random(9999)
    cand_wins = 0
    for _ in range(n_games):
        feats = {
            "prize_diff": rng.uniform(-2.0, 2.0),
            "mega_lethal_risk": rng.choice([0.0, 1.0]),
            "low_hp_bench_risk": rng.uniform(0.0, 2.0),
            "active_hp_ratio": rng.uniform(0.2, 1.0),
            "opp_active_hp_ratio": rng.uniform(0.2, 1.0),
            "gust_threat": rng.uniform(0.0, 0.85),
            "board_advantage": rng.uniform(-2.0, 2.0),
        }
        s_champ = score_features(feats, champion)
        s_cand = score_features(feats, candidate)
        if s_cand + rng.gauss(0.0, 0.25) >= s_champ:
            cand_wins += 1

    win_rate = cand_wins / n_games
    promoted = win_rate >= 0.54
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    if promoted:
        champion.save(MODELS_DIR / f"archive_{champion.version}.json")
        candidate.save(MODELS_DIR / "champion.json")
    return {
        "candidate_win_rate": round(win_rate, 4),
        "threshold": 0.54,
        "promoted": promoted,
    }


# =========================================================================
# Stage 5B Self-Play Trajectory Generation, NumPy Training & Promotion Gate
# =========================================================================

def _worker_init() -> None:
    for var in (
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
        "VECLIB_MAXIMUM_THREADS",
    ):
        os.environ[var] = "1"


def _net_from_state_dict(state_dict: dict[str, Any] | None) -> NumPyValueNet:
    if state_dict is None:
        return NumPyValueNet.domain_prior()
    return NumPyValueNet(
        W1=np.asarray(state_dict["W1"], dtype=np.float32),
        b1=np.asarray(state_dict["b1"], dtype=np.float32),
        W2=np.asarray(state_dict["W2"], dtype=np.float32),
        b2=np.asarray(state_dict["b2"], dtype=np.float32),
        w_head=np.asarray(state_dict["w_head"], dtype=np.float32),
        b_head=float(state_dict["b_head"]),
        w_skip=np.asarray(state_dict["w_skip"], dtype=np.float32),
        temperature=float(state_dict.get("temperature", 1.0)),
        version=str(state_dict.get("version", "v5b")),
        generation=int(state_dict.get("generation", 0)),
    )


def _net_to_state_dict(net: NumPyValueNet) -> dict[str, Any]:
    return {
        "W1": net.W1.tolist(),
        "b1": net.b1.tolist(),
        "W2": net.W2.tolist(),
        "b2": net.b2.tolist(),
        "w_head": net.w_head.tolist(),
        "b_head": float(net.b_head),
        "w_skip": net.w_skip.tolist(),
        "temperature": float(net.temperature),
        "version": net.version,
        "generation": net.generation,
    }


def _play_self_play_task(args: tuple[str, str, int, dict[str, Any] | None, bool, int]) -> dict[str, Any]:
    deck1_key, deck2_key, seed, net_dict, fast_rollout_only, max_steps = args
    d1_lines, _ = load_config_deck_lines(deck1_key)
    d2_lines, _ = load_config_deck_lines(deck2_key)
    net = _net_from_state_dict(net_dict)

    a1 = MasterAgent(
        self_deck_lines=d1_lines,
        opp_deck_lines=d2_lines,
        seed=seed + 11,
        time_budget_seconds=0.12,
        max_determinizations=2,
        beam_width=2,
        max_beam_depth=3,
        branch_factor=3,
        value_net=net,
        fast_rollout_only=fast_rollout_only,
    )
    a2 = MasterAgent(
        self_deck_lines=d2_lines,
        opp_deck_lines=d1_lines,
        seed=seed + 29,
        time_budget_seconds=0.12,
        max_determinizations=2,
        beam_width=2,
        max_beam_depth=3,
        branch_factor=3,
        value_net=net,
        fast_rollout_only=fast_rollout_only,
    )

    session: EngineSession | None = None
    captured: list[dict[str, Any]] = []
    winner_num = 0
    steps = 0
    crashed = False
    error_msg: str | None = None
    try:
        session = EngineSession(d1_lines, d2_lines, seed=seed, mode="regular")
        while not session.done and steps < max_steps:
            actor = session.acting_player
            obs = session.observe(actor)
            info = session.last_info
            if not info.get("is_choosing_card") and int(obs.get("turn_number", 0)) >= 1:
                # Sample up to ~20 informative main-phase decision states per game
                if steps % 2 == 0 or len(captured) < 12:
                    vec = extract_strategic_features(obs)
                    captured.append(
                        {
                            "player": 1 if actor == PlayerId.PLAYER1 else 2,
                            "turn": int(obs.get("turn_number", 0)),
                            "feats": [round(float(v), 5) for v in vec.tolist()],
                        }
                    )
            agent = a1 if actor == PlayerId.PLAYER1 else a2
            idx = agent.select_action_index(obs, info)
            session.step_index(idx, elapsed_seconds=0)
            steps += 1

        if session.done and session.winner == PlayerId.PLAYER1:
            winner_num = 1
        elif session.done and session.winner == PlayerId.PLAYER2:
            winner_num = 2
    except Exception as exc:
        winner_num = 0
        crashed = True
        error_msg = f"{type(exc).__name__}: {exc}"[:300]
    finally:
        if session is not None:
            session.close()
        gc.collect()

    samples = []
    if not crashed:
        for item in captured:
            if winner_num == 0:
                target = 0.5
            elif winner_num == item["player"]:
                target = 1.0
            else:
                target = 0.0
            samples.append(
                {
                    "player": item["player"],
                    "turn": item["turn"],
                    "target": target,
                    "feats": item["feats"],
                }
            )

    return {
        "schema": TRAJ_SCHEMA_V5B,
        "deck1": deck1_key,
        "deck2": deck2_key,
        "seed": seed,
        "winner": winner_num,
        "truncated": bool(session is None or not session.done),
        "crashed": crashed,
        "error": error_msg,
        "steps": steps,
        "samples": samples,
    }


def append_trajectories_jsonl(traj_path: Path, records: list[dict[str, Any]]) -> None:
    if not records:
        return
    if _is_reparse_link(traj_path.parent) or _is_reparse_link(traj_path):
        raise ValueError(f"Refusing symlinked/junction trajectory path: {traj_path}")
    traj_path.parent.mkdir(parents=True, exist_ok=True)
    with open(traj_path, "a", encoding="utf-8", newline="\n") as fh:
        for rec in records:
            fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def _load_trajectories_with_groups(
    traj_path: Path,
    max_samples: int = 50000,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, int]:
    """Load `ptcg.traj.v1` JSONL trajectories with per-game group IDs, recovering from partial EOF lines."""
    if not traj_path.is_file() or _is_reparse_link(traj_path):
        return (
            np.zeros((0, FEATURE_DIM), dtype=np.float32),
            np.zeros((0,), dtype=np.float32),
            np.zeros((0,), dtype=np.int64),
            0,
        )

    cap = max(1, int(max_samples))
    feats_q: deque[list[float]] = deque(maxlen=cap)
    targets_q: deque[float] = deque(maxlen=cap)
    groups_q: deque[int] = deque(maxlen=cap)
    decided_feats_q: deque[list[float]] = deque(maxlen=cap)
    decided_targets_q: deque[float] = deque(maxlen=cap)
    decided_groups_q: deque[int] = deque(maxlen=cap)
    valid_games = 0
    with open(traj_path, "r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                # Partial trailing line from crash/SIGINT interruption: skip safely
                continue
            if rec.get("schema") != TRAJ_SCHEMA_V5B or rec.get("crashed"):
                continue
            samples = rec.get("samples") or []
            if not samples:
                continue
            game_id = valid_games
            valid_games += 1
            is_truncated = bool(rec.get("truncated", False) and int(rec.get("winner", 0)) == 0)
            for s in samples:
                vec = s.get("feats")
                if isinstance(vec, list) and len(vec) == FEATURE_DIM:
                    fv = [float(x) for x in vec]
                    tv = float(s.get("target", 0.5))
                    feats_q.append(fv)
                    targets_q.append(tv)
                    groups_q.append(game_id)
                    if not is_truncated:
                        decided_feats_q.append(fv)
                        decided_targets_q.append(tv)
                        decided_groups_q.append(game_id)

    if decided_feats_q:
        feats_list = list(decided_feats_q)
        targets_list = list(decided_targets_q)
        groups_list = list(decided_groups_q)
    else:
        feats_list = list(feats_q)
        targets_list = list(targets_q)
        groups_list = list(groups_q)

    if not feats_list:
        return (
            np.zeros((0, FEATURE_DIM), dtype=np.float32),
            np.zeros((0,), dtype=np.float32),
            np.zeros((0,), dtype=np.int64),
            valid_games,
        )

    X = np.asarray(feats_list, dtype=np.float32)
    y = np.asarray(targets_list, dtype=np.float32)
    groups = np.asarray(groups_list, dtype=np.int64)
    return X, y, groups, valid_games


def load_trajectories_jsonl(
    traj_path: Path,
    max_samples: int = 50000,
) -> tuple[np.ndarray, np.ndarray, int]:
    """Load `ptcg.traj.v1` JSONL trajectories, recovering cleanly from partial trailing lines."""
    X, y, _groups, valid_games = _load_trajectories_with_groups(traj_path, max_samples=max_samples)
    return X, y, valid_games


def _stable_bce(logits: np.ndarray, targets: np.ndarray) -> float:
    return float(
        np.mean(np.maximum(logits, 0.0) - logits * targets + np.log1p(np.exp(-np.abs(logits))))
    )


def train_value_net_on_trajectories(
    base_net: NumPyValueNet,
    X: np.ndarray,
    y: np.ndarray,
    epochs: int = 8,
    batch_size: int = 128,
    lr: float = 0.0006,
    l2: float = 2e-3,
    grad_clip: float = 3.0,
    seed: int = 42,
    groups: np.ndarray | None = None,
) -> tuple[NumPyValueNet, dict[str, float]]:
    """Train residual MLP + linear skip using anchored regularized Adam, grouped val split, and Platt calibration."""
    cand = base_net.copy()
    cand.generation = base_net.generation + 1
    cand.version = f"v5b_gen{cand.generation}"

    n = int(X.shape[0])
    if n < 8:
        return cand, {
            "train_bce": 0.693,
            "val_bce": 0.693,
            "base_val_bce": 0.693,
            "temperature": float(cand.temperature),
            "samples": float(n),
        }

    rng = np.random.default_rng(seed)
    tr_idx: np.ndarray | None = None
    val_idx: np.ndarray | None = None
    if groups is not None and len(groups) == n:
        unique_games = np.unique(groups)
        if len(unique_games) >= 4:
            val_game_cnt = max(1, len(unique_games) // 5)
            perm_games = rng.permutation(unique_games)
            val_mask = np.isin(groups, perm_games[:val_game_cnt])
            v_cand = np.flatnonzero(val_mask)
            t_cand = np.flatnonzero(~val_mask)
            if len(v_cand) > 0 and len(t_cand) > 0:
                val_idx = v_cand
                tr_idx = t_cand

    if tr_idx is None or val_idx is None:
        perm = rng.permutation(n)
        val_cnt = max(4, min(n // 5, 2000))
        val_idx = perm[:val_cnt]
        tr_idx = perm[val_cnt:] if n > val_cnt else perm

    X_tr, y_tr = X[tr_idx], y[tr_idx]
    X_val, y_val = X[val_idx], y[val_idx]

    base_val_logits, _ = base_net.forward_batch(X_val)
    base_val_bce = _stable_bce(base_val_logits, y_val)

    # Train weights with temperature held at 1.0, then calibrate temperature on validation split
    cand.temperature = 1.0
    m = int(X_tr.shape[0])
    bs = max(8, min(batch_size, m))

    beta1 = 0.9
    beta2 = 0.999
    eps = 1e-8
    params: dict[str, np.ndarray] = {
        "W1": cand.W1,
        "b1": cand.b1,
        "W2": cand.W2,
        "b2": cand.b2,
        "w_head": cand.w_head,
        "w_skip": cand.w_skip,
    }
    m_buf = {k: np.zeros_like(v, dtype=np.float64) for k, v in params.items()}
    v_buf = {k: np.zeros_like(v, dtype=np.float64) for k, v in params.items()}
    m_bhead = 0.0
    v_bhead = 0.0
    adam_t = 0

    for _ep in range(max(1, epochs)):
        ep_perm = rng.permutation(m)
        for start in range(0, m, bs):
            b_idx = ep_perm[start : start + bs]
            xb = X_tr[b_idx]
            yb = y_tr[b_idx]
            nb = float(xb.shape[0])

            logits, cache = cand.forward_batch(xb)
            clipped = np.clip(logits, -30.0, 30.0)
            preds = 1.0 / (1.0 + np.exp(-clipped))
            d_raw = (preds - yb) / nb

            gw_skip = (xb.T @ d_raw) + l2 * (cand.w_skip - base_net.w_skip)
            gw_head = (cache["h2_pre"].T @ d_raw) + l2 * cand.w_head
            gb_head = float(np.sum(d_raw))

            dh2 = np.outer(d_raw, cand.w_head)
            d_relu2 = dh2 * (cache["z2"] > 0.0)
            gW2 = (cache["h1"].T @ d_relu2) + l2 * cand.W2
            gb2 = np.sum(d_relu2, axis=0)

            dh1 = dh2 + (d_relu2 @ cand.W2.T)
            dz1 = dh1 * (cache["z1"] > 0.0)
            gW1 = (xb.T @ dz1) + l2 * cand.W1
            gb1 = np.sum(dz1, axis=0)

            total_norm_sq = (
                float(np.sum(gw_skip**2))
                + float(np.sum(gw_head**2))
                + gb_head**2
                + float(np.sum(gW2**2))
                + float(np.sum(gb2**2))
                + float(np.sum(gW1**2))
                + float(np.sum(gb1**2))
            )
            total_norm = math.sqrt(max(1e-12, total_norm_sq))
            scale = min(1.0, grad_clip / total_norm)

            grads = {
                "W1": gW1 * scale,
                "b1": gb1 * scale,
                "W2": gW2 * scale,
                "b2": gb2 * scale,
                "w_head": gw_head * scale,
                "w_skip": gw_skip * scale,
            }
            gb_head_s = float(gb_head * scale)
            adam_t += 1
            bc1 = 1.0 - (beta1 ** adam_t)
            bc2 = 1.0 - (beta2 ** adam_t)

            for k, p in params.items():
                g64 = grads[k].astype(np.float64)
                m_buf[k] = beta1 * m_buf[k] + (1.0 - beta1) * g64
                v_buf[k] = beta2 * v_buf[k] + (1.0 - beta2) * (g64 * g64)
                m_hat = m_buf[k] / bc1
                v_hat = v_buf[k] / bc2
                p -= (lr * m_hat / (np.sqrt(v_hat) + eps)).astype(np.float32)

            m_bhead = beta1 * m_bhead + (1.0 - beta1) * gb_head_s
            v_bhead = beta2 * v_bhead + (1.0 - beta2) * (gb_head_s * gb_head_s)
            cand.b_head -= float(lr * (m_bhead / bc1) / (math.sqrt(v_bhead / bc2) + eps))

    # Validation Platt temperature calibration over [0.90 .. 2.50]
    raw_val_logits, _ = cand.forward_batch(X_val)
    best_t = 1.0
    best_val_bce = _stable_bce(raw_val_logits, y_val)
    for t_cand in np.linspace(0.90, 2.50, 33):
        bce_t = _stable_bce(raw_val_logits / float(t_cand), y_val)
        if bce_t < best_val_bce:
            best_val_bce = bce_t
            best_t = float(t_cand)
    cand.temperature = round(best_t, 4)

    tr_logits, _ = cand.forward_batch(X_tr)
    train_bce = _stable_bce(tr_logits, y_tr)
    return cand, {
        "train_bce": round(train_bce, 5),
        "val_bce": round(best_val_bce, 5),
        "base_val_bce": round(base_val_bce, 5),
        "temperature": float(cand.temperature),
        "samples": float(n),
    }


def _eval_match_task(
    args: tuple[str, str, int, dict[str, Any] | None, dict[str, Any] | None, str, int]
) -> dict[str, Any]:
    """Play 1 real evaluation game: candidate vs baseline/champion with alternating seats."""
    deck_a, deck_b, seed, cand_dict, opp_dict, opp_kind, max_steps = args
    da_lines, _ = load_config_deck_lines(deck_a)
    db_lines, _ = load_config_deck_lines(deck_b)
    cand_net = _net_from_state_dict(cand_dict)

    # Even parity -> candidate is P1 (deck_a), odd parity -> candidate is P2 (deck_b)
    cand_is_p1 = (seed % 2 == 0)
    d1_lines = da_lines if cand_is_p1 else db_lines
    d2_lines = db_lines if cand_is_p1 else da_lines

    cand_agent = MasterAgent(
        self_deck_lines=d1_lines if cand_is_p1 else d2_lines,
        opp_deck_lines=d2_lines if cand_is_p1 else d1_lines,
        seed=seed + 101,
        time_budget_seconds=0.55,
        max_determinizations=3,
        beam_width=2,
        max_beam_depth=3,
        branch_factor=3,
        value_net=cand_net,
        fast_rollout_only=False,
    )

    if opp_kind == "baseline":
        opp_agent: Any = BaselineAgent(level="strong", seed=seed + 202)
    else:
        opp_net = _net_from_state_dict(opp_dict)
        opp_agent = MasterAgent(
            self_deck_lines=d2_lines if cand_is_p1 else d1_lines,
            opp_deck_lines=d1_lines if cand_is_p1 else d2_lines,
            seed=seed + 202,
            time_budget_seconds=0.55,
            max_determinizations=3,
            beam_width=2,
            max_beam_depth=3,
            branch_factor=3,
            value_net=opp_net,
            fast_rollout_only=False,
        )

    p1_agent = cand_agent if cand_is_p1 else opp_agent
    p2_agent = opp_agent if cand_is_p1 else cand_agent

    session: EngineSession | None = None
    outcome = "draw"
    error_msg: str | None = None
    steps = 0
    try:
        session = EngineSession(d1_lines, d2_lines, seed=seed, mode="regular")
        while not session.done and steps < max_steps:
            actor = session.acting_player
            obs = session.observe(actor)
            ag = p1_agent if actor == PlayerId.PLAYER1 else p2_agent
            idx = ag.select_action_index(obs, session.last_info)
            session.step_index(idx, elapsed_seconds=0)
            steps += 1
        if session.done:
            if (session.winner == PlayerId.PLAYER1 and cand_is_p1) or (
                session.winner == PlayerId.PLAYER2 and not cand_is_p1
            ):
                outcome = "cand_win"
            elif session.winner is not None:
                outcome = "opp_win"
    except Exception as exc:
        outcome = "crash"
        error_msg = f"{type(exc).__name__}: {exc}"[:300]
    finally:
        if session is not None:
            session.close()
        gc.collect()

    return {
        "outcome": outcome,
        "steps": steps,
        "cand_seat": 1 if cand_is_p1 else 2,
        "error": error_msg,
    }


def _evaluate_paired_suite(
    candidate: NumPyValueNet,
    opponent_net: NumPyValueNet | None,
    opp_kind: str,
    n_games: int,
    seed: int,
    workers: int,
    deck_pool: list[str],
    max_steps: int = 600,
) -> dict[str, Any]:
    cand_dict = _net_to_state_dict(candidate)
    opp_dict = _net_to_state_dict(opponent_net) if opponent_net is not None else None
    tasks: list[tuple[str, str, int, dict[str, Any] | None, dict[str, Any] | None, str, int]] = []
    n_pairs = max(1, (n_games + 1) // 2)
    for pair_i in range(n_pairs):
        da = deck_pool[(pair_i * 2) % len(deck_pool)]
        db = deck_pool[(pair_i * 2 + 1) % len(deck_pool)]
        base_s = (seed + pair_i * 1009) & 0x7FFFFFFE  # even seed -> P1
        tasks.append((da, db, base_s, cand_dict, opp_dict, opp_kind, max_steps))
        if len(tasks) < n_games:
            tasks.append((da, db, base_s + 1, cand_dict, opp_dict, opp_kind, max_steps))

    cand_wins = 0
    opp_wins = 0
    draws = 0
    crashes = 0
    crash_errors: list[str] = []

    def _tally(res: dict[str, Any]) -> None:
        nonlocal cand_wins, opp_wins, draws, crashes
        out = res.get("outcome")
        if out == "cand_win":
            cand_wins += 1
        elif out == "opp_win":
            opp_wins += 1
        elif out == "crash":
            crashes += 1
            err = res.get("error")
            if err and len(crash_errors) < 5:
                crash_errors.append(str(err))
        else:
            draws += 1

    w_cnt = max(1, min(2, int(workers)))
    if w_cnt == 1 or len(tasks) <= 2:
        for t in tasks:
            _tally(_eval_match_task(t))
    else:
        with ProcessPoolExecutor(max_workers=w_cnt, initializer=_worker_init) as ex:
            futs = [ex.submit(_eval_match_task, t) for t in tasks]
            for fut in as_completed(futs):
                _tally(fut.result())

    non_crashed = cand_wins + opp_wins + draws
    decided = cand_wins + opp_wins
    win_rate = (cand_wins + 0.5 * draws) / non_crashed if non_crashed > 0 else 0.0
    if decided > 0:
        decided_wr = cand_wins / decided
    elif draws > 0 and crashes == 0:
        decided_wr = 0.5
    else:
        decided_wr = 0.0
    return {
        "games": len(tasks),
        "cand_wins": cand_wins,
        "opp_wins": opp_wins,
        "draws": draws,
        "crashes": crashes,
        "crash_errors": crash_errors,
        "win_rate": round(win_rate, 4),
        "decided_win_rate": round(decided_wr, 4),
    }


def list_models_v5b(models_dir: Path | None = None) -> dict[str, Any]:
    base = models_dir if models_dir is not None else MODELS_DIR
    if _is_reparse_link(base):
        raise ValueError(f"Refusing symlinked/junction models_dir: {base}")
    meta_path = base / "champion_v5b.json"
    active = None
    if meta_path.is_file() and not _is_reparse_link(meta_path):
        try:
            _net, raw = load_champion_pointer(meta_path)
            active = raw
        except Exception as exc:
            active = {"error": str(exc)}
    files = sorted(p.name for p in base.glob("champion_gen*.npz")) if base.is_dir() else []
    return {"models_dir": str(base), "active_champion": active, "weight_files": files}


def rollback_champion(models_dir: Path | None = None) -> dict[str, Any]:
    """Roll `champion_v5b.json` back to the previous verified generation in `history`."""
    raw_base = models_dir if models_dir is not None else MODELS_DIR
    if _is_reparse_link(raw_base):
        raise ValueError(f"Refusing symlinked/junction models_dir: {raw_base}")
    meta_path = raw_base / "champion_v5b.json"
    if not meta_path.is_file():
        raise FileNotFoundError(f"No champion metadata found at {meta_path}")
    if _is_reparse_link(meta_path):
        raise ValueError(f"Refusing symlinked metadata: {meta_path}")

    raw = json.loads(meta_path.read_text(encoding="utf-8"))
    history = list(raw.get("history") or [])
    if not history:
        raise ValueError("No previous champion generation available in rollback history.")

    prev = history.pop()
    wfile = _validate_weights_filename(prev.get("weights_file"), "rollback history")
    sha = _validate_sha256(prev.get("sha256"), "rollback history")
    base_resolved = raw_base.resolve()
    npz_path = (base_resolved / wfile).resolve()
    if not npz_path.is_relative_to(base_resolved):
        raise ValueError(f"Escaping rollback path rejected: {wfile!r}")

    net = NumPyValueNet.load_npz(npz_path, expected_sha256=sha, version=str(prev.get("version", "v5b_rollback")))
    payload = {
        "schema_version": "stage5b.champion.v1",
        "version": net.version,
        "generation": net.generation,
        "feature_dim": FEATURE_DIM,
        "weights_file": npz_path.name,
        "sha256": sha,
        "temperature": round(float(net.temperature), 6),
        "rolled_back_at": _utc_stamp(),
        "history": history,
    }
    _atomic_write_text(meta_path, json.dumps(payload, indent=2))
    return payload


def eval_vs_baseline(
    models_dir: Path | None = None,
    n_games: int = 8,
    seed: int = 2029,
    workers: int = 1,
    deck_pool: list[str] | None = None,
) -> dict[str, Any]:
    net = load_active_value_net(models_dir)
    pool = deck_pool or [
        "dragapult_ex_las_vegas",
        "mega_lucario_hariyama_las_vegas",
        "n_zoroark_ex",
        "mega_sharpedo_ex",
    ]
    res = _evaluate_paired_suite(
        candidate=net,
        opponent_net=None,
        opp_kind="baseline",
        n_games=n_games,
        seed=seed,
        workers=workers,
        deck_pool=pool,
    )
    res["champion_version"] = net.version
    res["champion_generation"] = net.generation
    return res


def run_stage5b_training_loop(
    *,
    models_dir: Path | None = None,
    iterations: int = 2,
    games_per_iter: int = 6,
    eval_games: int = 6,
    workers: int = 1,
    hours_budget: float | None = None,
    fresh: bool = False,
    seed: int = 2027,
    fast_rollout_only: bool = True,
    max_steps_per_game: int = 600,
    deck_pool: list[str] | None = None,
) -> dict[str, Any]:
    """Resumable Stage 5B self-play -> NumPy MLP training -> 55% promotion gate loop."""
    global _STOP_REQUESTED
    _STOP_REQUESTED = False

    raw_base = models_dir if models_dir is not None else MODELS_DIR
    if _is_reparse_link(raw_base):
        raise ValueError(f"Refusing symlinked/junction models_dir: {raw_base}")
    base = raw_base.resolve()
    base.mkdir(parents=True, exist_ok=True)
    traj_path = base / "trajectories_v5b.jsonl"
    state_path = base / "trainer_state_v5b.json"
    meta_path = base / "champion_v5b.json"

    if fresh:
        for p in (traj_path, state_path, meta_path):
            if p.exists() and not _is_reparse_link(p):
                p.unlink()

    if meta_path.is_file() and not fresh:
        champion = load_active_value_net(base)
    else:
        champion = NumPyValueNet.domain_prior(seed=seed)
        init_npz = base / f"champion_gen0_{_utc_stamp()}.npz"
        save_champion_pointer(champion, init_npz, meta_path=meta_path, extra_meta={"promoted_at": _utc_stamp()})

    total_games_played = 0
    completed_iters = 0
    if state_path.is_file() and not fresh and not _is_reparse_link(state_path):
        try:
            st = json.loads(state_path.read_text(encoding="utf-8"))
            total_games_played = int(st.get("total_games_played", 0))
            completed_iters = int(st.get("completed_iters", 0))
        except Exception:
            pass

    pool = deck_pool or list(PLAYABLE_DECKS.keys())
    w_cnt = max(1, min(2, int(workers)))
    t_start = time.perf_counter()
    deadline = (t_start + float(hours_budget) * 3600.0) if hours_budget is not None else None

    prev_sigint = signal.getsignal(signal.SIGINT)
    try:
        signal.signal(signal.SIGINT, _request_stop)
    except Exception:
        prev_sigint = None

    iter_reports: list[dict[str, Any]] = []
    try:
        for it in range(max(1, int(iterations))):
            if _STOP_REQUESTED or (deadline is not None and time.perf_counter() >= deadline):
                break

            iter_seed = seed + (completed_iters + 1) * 10007
            rng = random.Random(iter_seed)
            champ_dict = _net_to_state_dict(champion)

            tasks = []
            for g in range(max(1, int(games_per_iter))):
                d1 = rng.choice(pool)
                d2 = rng.choice(pool)
                tasks.append((d1, d2, iter_seed + g * 131, champ_dict, fast_rollout_only, max_steps_per_game))

            new_records: list[dict[str, Any]] = []
            if w_cnt == 1 or len(tasks) <= 1:
                for t in tasks:
                    if _STOP_REQUESTED or (deadline is not None and time.perf_counter() >= deadline):
                        break
                    new_records.append(_play_self_play_task(t))
            else:
                with ProcessPoolExecutor(max_workers=w_cnt, initializer=_worker_init) as ex:
                    futs = [ex.submit(_play_self_play_task, t) for t in tasks]
                    for fut in as_completed(futs):
                        new_records.append(fut.result())

            valid_new_records = [r for r in new_records if not r.get("crashed")]
            self_play_crashes = sum(1 for r in new_records if r.get("crashed"))
            self_play_errors = [
                str(r["error"]) for r in new_records if r.get("crashed") and r.get("error")
            ][:5]

            if valid_new_records:
                append_trajectories_jsonl(traj_path, valid_new_records)
                total_games_played += len(valid_new_records)

            X, y, groups, valid_games = _load_trajectories_with_groups(traj_path)
            candidate, train_metrics = train_value_net_on_trajectories(
                champion, X, y, seed=iter_seed, groups=groups
            )

            promoted = False
            eval_res: dict[str, Any] = {"games": 0, "win_rate": 0.0, "crashes": 0}
            if not _STOP_REQUESTED and eval_games > 0:
                eval_res = _evaluate_paired_suite(
                    candidate=candidate,
                    opponent_net=champion,
                    opp_kind="champion",
                    n_games=eval_games,
                    seed=iter_seed + 5003,
                    workers=w_cnt,
                    deck_pool=pool[:8] if len(pool) >= 8 else pool,
                    max_steps=max_steps_per_game,
                )
                if (
                    int(eval_res.get("crashes", 0)) == 0
                    and float(train_metrics["val_bce"]) <= float(train_metrics["base_val_bce"]) + 0.005
                    and float(eval_res["win_rate"]) >= PROMOTION_THRESHOLD_V5B
                ):
                    promoted = True
                    champion = candidate
                    new_npz = base / f"champion_gen{champion.generation}_{_utc_stamp()}.npz"
                    save_champion_pointer(
                        champion,
                        new_npz,
                        meta_path=meta_path,
                        extra_meta={
                            "promoted_at": _utc_stamp(),
                            "eval_win_rate": eval_res["win_rate"],
                            "train_metrics": train_metrics,
                        },
                    )

            completed_iters += 1
            _atomic_write_text(
                state_path,
                json.dumps(
                    {
                        "schema_version": "stage5b.trainer_state.v1",
                        "completed_iters": completed_iters,
                        "total_games_played": total_games_played,
                        "champion_generation": champion.generation,
                        "champion_version": champion.version,
                        "updated_at": _utc_stamp(),
                    },
                    indent=2,
                ),
            )
            iter_reports.append(
                {
                    "iter": completed_iters,
                    "self_play_games": len(valid_new_records),
                    "self_play_crashes": self_play_crashes,
                    "self_play_errors": self_play_errors,
                    "total_traj_games": valid_games,
                    "train_metrics": train_metrics,
                    "eval": eval_res,
                    "crashes": int(eval_res.get("crashes", 0)) + self_play_crashes,
                    "promoted": promoted,
                }
            )
            gc.collect()
    finally:
        if prev_sigint is not None:
            try:
                signal.signal(signal.SIGINT, prev_sigint)
            except Exception:
                pass

    return {
        "models_dir": str(base),
        "completed_iters": completed_iters,
        "total_games_played": total_games_played,
        "champion_generation": champion.generation,
        "champion_version": champion.version,
        "stopped_early": _STOP_REQUESTED,
        "elapsed_seconds": round(time.perf_counter() - t_start, 2),
        "iterations": iter_reports,
    }
