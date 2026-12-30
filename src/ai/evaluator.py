from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

# Pin BLAS/OMP threads BEFORE importing numpy to keep CPU usage bounded on 2-core/8GB laptops.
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
MODELS_DIR = ROOT / "data" / "models"
CHAMPION_V5B_JSON = MODELS_DIR / "champion_v5b.json"

FEATURE_DIM = 36

_NON_ATTACKER_SUPPORT_NAMES = frozenset(
    {
        "fezandipiti ex",
        "meowth ex",
        "shaymin",
        "lunatone",
        "tatsugiri",
        "dunsparce",
        "dudunsparce",
        "budew",
        "cleffa",
        "munkidori",
        "psyduck",
        "pecharunt ex",
    }
)
_DRAW_ENGINE_NAMES = frozenset(
    {
        "drakloak",
        "lunatone",
        "n's zoroark ex",
        "dudunsparce",
        "tatsugiri",
        "mega kangaskhan ex",
        "genesect",
        "genesect ex",
        "thwackey",
        "team rocket's crobat",
        "team rocket's meowth",
        "teal mask ogerpon ex",
    }
)


@dataclass
class ValueWeights:
    version: str = "v0_heuristic"
    w_prize_diff: float = 1.60          # (opp_prizes_left - your_prizes_left)
    w_mega_lethal_risk: float = -2.20   # 3-prize Mega exposed when opp needs <= 3 prizes
    w_low_hp_bench_risk: float = -0.65  # benched Pokemon vulnerable to Phantom Dive spread
    w_active_hp_ratio: float = 0.55     # your active remaining HP / max HP
    w_opp_active_hp_ratio: float = -0.45
    w_gust_threat: float = -0.75        # estimated Boss/gust probability
    w_board_advantage: float = 0.25     # (your_board_count - opp_board_count)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "ValueWeights":
        return cls(**json.loads(path.read_text(encoding="utf-8")))


def score_features(features: dict[str, float], w: ValueWeights) -> float:
    return (
        w.w_prize_diff * features.get("prize_diff", 0.0)
        + w.w_mega_lethal_risk * features.get("mega_lethal_risk", 0.0)
        + w.w_low_hp_bench_risk * features.get("low_hp_bench_risk", 0.0)
        + w.w_active_hp_ratio * features.get("active_hp_ratio", 0.5)
        + w.w_opp_active_hp_ratio * features.get("opp_active_hp_ratio", 0.5)
        + w.w_gust_threat * features.get("gust_threat", 0.0)
        + w.w_board_advantage * features.get("board_advantage", 0.0)
    )


def _is_reparse_link(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())


_SHA256_RE = re.compile(r"\A[0-9a-fA-F]{64}\Z")


def _validate_weights_filename(weights_rel: str, source_label: str = "champion") -> str:
    wfile = str(weights_rel or "").strip()
    if not wfile or "/" in wfile or "\\" in wfile or ".." in wfile or ":" in wfile:
        raise ValueError(f"Invalid weights_file in {source_label}: {weights_rel!r}")
    return wfile


def _validate_sha256(sha: str, source_label: str = "champion") -> str:
    clean = str(sha or "").strip()
    if not _SHA256_RE.fullmatch(clean):
        raise ValueError(f"Invalid or missing SHA-256 in {source_label}: {sha!r}")
    return clean.lower()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(data)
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


@lru_cache(maxsize=1)
def _card_meta_index() -> dict[str, tuple[int, int, str]]:
    """Lazy lookup {lowercase_name: (printed_hp, prize_value, stage_name)} for fast feature extraction."""
    try:
        from src.cards.legal_pool import load_legal_pool

        pool = load_legal_pool()
        by_id = pool.get("by_id", {})
        out: dict[str, tuple[int, int, str]] = {}
        for rec in by_id.values():
            name = str(rec.get("name", "")).strip()
            if not name:
                continue
            low = name.lower()
            hp = int(rec.get("hp", 100) or 100)
            stage = str(rec.get("stage", "BASIC") or "BASIC").upper()
            if low.startswith("mega ") and low.endswith(" ex"):
                prizes = 3
            elif low.endswith(" ex"):
                prizes = 2
            else:
                prizes = 1
            if low not in out:
                out[low] = (hp, prizes, stage)
        return out
    except Exception:
        return {}


