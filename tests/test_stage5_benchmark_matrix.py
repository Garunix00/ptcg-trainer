from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "external" / "ptcg-engine" / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "external" / "ptcg-engine" / "src"))

from ptcg.core.enums import PlayerId
from ptcg.utils.checker import StateCheckError

import scripts.bench_stage5_matrix as bench_cli
import src.ai.benchmark_matrix as bm
import src.web.app as web_app
import src.web.session_manager as session_mgr
from src.engine_adapter.match_adapter import (
    PLAYABLE_DECKS,
    resolve_deck_key_from_name,
)


async def _asgi_get(path: str) -> tuple[int, dict[str, Any]]:
    """Zero-dependency ASGI GET helper (no httpx/TestClient required)."""
    status_code = 500
    body_chunks: list[bytes] = []

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": b"",
        "headers": [(b"host", b"testserver")],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = int(message["status"])
        elif message["type"] == "http.response.body":
            body_chunks.append(message.get("body", b""))

    await web_app.app(scope, receive, send)
    raw = b"".join(body_chunks).decode("utf-8")
    return status_code, json.loads(raw)


def test_playable_decks_layering_and_strict_resolver() -> None:
    assert len(PLAYABLE_DECKS) == 21
    assert session_mgr.PLAYABLE_DECKS is PLAYABLE_DECKS
    assert session_mgr.resolve_deck_key_from_name is resolve_deck_key_from_name
    for core_key in bm.CORE_FOCUS_DECKS:
        assert core_key in PLAYABLE_DECKS

    # Exact & unique substring resolution in strict mode
    assert resolve_deck_key_from_name("n_zoroark_ex", fallback=None) == "n_zoroark_ex"
    assert resolve_deck_key_from_name("N's Zoroark ex", fallback=None) == "n_zoroark_ex"
    assert resolve_deck_key_from_name("slowking", fallback=None) == "slowking"

    # Strict mode rejects blank, unknown, and ambiguous substrings
    with pytest.raises(ValueError, match="empty"):
        resolve_deck_key_from_name("   ", fallback=None)
    with pytest.raises(ValueError, match="Unknown deck"):
        resolve_deck_key_from_name("nonexistent_deck_xyz", fallback=None)
    with pytest.raises(ValueError, match="Ambiguous deck") as exc_info:
        resolve_deck_key_from_name("dragapult", fallback=None)
    assert "dragapult_ex_las_vegas" in str(exc_info.value)
    assert "dragapult_dusknoir" in str(exc_info.value)

    # Backwards-compatible default fallback preserved
    assert (
        resolve_deck_key_from_name("nonexistent_deck_xyz")
        == "mega_lucario_hariyama_las_vegas"
    )


def test_pairings_counts_and_seed_determinism() -> None:
    full_pairs = bm.build_pairings("full")
    assert len(full_pairs) == 231
    assert len({pk for _, _, pk in full_pairs}) == 231

    core_pairs = bm.build_pairings("core")
    assert len(core_pairs) == 60
    assert len({pk for _, _, pk in core_pairs}) == 60

    custom_pairs = bm.build_pairings(
        "custom",
        decks=["dragapult_ex_las_vegas", "n_zoroark_ex"],
    )
    assert len(custom_pairs) == 3
    assert [pk for _, _, pk in custom_pairs] == sorted(pk for _, _, pk in custom_pairs)

    # Symmetric & deterministic BLAKE2b seed derivation
    s1 = bm.derive_game_seed(2028, "dragapult_ex_las_vegas", "n_zoroark_ex", 0)
    s2 = bm.derive_game_seed(2028, "n_zoroark_ex", "dragapult_ex_las_vegas", 0)
    s3 = bm.derive_game_seed(2028, "dragapult_ex_las_vegas", "n_zoroark_ex", 1)
    assert s1 == s2
    assert s1 != s3
    assert 0 <= s1 < 2**32