def _mon_stats(mon: dict[str, Any]) -> tuple[int, int, int, str]:
    name = str(mon.get("name", ""))
    low = name.lower()
    meta = _card_meta_index().get(low)
    printed_hp = meta[0] if meta else 100
    prizes = meta[1] if meta else (3 if (low.startswith("mega ") and low.endswith(" ex")) else (2 if low.endswith(" ex") else 1))
    stage = meta[2] if meta else ("STAGE_2" if len(mon.get("evolved") or ()) >= 2 else ("STAGE_1" if mon.get("evolved") else "BASIC"))
    max_hp = int(mon.get("max_hp") or printed_hp or 100)
    cur_hp = max(0, int(mon.get("hp") if mon.get("hp") is not None else max_hp))
    return cur_hp, max(1, max_hp), prizes, stage


def extract_strategic_features(obs: dict[str, Any]) -> np.ndarray:
    """Extract a 36-D float32 strategic feature vector strictly from masked observation `obs`."""
    self_obs = obs.get("self") or {}
    opp_obs = obs.get("opponent") or {}

    self_prizes = float(self_obs.get("prize_count", 6))
    opp_prizes = float(opp_obs.get("prize_count", 6))

    self_active = list(self_obs.get("active") or [])
    self_bench = list(self_obs.get("bench") or [])
    opp_active = list(opp_obs.get("active") or [])
    opp_bench = list(opp_obs.get("bench") or [])

    self_board = self_active + self_bench
    opp_board = opp_active + opp_bench

    def _side_metrics(active_list: list[dict[str, Any]], bench_list: list[dict[str, Any]]):
        hp_ratio = 0.5
        act_prizes = 1.0
        act_energy = 0.0
        act_locked_or_status = 0.0
        act_free_pivot = 0.0
        if active_list:
            m = active_list[0]
            hp, max_hp, prz, _stg = _mon_stats(m)
            hp_ratio = min(1.5, hp / max(1, max_hp))
            act_prizes = float(prz)
            act_energy = float(len(m.get("energy") or ()))
            if m.get("retreat_locked") or any(
                c in ("PARALYZED", "ASLEEP", "CONFUSED", "POISONED")
                for c in (m.get("conditions") or ())
            ):
                act_locked_or_status = 1.0
            if "Air Balloon" in (m.get("tool") or ()):
                act_free_pivot = 1.0

        total_e = 0
        low_hp_bench = 0
        evo_cnt = 0
        s2_cnt = 0
        ready_atk = 0
        draw_eng = 0.0
        has_mega = False
        has_multi = False
        dmg_counters = 0.0

        for idx_m, m in enumerate(active_list + bench_list):
            hp, max_hp, prz, stg = _mon_stats(m)
            dmg_counters += max(0, max_hp - hp) / 10.0
            e_len = len(m.get("energy") or ())
            total_e += e_len
            is_bench = idx_m >= len(active_list)
            if is_bench and hp <= 60:
                low_hp_bench += 1
            if stg in ("STAGE_1", "STAGE_2", "STAGE1", "STAGE2") or (m.get("evolved") or ()):
                evo_cnt += 1
            if stg in ("STAGE_2", "STAGE2") or len(m.get("evolved") or ()) >= 2:
                s2_cnt += 1
            if e_len >= 2 or (not is_bench and e_len >= 1 and str(m.get("name", "")).lower() not in _NON_ATTACKER_SUPPORT_NAMES):
                ready_atk += 1
            if str(m.get("name", "")).lower() in _DRAW_ENGINE_NAMES:
                draw_eng = 1.0
            if prz >= 3:
                has_mega = True
            if prz >= 2:
                has_multi = True

        return (
            hp_ratio,
            act_prizes,
            act_energy,
            act_locked_or_status,
            act_free_pivot,
            float(total_e),
            float(low_hp_bench),
            float(evo_cnt),
            float(s2_cnt),
            float(ready_atk),
            draw_eng,
            has_mega,
            has_multi,
            dmg_counters,
        )

    sm = _side_metrics(self_active, self_bench)
    om = _side_metrics(opp_active, opp_bench)

    self_hand = float(self_obs.get("hand_count", len(self_obs.get("hand") or ())))
    opp_hand = float(opp_obs.get("hand_count", 0))
    self_deck = float(self_obs.get("deck_count", 0))
    opp_deck = float(opp_obs.get("deck_count", 0))

    mega_lethal = 1.0 if (opp_prizes <= 3 and sm[11]) else 0.0
    two_prize_lethal = 1.0 if (opp_prizes <= 2 and sm[12]) else 0.0

    self_flags = self_obs.get("public_flags") or {}
    fighting_bonus = float(self_obs.get("fighting_damage_bonus", self_flags.get("fighting_damage_bonus", 0)))
    ex_bonus = float(self_flags.get("ex_damage_bonus", 0))
    nrb_bonus = float(self_flags.get("non_rulebox_damage_bonus", 0))
    any_dmg_buff = 1.0 if (fighting_bonus > 0 or ex_bonus > 0 or nrb_bonus > 0) else 0.0

    turn_num = float(obs.get("turn_number", 0))

    # Domain-informed prior summary logit
    prize_diff = opp_prizes - self_prizes
    prior = (
        0.55 * prize_diff
        - 0.35 * mega_lethal
        - 0.18 * two_prize_lethal
        + 0.10 * sm[0]
        - 0.25 * om[0]
        + 0.075 * min(34.0, om[13])
        - 0.02 * min(24.0, sm[13])
        + 0.22 * (sm[9] - om[9])
        + 0.18 * (sm[5] - om[5])
        + 0.22 * (sm[7] - om[7])
        + 0.18 * (sm[8] - om[8])
        + 0.12 * (sm[10] - om[10])
        + 0.10 * max(-6.0, min(6.0, self_hand - opp_hand))
        - 0.14 * sm[6]
        + 0.12 * om[6]
        + (-1.2 if self_deck <= 2 else 0.0)
        + (0.9 if opp_deck <= 2 else 0.0)
    )

    feats = np.array(
        [
            prize_diff / 6.0,                        # 0
            self_prizes / 6.0,                       # 1
            opp_prizes / 6.0,                        # 2
            mega_lethal,                             # 3
            two_prize_lethal,                        # 4
            sm[0],                                   # 5: self active hp ratio
            om[0],                                   # 6: opp active hp ratio
            sm[1] / 3.0,                             # 7: self active prize val
            om[1] / 3.0,                             # 8: opp active prize val
            min(2.0, sm[2] / 4.0),                   # 9: self active energy
            min(2.0, om[2] / 4.0),                   # 10: opp active energy
            min(2.0, sm[5] / 8.0),                   # 11: self board energy
            min(2.0, om[5] / 8.0),                   # 12: opp board energy
            len(self_bench) / 8.0,                   # 13
            len(opp_bench) / 8.0,                    # 14
            min(1.5, sm[6] / 4.0),                   # 15: self low-HP bench
            min(1.5, om[6] / 4.0),                   # 16: opp low-HP bench
            min(1.5, sm[7] / 5.0),                   # 17: self evolved mons
            min(1.5, om[7] / 5.0),                   # 18: opp evolved mons
            min(1.5, sm[8] / 3.0),                   # 19: self Stage 2 mons
            min(1.5, om[8] / 3.0),                   # 20: opp Stage 2 mons
            min(1.5, self_hand / 10.0),              # 21
            min(1.5, opp_hand / 10.0),               # 22
            self_deck / 60.0,                        # 23
            opp_deck / 60.0,                         # 24
            1.0 if self_deck <= 4 else 0.0,          # 25
            1.0 if opp_deck <= 4 else 0.0,           # 26
            min(1.5, sm[9] / 3.0),                   # 27: self ready attackers
            min(1.5, om[9] / 3.0),                   # 28: opp ready attackers
            sm[10],                                  # 29: self draw engine
            om[10],                                  # 30: opp draw engine
            sm[4],                                   # 31: self active Air Balloon
            sm[3],                                   # 32: self active locked/status
            any_dmg_buff,                            # 33
            min(1.5, turn_num / 20.0),               # 34
            float(np.clip(prior / 3.0, -2.5, 2.5)),  # 35: scaled domain prior
        ],
        dtype=np.float32,
    )
    return feats


def _sigmoid_scalar(z: float) -> float:
    zc = max(-30.0, min(30.0, float(z)))
    return float(1.0 / (1.0 + np.exp(-zc)))


class NumPyValueNet:
    """Fast pure-NumPy residual MLP (36 -> 64 -> 64 -> 1) + domain-prior skip + Platt temperature."""

    def __init__(
        self,
        W1: np.ndarray,
        b1: np.ndarray,
        W2: np.ndarray,
        b2: np.ndarray,
        w_head: np.ndarray,
        b_head: float,
        w_skip: np.ndarray,
        temperature: float = 1.0,
        version: str = "v5b_prior",
        generation: int = 0,
    ) -> None:
        self.W1 = np.asarray(W1, dtype=np.float32)
        self.b1 = np.asarray(b1, dtype=np.float32)
        self.W2 = np.asarray(W2, dtype=np.float32)
        self.b2 = np.asarray(b2, dtype=np.float32)
        self.w_head = np.asarray(w_head, dtype=np.float32)
        self.b_head = float(b_head)
        self.w_skip = np.asarray(w_skip, dtype=np.float32)
        self.temperature = max(0.05, float(temperature))
        self.version = str(version)
        self.generation = int(generation)

    @classmethod
    def domain_prior(cls, seed: int = 2027) -> "NumPyValueNet":
        rng = np.random.default_rng(seed)
        W1 = (rng.standard_normal((FEATURE_DIM, 64)) * 0.04).astype(np.float32)
        b1 = np.zeros((64,), dtype=np.float32)
        W2 = (rng.standard_normal((64, 64)) * 0.04).astype(np.float32)
        b2 = np.zeros((64,), dtype=np.float32)
        w_head = np.zeros((64,), dtype=np.float32)
        b_head = 0.0
        w_skip = np.zeros((FEATURE_DIM,), dtype=np.float32)
        # Domain-calibrated prior skip weights
        w_skip[0] = 2.40   # prize_diff / 6
        w_skip[3] = -0.45  # mega_lethal_risk
        w_skip[4] = -0.25  # two_prize_lethal_risk
        w_skip[5] = 0.10   # self active HP ratio
        w_skip[6] = -0.42  # opp active HP ratio
        w_skip[9] = 0.25   # self active energy
        w_skip[10] = -0.20 # opp active energy
        w_skip[11] = 0.45  # self board energy
        w_skip[12] = -0.40 # opp board energy
        w_skip[15] = -0.20 # self low-HP bench
        w_skip[16] = 0.18  # opp low-HP bench
        w_skip[17] = 0.45  # self evolved mons
        w_skip[18] = -0.35 # opp evolved mons
        w_skip[19] = 0.40  # self Stage 2 mons
        w_skip[20] = -0.30 # opp Stage 2 mons
        w_skip[21] = 0.28  # self hand size
        w_skip[22] = -0.24 # opp hand size
        w_skip[25] = -1.20 # self deck-out risk
        w_skip[26] = 0.80  # opp deck-out pressure
        w_skip[27] = 0.50  # self ready attackers
        w_skip[28] = -0.45 # opp ready attackers
        w_skip[29] = 0.18  # self draw engine
        w_skip[30] = -0.18 # opp draw engine
        w_skip[32] = -0.30 # self active locked/status
        w_skip[35] = 1.40  # composite domain prior
        return cls(
            W1=W1,
            b1=b1,
            W2=W2,
            b2=b2,
            w_head=w_head,
            b_head=b_head,
            w_skip=w_skip,
            temperature=1.0,
            version="v5b_prior",
            generation=0,
        )

    def copy(self) -> "NumPyValueNet":
        return NumPyValueNet(
            W1=self.W1.copy(),
            b1=self.b1.copy(),
            W2=self.W2.copy(),
            b2=self.b2.copy(),
            w_head=self.w_head.copy(),
            b_head=self.b_head,
            w_skip=self.w_skip.copy(),
            temperature=self.temperature,
            version=self.version,
            generation=self.generation,
        )

    def forward_batch(self, X: np.ndarray) -> tuple[np.ndarray, dict[str, np.ndarray]]:
        X_f = np.asarray(X, dtype=np.float32)
        z1 = X_f @ self.W1 + self.b1
        h1 = np.maximum(0.0, z1)
        z2 = h1 @ self.W2 + self.b2
        h2_pre = h1 + np.maximum(0.0, z2)
        raw_logits = h2_pre @ self.w_head + self.b_head + X_f @ self.w_skip
        logits = raw_logits / self.temperature
        cache = {
            "X": X_f,
            "z1": z1,
            "h1": h1,
            "z2": z2,
            "h2_pre": h2_pre,
            "raw_logits": raw_logits,
        }
        return logits, cache

    def predict_logit(self, x: np.ndarray) -> float:
        x1 = np.asarray(x, dtype=np.float32)
        z1 = x1 @ self.W1 + self.b1
        h1 = np.maximum(0.0, z1)
        z2 = h1 @ self.W2 + self.b2
        h2 = h1 + np.maximum(0.0, z2)
        raw = float(h2 @ self.w_head + self.b_head + x1 @ self.w_skip)
        return raw / self.temperature

    def predict_prob(self, x: np.ndarray) -> float:
        return _sigmoid_scalar(self.predict_logit(x))

    def predict_probs_batch(self, X: np.ndarray) -> np.ndarray:
        logits, _ = self.forward_batch(X)
        clipped = np.clip(logits, -30.0, 30.0)
        return (1.0 / (1.0 + np.exp(-clipped))).astype(np.float32)

    def evaluate_obs(self, obs: dict[str, Any]) -> float:
        return self.predict_prob(extract_strategic_features(obs))

    def save_npz(self, npz_path: Path) -> str:
        """Atomically save weights to `npz_path` via explicit binary handle and return SHA-256."""
        npz_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = npz_path.parent / f".{npz_path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
        try:
            with open(tmp_path, "wb") as fh:
                np.savez_compressed(
                    fh,
                    W1=self.W1.astype(np.float32),
                    b1=self.b1.astype(np.float32),
                    W2=self.W2.astype(np.float32),
                    b2=self.b2.astype(np.float32),
                    w_head=self.w_head.astype(np.float32),
                    b_head=np.array([self.b_head], dtype=np.float32),
                    w_skip=self.w_skip.astype(np.float32),
                    temperature=np.array([self.temperature], dtype=np.float32),
                    generation=np.array([self.generation], dtype=np.int64),
                )
                fh.flush()
                os.fsync(fh.fileno())
            last_err: PermissionError | None = None
            for attempt in range(6):
                try:
                    os.replace(tmp_path, npz_path)
                    break
                except PermissionError as exc:
                    last_err = exc
                    time.sleep(0.02 * (attempt + 1))
            else:
                if last_err is not None:
                    raise last_err
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
        return _sha256_file(npz_path)

    @classmethod
    def load_npz(cls, npz_path: Path, expected_sha256: str | None = None, version: str = "v5b") -> "NumPyValueNet":
        if _is_reparse_link(npz_path):
            raise ValueError(f"Refusing symlinked/junction weight file: {npz_path}")
        if not npz_path.is_file():
            raise FileNotFoundError(f"Value net weights not found: {npz_path}")
        actual_sha = _sha256_file(npz_path)
        if expected_sha256 and actual_sha.lower() != expected_sha256.lower():
            raise ValueError(
                f"Weight SHA-256 mismatch for {npz_path.name}: expected {expected_sha256}, got {actual_sha}"
            )
        with np.load(npz_path, allow_pickle=False) as data:
            W1 = np.asarray(data["W1"], dtype=np.float32)
            b1 = np.asarray(data["b1"], dtype=np.float32)
            W2 = np.asarray(data["W2"], dtype=np.float32)
            b2 = np.asarray(data["b2"], dtype=np.float32)
            w_head = np.asarray(data["w_head"], dtype=np.float32)
            b_head = float(np.asarray(data["b_head"], dtype=np.float32).reshape(-1)[0])
            w_skip = np.asarray(data["w_skip"], dtype=np.float32)
            temp = float(np.asarray(data["temperature"], dtype=np.float32).reshape(-1)[0])
            gen = int(np.asarray(data["generation"], dtype=np.int64).reshape(-1)[0]) if "generation" in data else 0
        if W1.shape != (FEATURE_DIM, 64) or W2.shape != (64, 64) or w_skip.shape != (FEATURE_DIM,):
            raise ValueError(f"Unexpected weight shapes in {npz_path.name}")
        return cls(
            W1=W1,
            b1=b1,
            W2=W2,
            b2=b2,
            w_head=w_head,
            b_head=b_head,
            w_skip=w_skip,
            temperature=temp,
            version=version,
            generation=gen,
        )