def test_run_id_validation_symlinks_and_bounded_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for good in ("stage5a_core_2026", "a", "run-1.2_ok"):
        assert bm.validate_run_id(good) == good

    bad_ids = [
        "",
        "../escape",
        "a..b",
        "a/b",
        "a\\b",
        "trailing.",
        ".leading",
        "a" * 81,
        "CON",
        "con.json",
        "PRN",
        "AUX",
        "NUL",
        "COM1",
        "LPT9.txt",
        "bad space",
        "abc\n",
        "CON\n",
        "abc.\n",
    ]
    for bad in bad_ids:
        with pytest.raises(bm.BenchmarkValidationError):
            bm.validate_run_id(bad)

    # Symlink rejection on run_dir and summary.json
    good_dir = tmp_path / "valid_run"
    good_dir.mkdir()
    summary_file = good_dir / "summary.json"
    summary_file.write_text('{"ok": true}', encoding="utf-8")

    orig_is_symlink = Path.is_symlink
    monkeypatch.setattr(
        Path,
        "is_symlink",
        lambda self: True if self == good_dir else orig_is_symlink(self),
    )
    with pytest.raises(bm.BenchmarkValidationError, match="symlink"):
        bm.resolve_run_dir("valid_run", tmp_path, must_exist=True)

    monkeypatch.setattr(
        Path,
        "is_symlink",
        lambda self: True if self == summary_file else orig_is_symlink(self),
    )
    with pytest.raises(bm.BenchmarkValidationError, match="Symlinked"):
        bm.load_benchmark_summary("valid_run", tmp_path)
    monkeypatch.setattr(Path, "is_symlink", orig_is_symlink)

    # Corrupt JSON & non-dict JSON & oversized file (>10MB checked via st_size before read)
    summary_file.write_text("{broken json", encoding="utf-8")
    with pytest.raises(bm.BenchmarkCorruptError):
        bm.load_benchmark_summary("valid_run", tmp_path)

    summary_file.write_text("[]", encoding="utf-8")
    with pytest.raises(bm.BenchmarkCorruptError):
        bm.load_benchmark_summary("valid_run", tmp_path)

    summary_file.write_text('{"ok": true}', encoding="utf-8")
    real_stat = Path.stat
    real_mode = real_stat(summary_file).st_mode

    class _FakeStat:
        def __init__(self, st_size: int, st_mode: int) -> None:
            self.st_size = st_size
            self.st_mode = st_mode

    monkeypatch.setattr(
        Path,
        "stat",
        lambda self, *a, **kw: (
            _FakeStat(bm.MAX_SUMMARY_JSON_BYTES + 1, real_mode)
            if self == summary_file
            else real_stat(self, *a, **kw)
        ),
    )
    with pytest.raises(bm.BenchmarkCorruptError, match="exceeds max size"):
        bm.load_benchmark_summary("valid_run", tmp_path)