def save_champion_pointer(
    net: NumPyValueNet,
    npz_path: Path,
    meta_path: Path = CHAMPION_V5B_JSON,
    extra_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Save immutable weights file + atomically update `champion_v5b.json` with SHA-256."""
    sha = net.save_npz(npz_path)
    history: list[dict[str, Any]] = []
    if meta_path.is_file() and not _is_reparse_link(meta_path):
        try:
            old_meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(old_meta.get("history"), list):
                history = list(old_meta["history"])[-15:]
            if old_meta.get("weights_file") and old_meta.get("sha256"):
                history.append(
                    {
                        "weights_file": old_meta["weights_file"],
                        "sha256": old_meta["sha256"],
                        "generation": old_meta.get("generation", 0),
                        "version": old_meta.get("version", ""),
                    }
                )
        except Exception:
            history = []

    payload: dict[str, Any] = {
        "schema_version": "stage5b.champion.v1",
        "version": net.version,
        "generation": net.generation,
        "feature_dim": FEATURE_DIM,
        "weights_file": npz_path.name,
        "sha256": sha,
        "temperature": round(float(net.temperature), 6),
        "history": history[-16:],
    }
    if extra_meta:
        payload.update(extra_meta)
    _atomic_write_bytes(meta_path, json.dumps(payload, indent=2).encode("utf-8"))
    return payload


def load_champion_pointer(meta_path: Path = CHAMPION_V5B_JSON) -> tuple[NumPyValueNet, dict[str, Any]]:
    if _is_reparse_link(meta_path.parent) or _is_reparse_link(meta_path):
        raise ValueError(f"Refusing symlinked/junction champion metadata: {meta_path}")
    raw = json.loads(meta_path.read_text(encoding="utf-8"))
    weights_rel = _validate_weights_filename(raw.get("weights_file"), str(meta_path))
    sha = _validate_sha256(raw.get("sha256"), str(meta_path))
    base_dir = meta_path.parent.resolve()
    npz_path = (base_dir / weights_rel).resolve()
    if not npz_path.is_relative_to(base_dir):
        raise ValueError(f"Escaping weights_file path rejected: {weights_rel!r}")
    net = NumPyValueNet.load_npz(npz_path, expected_sha256=sha, version=str(raw.get("version", "v5b")))
    return net, raw


def load_active_value_net(models_dir: Path | None = None) -> NumPyValueNet:
    """Load promoted `champion_v5b.json` if present, else return calibrated `NumPyValueNet.domain_prior()`."""
    base = models_dir if models_dir is not None else MODELS_DIR
    if _is_reparse_link(base):
        raise ValueError(f"Refusing symlinked/junction models directory: {base}")
    meta_path = base / "champion_v5b.json"
    if not meta_path.exists():
        return NumPyValueNet.domain_prior()
    net, _meta = load_champion_pointer(meta_path)
    return net