def test_play_single_game_real_engine_and_all_outcomes(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Real EngineSession games: alternating seats, no full_state leak, fast step cap
    g0 = bm.play_single_game(
        "dragapult_ex_las_vegas",
        "mega_lucario_hariyama_las_vegas",
        game_index=0,
        base_seed=2028,
        ai_level="random",
        max_steps=12,
    )
    g1 = bm.play_single_game(
        "dragapult_ex_las_vegas",
        "mega_lucario_hariyama_las_vegas",
        game_index=1,
        base_seed=2028,
        ai_level="random",
        max_steps=12,
    )
    assert g0["seat_p1"] == "dragapult_ex_las_vegas"
    assert g0["seat_p2"] == "mega_lucario_hariyama_las_vegas"
    assert g1["seat_p1"] == "mega_lucario_hariyama_las_vegas"
    assert g1["seat_p2"] == "dragapult_ex_las_vegas"
    assert g0["outcome"] in ("a_win", "b_win", "engine_draw", "step_cap")
    assert g0["steps"] <= 12
    assert len(g0["last_actions"]) <= bm.MAX_LAST_ACTIONS

    # 2. Synthetic EngineSession tests for every outcome & crash_kind + reducer.close() + elapsed_seconds=0
    closed_count = 0
    elapsed_args: list[int] = []

    class _FakeReducer:
        def close(self) -> None:
            nonlocal closed_count
            closed_count += 1

    class _FakeGameState:
        turn_number = 5

    class _FakeEnv:
        def __init__(self) -> None:
            self.reducer = _FakeReducer()
            self.gamestate = _FakeGameState()

    def _make_fake_session_cls(scenario: str):
        class _FakeSession:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                self.env = _FakeEnv()
                self.done = False
                self.winner = None
                self.last_info: dict[str, Any] = {}
                self._step_calls = 0

            @property
            def acting_player(self) -> PlayerId:
                return PlayerId.PLAYER1

            @property
            def available_actions(self) -> list[str]:
                if scenario == "empty_actions":
                    return []
                return ["act0"]

            def observe(self, viewer_id: PlayerId) -> dict[str, Any]:
                return {"viewer": viewer_id}

            def describe_action(self, action: Any) -> str:
                return f"MOVE_{scenario}_" + ("X" * 150)

            def step_index(self, idx: int, elapsed_seconds: int = 0):
                elapsed_args.append(elapsed_seconds)
                self._step_calls += 1
                if scenario == "state_check":
                    raise StateCheckError(["broken zone invariant"])
                if scenario == "runtime_exception":
                    raise RuntimeError("boom " + ("Z" * 400))
                if scenario == "engine_draw":
                    self.done = True
                    self.winner = None
                elif scenario == "exact_max_steps_win":
                    self.done = True
                    self.winner = PlayerId.PLAYER1
                return {}, self.done, {}

        return _FakeSession

    class _FakeAgent:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def select_action_index(self, obs: Any, info: Any) -> int:
            return 0

    monkeypatch.setattr(bm, "BaselineAgent", _FakeAgent)
    monkeypatch.setattr(bm, "_get_deck_lines", lambda dk, cache=None: ["4 Dreepy TWM 128"])

    # empty_actions checked BEFORE select_action_index
    monkeypatch.setattr(bm, "EngineSession", _make_fake_session_cls("empty_actions"))
    r_empty = bm.play_single_game("crustle", "slowking", 0, max_steps=5)
    assert r_empty["outcome"] == "crash"
    assert r_empty["crash_kind"] == "empty_actions"

    # state_check crash records crashing move in last_actions (truncated to 120 chars)
    monkeypatch.setattr(bm, "EngineSession", _make_fake_session_cls("state_check"))
    r_sc = bm.play_single_game("crustle", "slowking", 0, max_steps=5)
    assert r_sc["outcome"] == "crash"
    assert r_sc["crash_kind"] == "state_check"
    assert len(r_sc["last_actions"]) == 1
    assert r_sc["last_actions"][0].startswith("[P1] MOVE_state_check_")
    assert len(r_sc["last_actions"][0]) == bm.MAX_ACTION_LABEL_LEN

    # runtime_exception truncates error_message to 300 and traceback_tail to 1500
    monkeypatch.setattr(bm, "EngineSession", _make_fake_session_cls("runtime_exception"))
    r_rt = bm.play_single_game("crustle", "slowking", 0, max_steps=5)
    assert r_rt["outcome"] == "crash"
    assert r_rt["crash_kind"] == "runtime_exception"
    assert len(r_rt["error_message"]) <= bm.MAX_ERROR_MSG_LEN
    assert len(r_rt["traceback_tail"]) <= bm.MAX_TRACEBACK_TAIL_LEN

    # engine_draw
    monkeypatch.setattr(bm, "EngineSession", _make_fake_session_cls("engine_draw"))
    r_draw = bm.play_single_game("crustle", "slowking", 0, max_steps=5)
    assert r_draw["outcome"] == "engine_draw"
    assert r_draw["winner_deck"] is None

    # exact max_steps termination counts as win (NOT step_cap), and swapped seat maps P1 -> b_win
    monkeypatch.setattr(bm, "EngineSession", _make_fake_session_cls("exact_max_steps_win"))
    r_exact = bm.play_single_game("crustle", "slowking", 1, max_steps=1)
    assert r_exact["outcome"] == "b_win"
    assert r_exact["seat_winner"] == "p1"
    assert r_exact["steps"] == 1

    assert closed_count == 5
    assert elapsed_args and all(sec == 0 for sec in elapsed_args)


def test_matrix_checkpoint_resume_symmetry_caps_and_exports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Fast deterministic synthetic game generator for testing matrix math, resume, caps, and exports
    def _fake_play(
        deck_a: str,
        deck_b: str,
        game_index: int,
        *,
        base_seed: int = 2028,
        ai_level: str = "strong",
        max_steps: int = 1200,
        **kwargs: Any,
    ) -> dict[str, Any]:
        a, b, pk = bm.canonical_pair_key(deck_a, deck_b)
        swapped = (game_index % 2) == 1
        seat_p1, seat_p2 = (b, a) if swapped else (a, b)
        seed = bm.derive_game_seed(base_seed, a, b, game_index)
        if game_index % 4 == 3:
            return {
                "pair_key": pk,
                "deck_a": a,
                "deck_b": b,
                "game_index": game_index,
                "seed": seed,
                "seat_p1": seat_p1,
                "seat_p2": seat_p2,
                "swapped": swapped,
                "outcome": "step_cap",
                "winner_deck": None,
                "seat_winner": None,
                "steps": max_steps,
                "turns": 18,
                "elapsed_seconds": 0.01,
                "crash_kind": None,
                "error_message": None,
                "traceback_tail": None,
                "last_actions": ["[P1] Pass Turn"],
            }
        # Deck A wins games 0 and 2; Deck B wins game 1
        a_wins_game = game_index % 3 != 1
        outcome = "a_win" if a_wins_game else "b_win"
        winner_deck = a if a_wins_game else b
        seat_winner = "p1" if winner_deck == seat_p1 else "p2"
        return {
            "pair_key": pk,
            "deck_a": a,
            "deck_b": b,
            "game_index": game_index,
            "seed": seed,
            "seat_p1": seat_p1,
            "seat_p2": seat_p2,
            "swapped": swapped,
            "outcome": outcome,
            "winner_deck": winner_deck,
            "seat_winner": seat_winner,
            "steps": 40,
            "turns": 6,
            "elapsed_seconds": 0.01,
            "crash_kind": None,
            "error_message": None,
            "traceback_tail": None,
            "last_actions": ["[P1] Attack"],
        }

    monkeypatch.setattr(bm, "play_single_game", _fake_play)

    # 1. Odd games_per_pairing=1 run produces odd-games note and exact 4 artifacts
    s1 = bm.run_benchmark_matrix(
        focus="custom",
        decks=["dragapult_ex_las_vegas", "n_zoroark_ex"],
        games_per_pairing=1,
        ai_level="strong",
        base_seed=2028,
        max_steps=500,
        workers=1,
        run_id="run_resume_test",
        benchmarks_dir=tmp_path,
    )
    run_dir = tmp_path / "run_resume_test"
    assert sorted(p.name for p in run_dir.iterdir()) == [
        "checkpoint.json",
        "matrix.csv",
        "report.md",
        "summary.json",
    ]
    report_1 = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "Odd Games per Pairing" in report_1
    assert s1["totals"]["games"] == 3

    # 2. Config fingerprint mismatch rejected on resume
    with pytest.raises(bm.BenchmarkValidationError, match="fingerprint"):
        bm.run_benchmark_matrix(
            games_per_pairing=4,
            ai_level="basic",
            base_seed=2028,
            max_steps=500,
            resume="run_resume_test",
            benchmarks_dir=tmp_path,
        )

    # 3. Monotonic extension via --resume latest -> 4 games/pairing
    s2 = bm.run_benchmark_matrix(
        games_per_pairing=4,
        ai_level="strong",
        base_seed=2028,
        max_steps=500,
        workers=1,
        resume="latest",
        benchmarks_dir=tmp_path,
    )
    assert s2["run_id"] == "run_resume_test"
    assert s2["totals"]["games"] == 12
    assert s2["totals"]["step_caps"] == 3

    # Exact matrix symmetry & mirror rules
    a_key = "dragapult_ex_las_vegas"
    b_key = "n_zoroark_ex"
    c_ab = s2["matrix"][a_key][b_key]
    c_ba = s2["matrix"][b_key][a_key]
    assert c_ab["wins"] == 2 and c_ab["losses"] == 1
    assert c_ba["wins"] == 1 and c_ba["losses"] == 2
    assert abs((c_ab["decided_win_rate"] + c_ba["decided_win_rate"]) - 1.0) < 1e-5
    assert s2["matrix"][a_key][a_key]["is_mirror"] is True
    assert s2["matrix"][a_key][a_key]["decided_win_rate"] is None
    assert s2["matrix"][a_key][a_key]["seat1_wins"] + s2["matrix"][a_key][a_key]["seat2_wins"] == 3

    # Leaderboard excludes mirrors (each deck played 1 opponent x 4 games = 4 games)
    lb_by_key = {row["deck_key"]: row for row in s2["leaderboard"]}
    assert lb_by_key[a_key]["games"] == 4
    assert lb_by_key[b_key]["games"] == 4

    csv_text = (run_dir / "matrix.csv").read_text(encoding="utf-8")
    assert "MIRROR" in csv_text
    report_2 = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "Core-3 Worlds Prep Spotlight" in report_2
    assert "Full Field Power Rankings" in report_2
    assert "MIR" in report_2
    assert "--repro-p1" in report_2
    assert "Odd Games per Pairing" not in report_2

    # CSV formula injection safety (including leading newline and leading whitespace + formula)
    for risky in ("=SUM(A1)", "+1+1", "-2+3", "@cmd", "\t1", "\r2", "\n=1", "  =SUM(A1)", "\t +1"):
        assert bm._csv_safe(risky) == f"'{risky}"
    assert bm._csv_safe("66.7%") == "66.7%"

    # Sample cap (<=20) and anomaly cap (<=100 + anomalies_truncated=True)
    rec = bm._empty_pairing_record(a_key, b_key, f"{a_key}__vs__{b_key}")
    many_games = [
        {
            "pair_key": rec["pair_key"],
            "deck_a": a_key,
            "deck_b": b_key,
            "game_index": idx,
            "seed": idx,
            "seat_p1": a_key,
            "seat_p2": b_key,
            "swapped": False,
            "outcome": "step_cap",
            "winner_deck": None,
            "seat_winner": None,
            "steps": 100,
            "turns": 10,
            "elapsed_seconds": 0.001,
            "crash_kind": None,
            "error_message": None,
            "traceback_tail": None,
            "last_actions": [],
        }
        for idx in range(115)
    ]
    bm._merge_games_into_pairing(rec, many_games)
    assert len(rec["sample_games"]) == bm.MAX_SAMPLE_GAMES_PER_PAIRING
    assert rec["step_caps"] == 115
    big_summary = bm.build_summary_payload(
        run_id="cap_test",
        created_at="2026-01-01T00:00:00Z",
        updated_at="2026-01-01T00:00:00Z",
        status="completed",
        config={
            "focus": "custom",
            "games_per_pairing": 115,
            "ai_level": "strong",
            "base_seed": 2028,
            "max_steps": 100,
            "workers": 1,
        },
        config_fingerprint="fp",
        planned_pair_keys=[rec["pair_key"]],
        pairings_map={rec["pair_key"]: rec},
        wall_elapsed_seconds=1.0,
    )
    assert len(big_summary["anomalies"]) == bm.MAX_ANOMALIES_PER_RUN
    assert big_summary["totals"]["step_caps"] == 115
    assert big_summary["totals"]["anomalies_truncated"] is True
    assert len(big_summary["high_cap_pairings"]) == 1


def test_workers_2_parity_and_cli_flags(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    s_w1 = bm.run_benchmark_matrix(
        focus="custom",
        decks=["dragapult_ex_las_vegas", "n_zoroark_ex"],
        games_per_pairing=2,
        ai_level="random",
        base_seed=2028,
        max_steps=10,
        workers=1,
        run_id="parity_w1",
        benchmarks_dir=tmp_path,
    )
    s_w2 = bm.run_benchmark_matrix(
        focus="custom",
        decks=["dragapult_ex_las_vegas", "n_zoroark_ex"],
        games_per_pairing=2,
        ai_level="random",
        base_seed=2028,
        max_steps=10,
        workers=2,
        run_id="parity_w2",
        benchmarks_dir=tmp_path,
    )
    assert s_w1["matrix"] == s_w2["matrix"]
    assert s_w1["anomalies"] == s_w2["anomalies"]
    assert s_w1["leaderboard"] == s_w2["leaderboard"]

    # CLI --list-decks
    rc_list = bench_cli.main(["--list-decks"])
    assert rc_list == 0
    out_list = capsys.readouterr().out
    assert "Playable Decks (21):" in out_list
    assert "[CORE-3]" in out_list

    # CLI --repro-p1 / --repro-p2 / --repro-seed
    rc_repro = bench_cli.main(
        [
            "--repro-p1",
            "dragapult_ex_las_vegas",
            "--repro-p2",
            "n_zoroark_ex",
            "--repro-seed",
            "12345",
            "--ai-level",
            "random",
            "--max-steps",
            "10",
        ]
    )
    assert rc_repro == 0
    out_repro = capsys.readouterr().out
    assert "Repro Game Result (seed=12345" in out_repro

    # CLI rejects workers > 2 and repro invalid max-steps cleanly
    rc_bad_w = bench_cli.main(
        [
            "--focus",
            "custom",
            "--decks",
            "crustle",
            "--workers",
            "3",
            "--out-dir",
            str(tmp_path),
        ]
    )
    assert rc_bad_w == 2

    rc_bad_repro = bench_cli.main(
        [
            "--repro-p1",
            "dragapult_ex_las_vegas",
            "--repro-p2",
            "n_zoroark_ex",
            "--repro-seed",
            "12345",
            "--max-steps",
            "0",
        ]
    )
    assert rc_bad_repro == 2


def test_web_benchmark_api_and_hub_ui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Monkeypatch benchmark_matrix.BENCHMARKS_DIR -> works via web_app routes
    monkeypatch.setattr(bm, "BENCHMARKS_DIR", tmp_path)

    status, payload = asyncio.run(_asgi_get("/api/benchmarks"))
    assert status == 200
    assert payload == {"benchmarks": []}

    # Create a real summary + a corrupt run + an oversized run
    good_dir = tmp_path / "run_alpha"
    good_dir.mkdir()
    sample_summary = {
        "schema_version": bm.SCHEMA_VERSION,
        "run_id": "run_alpha",
        "created_at": "2026-12-29T20:00:00Z",
        "updated_at": "2026-12-29T21:00:00Z",
        "status": "completed",
        "config": {"focus": "core", "ai_level": "strong", "games_per_pairing": 4, "base_seed": 2028},
        "totals": {"planned_pairings": 60, "completed_pairings": 60, "games": 240, "step_caps": 0, "crashes": 0},
        "decks": [],
        "matrix": {},
        "pairings": {},
        "anomalies": [],
    }
    (good_dir / "summary.json").write_text(json.dumps(sample_summary), encoding="utf-8")

    corrupt_dir = tmp_path / "run_corrupt"
    corrupt_dir.mkdir()
    (corrupt_dir / "summary.json").write_text("{not valid json", encoding="utf-8")

    malformed_dir = tmp_path / "run_malformed_types"
    malformed_dir.mkdir()
    (malformed_dir / "summary.json").write_text(
        json.dumps({"config": "bad", "totals": []}),
        encoding="utf-8",
    )

    status, payload = asyncio.run(_asgi_get("/api/benchmarks"))
    assert status == 200
    assert [r["run_id"] for r in payload["benchmarks"]] == ["run_alpha"]

    # 200 valid
    status, payload = asyncio.run(_asgi_get("/api/benchmarks/run_alpha"))
    assert status == 200
    assert payload["run_id"] == "run_alpha"

    # 404 missing
    status, _ = asyncio.run(_asgi_get("/api/benchmarks/run_does_not_exist"))
    assert status == 404

    # 422 corrupt JSON
    status, _ = asyncio.run(_asgi_get("/api/benchmarks/run_corrupt"))
    assert status == 422

    # 400 invalid run_id (reserved Windows name + traversal + direct call)
    status, _ = asyncio.run(_asgi_get("/api/benchmarks/CON"))
    assert status == 400
    status, _ = asyncio.run(_asgi_get("/api/benchmarks/" + quote("bad..id", safe="")))
    assert status == 400
    with pytest.raises(HTTPException) as exc_400:
        web_app.api_get_benchmark("../etc/passwd")
    assert exc_400.value.status_code == 400

    # Monkeypatching web_app.BENCHMARKS_DIR directly also works cleanly
    other_dir = tmp_path / "alt_root"
    other_dir.mkdir()
    monkeypatch.setattr(web_app, "BENCHMARKS_DIR", other_dir)
    assert web_app.api_list_benchmarks() == {"benchmarks": []}

    # Hub HTML & JS security/UI smoke checks
    hub_html = web_app.hub_page()
    assert "Matchup Matrix" in hub_html
    assert 'id="selBenchmarkRun"' in hub_html
    assert 'id="matrixTableWrap"' in hub_html
    assert "/static/hub.js?v=2" in hub_html

    hub_js = (ROOT / "src" / "web" / "static" / "hub.js").read_text(encoding="utf-8")
    assert ".replace(/'/g" in hub_js and "#39;" in hub_js
    assert "encodeURIComponent(runId)" in hub_js
    assert "onclick=" not in hub_js
    assert "Reproduce Game #0:" not in hub_js
    assert "safeTokenRe" in hub_js


def test_sweep_regression_academy_at_night_no_infinite_loop() -> None:
    res = bm.play_single_game(
        "slowking",
        "talonflame_dusknoir",
        game_index=0,
        ai_level="strong",
        max_steps=1200,
        explicit_seed=546157559,
        force_seat_order=("slowking", "talonflame_dusknoir"),
    )
    assert res["outcome"] not in ("step_cap", "crash")
    assert res["outcome"] in ("a_win", "b_win", "engine_draw")

