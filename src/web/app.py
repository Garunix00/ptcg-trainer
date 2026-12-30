from __future__ import annotations

import html
import json
import mimetypes

mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/webp", ".webp")
import re
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ai import benchmark_matrix as _benchmark_matrix
from src.ai.benchmark_matrix import (
    BenchmarkCorruptError,
    BenchmarkValidationError,
    list_benchmark_runs,
    load_benchmark_summary,
)
from src.coach.prize_map import PokemonSlot, evaluate_board_denial
from src.coach.threat_estimator import estimate_opponent_threats
from src.deck_io.importer import (
    check_entries_legality,
    ocr_image_to_entries,
    parse_tcglive_text,
    validate_deck_for_play,
)
from src.deck_io.storage import (
    list_positions,
    list_saved_decks,
    list_replays,
    load_board_position,
    save_board_position,
    save_confirmed_deck,
    save_game_replay,
)
from src.deck_io.formats import check_deck_text_for_format, list_formats, load_format_meta
from src.engine_adapter.position_builder import get_editor_catalog
from src.web.session_manager import WebMatchManager, get_card_details

app = FastAPI(title="PTCG Trainer Local UI")

CACHE_DIR = ROOT / "data" / "tcgdex_cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)
_DEFAULT_BENCHMARKS_DIR = _benchmark_matrix.BENCHMARKS_DIR
BENCHMARKS_DIR = _DEFAULT_BENCHMARKS_DIR
STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)

app.mount("/cards-img", StaticFiles(directory=str(CACHE_DIR)), name="cards-img")
@app.get("/static/app.js")
def serve_app_js() -> Response:
    js_file = STATIC_DIR / "app.js"
    return Response(
        content=js_file.read_text(encoding="utf-8"),
        media_type="application/javascript; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/static/styles.css")
def serve_styles_css() -> Response:
    css_file = STATIC_DIR / "styles.css"
    return Response(
        content=css_file.read_text(encoding="utf-8"),
        media_type="text/css; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )

@app.get("/static/editor.js")
def serve_editor_js() -> Response:
    js_file = STATIC_DIR / "editor.js"
    return Response(
        content=js_file.read_text(encoding="utf-8"),
        media_type="application/javascript; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/static/editor.css")
def serve_editor_css() -> Response:
    css_file = STATIC_DIR / "editor.css"
    return Response(
        content=css_file.read_text(encoding="utf-8"),
        media_type="text/css; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )

@app.get("/static/hub.js")
def serve_hub_js() -> Response:
    js_file = STATIC_DIR / "hub.js"
    return Response(
        content=js_file.read_text(encoding="utf-8"),
        media_type="application/javascript; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

match_manager = WebMatchManager()


class NewMatchRequest(BaseModel):
    player_deck: str = "mega_lucario_hariyama_las_vegas"
    opp_deck: str = "dragapult_ex_las_vegas"
    mode: str = "coaching"
    ai_level: str = "strong"
    bo3: bool = False
    hide_odds: bool = False
    seed: int | None = None


class ActionRequest(BaseModel):
    action_index: int
    elapsed_seconds: int = 2


class ToggleOddsRequest(BaseModel):
    hide_odds: bool


def _safe_upload_name(filename: str | None) -> str:
    base = Path(filename or "upload.png").name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return cleaned[:80] or "upload.png"


def _render_review_form(entries: list, heading: str, raw_text: str | None = None) -> str:
    rows = []
    for idx, e in enumerate(entries):
        safe_name = html.escape(e.name, quote=True)
        safe_set = html.escape(e.set_code, quote=True)
        safe_num = html.escape(e.number, quote=True)
        safe_cat = html.escape(e.catalog_status, quote=True)
        safe_eng = html.escape(e.engine_status, quote=True)
        safe_status = html.escape(e.status, quote=True)
        rows.append(
            f"<tr>"
            f"<td><input type='checkbox' name='confirm' value='{idx}'/></td>"
            f"<td>{e.qty}<input type='hidden' name='qty_{idx}' value='{e.qty}'/></td>"
            f"<td>{safe_name}<input type='hidden' name='name_{idx}' value='{safe_name}'/></td>"
            f"<td>{safe_set} {safe_num}"
            f"<input type='hidden' name='set_{idx}' value='{safe_set}'/>"
            f"<input type='hidden' name='num_{idx}' value='{safe_num}'/></td>"
            f"<td><b>{safe_cat}</b><input type='hidden' name='catalog_status_{idx}' value='{safe_cat}'/></td>"
            f"<td><b>{safe_eng}</b><input type='hidden' name='engine_status_{idx}' value='{safe_eng}'/>"
            f"<input type='hidden' name='status_{idx}' value='{safe_status}'/></td>"
            f"</tr>"
        )
    raw_block = f"<pre>{html.escape(raw_text)}</pre>" if raw_text else ""
    table_rows = "".join(rows) or "<tr><td colspan='6'>No cards parsed.</td></tr>"
    return f"""
    <html><body style="font-family:sans-serif;max-width:960px;margin:24px auto;">
      <h3>{html.escape(heading)}</h3>
      {raw_block}
      <form action="/confirm-deck" method="post">
        <label><b>Deck name:</b>
          <input type="text" name="deck_name" value="dragapult_ex_confirmed" required/>
        </label>
        <input type="hidden" name="row_count" value="{len(entries)}"/>
        <br/><br/>
        <button type="button" onclick="document.querySelectorAll('input[name=confirm]').forEach(c => c.checked = true)">Select All</button>
        <button type="button" onclick="document.querySelectorAll('input[name=confirm]').forEach(c => c.checked = false)">Clear All</button>
        <br/><br/>
        <table border="1" cellpadding="6" cellspacing="0">
          <tr>
            <th>OK</th>
            <th>Qty</th>
            <th>Card</th>
            <th>Set/Num</th>
            <th>Catalog Legality</th>
            <th>Engine Status</th>
          </tr>
          {table_rows}
        </table>
        <br/>
        <button type="submit">Validate & Save Playable Deck</button>
      </form>
      <br/><a href="/tools">Back to Deck Tools</a> | <a href="/">Play Match UI</a>
    </body></html>
    """


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    index_file = STATIC_DIR / "index.html"
    if index_file.exists():
        return index_file.read_text(encoding="utf-8")
    return tools_page()


@app.get("/tools", response_class=HTMLResponse)
def tools_page() -> str:
    imgs = sorted(p.name for p in CACHE_DIR.glob("*.webp"))[:12]
    img_html = "".join(
        f'<div style="display:inline-block;margin:4px;text-align:center;">'
        f'<img src="/cards-img/{name}" width="110" alt="{name}"/><br/><small>{name}</small></div>'
        for name in imgs
    ) or "<p>No cached images yet. Run scripts/cache_stage2_images.py to download Stage 2 art.</p>"

    sample_pm = evaluate_board_denial(
        your_prizes_left=4,
        opp_prizes_left=3,
        your_board=[
            PokemonSlot("Mega Lucario ex", 340, 6, 3, True),
            PokemonSlot("Riolu", 70, 1, 1, False),
        ],
        opp_board=[
            PokemonSlot("Dragapult ex", 320, 12, 2, True),
            PokemonSlot("Drakloak", 90, 0, 1, False),
        ],
    )
    threats = estimate_opponent_threats(3, "Dragapult ex", 1, 0, 280, 1, 6)
    positions = ", ".join(list_positions()) or "none saved yet"
    saved_decks = ", ".join(list_saved_decks()) or "none saved yet"

    return f"""
    <html><body style="font-family:sans-serif;max-width:960px;margin:24px auto;">
      <p><a href="/"><b>&larr; Back to Playable Match Table</b></a></p>
      <h2>PTCG Trainer - Deck Import & Tools (Offline)</h2>
      <p><b>Saved positions:</b> {positions}</p>
      <p><b>Playable confirmed decks:</b> {saved_decks}</p>
      <h3>Cached Card Images (Sample)</h3>
      <div>{img_html}</div>
      <h3>Prize-Map & Threat Coach Snapshot (Demo Data)</h3>
      <pre>{json.dumps({"prize_map": sample_pm, "threat_reliability": threats["reliability"], "threats": [t.__dict__ for t in threats["threats"]]}, indent=2)}</pre>
      <h3>Import TCG Live Decklist (Confirm Every Card)</h3>
      <form action="/import-deck" method="post">
        <textarea name="deck_text" rows="8" cols="70" placeholder="4 Dreepy TWM 128
3 Dragapult ex TWM 130"></textarea><br/>
        <button type="submit">Parse & Review Legality</button>
      </form>
      <h3>Import Decklist Image (Offline OCR -> Confirm Every Card)</h3>
      <form action="/import-ocr" method="post" enctype="multipart/form-data">
        <input type="file" name="file" accept="image/*" required/>
        <button type="submit">Run Offline OCR</button>
      </form>
      <h3>Save Custom Board Position</h3>
      <form action="/save-position" method="post">
        <input name="name" value="lucario_vs_dragapult_midgame" required/>
        <input name="your_prizes" type="number" value="4" min="0" max="6"/>
        <input name="opp_prizes" type="number" value="3" min="0" max="6"/>
        <button type="submit">Save Position</button>
      </form>
    </body></html>
    """


@app.get("/api/meta")
def api_meta() -> dict[str, Any]:
    return match_manager.get_meta()


@app.get("/api/card/info")
def api_card_info(name: str = "", set_code: str = "", number: str = "") -> dict[str, Any]:
    return get_card_details(name=name, set_code=set_code, number=number)


@app.get("/api/match/state")
def api_match_state() -> dict[str, Any]:
    return match_manager.build_state_payload()


@app.post("/api/match/new")
def api_new_match(req: NewMatchRequest) -> dict[str, Any]:
    try:
        return match_manager.start_match(
            player_deck=req.player_deck,
            opp_deck=req.opp_deck,
            mode=req.mode,
            ai_level=req.ai_level,
            bo3=req.bo3,
            hide_odds=req.hide_odds,
            seed=req.seed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/match/action")
def api_match_action(req: ActionRequest) -> dict[str, Any]:
    try:
        return match_manager.step_human_action(
            action_index=req.action_index,
            elapsed_seconds=req.elapsed_seconds,
        )
    except (IndexError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/match/coach")
def api_match_coach() -> dict[str, Any]:
    try:
        return match_manager.ask_coach()
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/match/undo")
def api_match_undo() -> dict[str, Any]:
    try:
        return match_manager.undo()
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/match/review")
def api_match_review() -> dict[str, Any]:
    try:
        return match_manager.get_postgame_review()
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/match/toggle-odds")
def api_toggle_odds(req: ToggleOddsRequest) -> dict[str, Any]:
    return match_manager.toggle_odds(req.hide_odds)


@app.post("/api/match/save-replay")
def api_save_replay() -> dict[str, Any]:
    try:
        return match_manager.save_replay()
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/match/next-game")
def api_next_game() -> dict[str, Any]:
    try:
        return match_manager.start_next_bo3_game()
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/import-deck", response_class=HTMLResponse)
def import_deck(deck_text: str = Form(...)) -> str:
    fmt_path = ROOT / "config" / "formats" / "standard_2026_27.json"
    entries = check_entries_legality(parse_tcglive_text(deck_text), fmt_path)
    return _render_review_form(entries, "Confirm Every Card Before Deck Use")


@app.post("/import-ocr", response_class=HTMLResponse)
async def import_ocr(file: UploadFile = File(...)) -> str:
    safe_file = _safe_upload_name(file.filename)
    tmp_path = ROOT / "data" / "saved_games" / f"ocr_{safe_file}"
    tmp_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path.write_bytes(await file.read())
    entries, raw_text = ocr_image_to_entries(tmp_path)
    fmt_path = ROOT / "config" / "formats" / "standard_2026_27.json"
    checked = check_entries_legality(entries, fmt_path)
    return _render_review_form(checked, "OCR Review - Confirm Every Card", raw_text=raw_text)


@app.post("/confirm-deck", response_class=HTMLResponse)
async def confirm_deck(request: Request) -> str:
    form = await request.form()
    deck_name = str(form.get("deck_name", "confirmed_deck"))
    selected = set(form.getlist("confirm"))
    row_count = int(form.get("row_count", 0))

    confirmed_cards = []
    for idx in range(row_count):
        if str(idx) not in selected:
            continue
        confirmed_cards.append(
            {
                "qty": int(form.get(f"qty_{idx}", 0)),
                "name": str(form.get(f"name_{idx}", "")),
                "set_code": str(form.get(f"set_{idx}", "")),
                "number": str(form.get(f"num_{idx}", "")),
                "catalog_status": str(form.get(f"catalog_status_{idx}", "NOT_IN_POOL")),
                "engine_status": str(form.get(f"engine_status_{idx}", "NOT_IMPLEMENTED")),
                "status": str(form.get(f"status_{idx}", "UNVERIFIED")),
                "confirmed": True,
            }
        )

    if not confirmed_cards:
        return (
            "<html><body style='font-family:sans-serif;max-width:720px;margin:24px auto;'>"
            "<h3>No cards checked</h3>"
            "<p>Check at least one card before validating.</p>"
            "<a href='/tools'>Back</a></body></html>"
        )

    ok, blocked, errors = validate_deck_for_play(confirmed_cards)
    if not ok:
        err_items = "".join(f"<li>{html.escape(err)}</li>" for err in errors)
        blocked_rows = "".join(
            f"<tr><td>{b['qty']}</td><td>{html.escape(b['name'])}</td>"
            f"<td>{html.escape(b['set_code'])} {html.escape(b['number'])}</td>"
            f"<td><b>{html.escape(b['reason'])}</b></td></tr>"
            for b in blocked
        )
        return (
            "<html><body style='font-family:sans-serif;max-width:860px;margin:24px auto;'>"
            "<h3>Deck Blocked From Play (Unfinished / Unverified Cards)</h3>"
            f"<ul>{err_items}</ul>"
            "<table border='1' cellpadding='6' cellspacing='0'>"
            "<tr><th>Qty</th><th>Card</th><th>Set/Num</th><th>Blocking Reason</th></tr>"
            f"{blocked_rows}</table><br/><a href='/tools'>Back</a></body></html>"
        )

    path = save_confirmed_deck(deck_name, confirmed_cards)
    total = sum(c["qty"] for c in confirmed_cards)
    return (
        "<html><body style='font-family:sans-serif;max-width:720px;margin:24px auto;'>"
        "<h3>Playable Deck Saved</h3>"
        f"<p>Saved <b>{len(confirmed_cards)}</b> verified lines (<b>{total}</b> total cards) to:<br/>"
        f"<code>{html.escape(str(path))}</code></p>"
        "<a href='/tools'>Back</a> | <a href='/'>Play Match UI</a></body></html>"
    )


@app.post("/save-position", response_class=HTMLResponse)
def save_position(name: str = Form(...), your_prizes: int = Form(...), opp_prizes: int = Form(...)) -> str:
    path = save_board_position(name, {"your_prizes_left": your_prizes, "opp_prizes_left": opp_prizes})
    save_game_replay(name, {"position_file": str(path), "note": "Position snapshot"})
    return f"<p>Saved position to <code>{html.escape(str(path))}</code>. <a href='/tools'>Back</a></p>"


class EditorAnalyzeRequest(BaseModel):
    spec: dict[str, Any]
    hide_odds: bool = False


class EditorSaveRequest(BaseModel):
    name: str
    spec: dict[str, Any]


class EditorPlayRequest(BaseModel):
    spec: dict[str, Any]
    mode: str = "coaching"
    ai_level: str = "strong"
    hide_odds: bool = False
    seed: int | None = None


@app.get("/editor", response_class=HTMLResponse)
def editor_page() -> str:
    ed_file = STATIC_DIR / "editor.html"
    if ed_file.exists():
        return ed_file.read_text(encoding="utf-8")
    return "<h3>Editor frontend missing.</h3>"


@app.get("/api/editor/catalog")
def api_editor_catalog() -> dict[str, Any]:
    cat = get_editor_catalog()
    cat["saved_positions"] = list_positions()
    return cat


@app.get("/api/editor/position/{name}")
def api_editor_load_position(name: str) -> dict[str, Any]:
    try:
        data = load_board_position(name)
        return {"name": name, "spec": data}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/editor/analyze")
def api_editor_analyze(req: EditorAnalyzeRequest) -> dict[str, Any]:
    try:
        return match_manager.analyze_position(req.spec, hide_odds=req.hide_odds)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/editor/save")
def api_editor_save(req: EditorSaveRequest) -> dict[str, Any]:
    try:
        # Validate against real StateChecker before saving!
        match_manager.analyze_position(req.spec, hide_odds=True)
        path = save_board_position(req.name, req.spec)
        return {
            "saved": True,
            "name": path.stem,
            "path": str(path),
            "saved_positions": list_positions(),
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/editor/play")
def api_editor_play(req: EditorPlayRequest) -> dict[str, Any]:
    try:
        return match_manager.start_from_position(
            spec=req.spec,
            mode=req.mode,
            ai_level=req.ai_level,
            hide_odds=req.hide_odds,
            seed=req.seed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class FormatSelectRequest(BaseModel):
    format_id: str = "standard_2026_27"


class FormatDeckCheckRequest(BaseModel):
    format_id: str = "standard_2026_27"
    deck_text: str


class ReplayStepRequest(BaseModel):
    filename: str
    step_index: int = 0


class ReplayResumeRequest(BaseModel):
    filename: str
    step_index: int | None = None
    mode: str = "coaching"
    ai_level: str = "strong"
    hide_odds: bool = False


@app.get("/hub", response_class=HTMLResponse)
def hub_page() -> str:
    hub_file = STATIC_DIR / "hub.html"
    if hub_file.exists():
        return hub_file.read_text(encoding="utf-8")
    return "<h3>Hub frontend missing.</h3>"


@app.get("/api/formats")
def api_formats() -> dict[str, Any]:
    return {
        "active_format_id": match_manager.active_format_id,
        "active_format": load_format_meta(match_manager.active_format_id),
        "formats": list_formats(),
    }


@app.post("/api/formats/select")
def api_select_format(req: FormatSelectRequest) -> dict[str, Any]:
    try:
        meta = match_manager.set_active_format(req.format_id)
        return {"active_format_id": meta["format_id"], "active_format": meta}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/formats/check-deck")
def api_check_deck_format(req: FormatDeckCheckRequest) -> dict[str, Any]:
    try:
        return check_deck_text_for_format(req.deck_text, format_id=req.format_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/replays")
def api_list_replays() -> dict[str, Any]:
    return {"replays": list_replays()}


@app.post("/api/replays/step")
def api_replay_step(req: ReplayStepRequest) -> dict[str, Any]:
    try:
        return match_manager.inspect_replay_step(req.filename, step_index=req.step_index)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/replays/resume")
def api_replay_resume(req: ReplayResumeRequest) -> dict[str, Any]:
    try:
        return match_manager.resume_from_replay(
            req.filename,
            step_index=req.step_index,
            mode=req.mode,
            ai_level=req.ai_level,
            hide_odds=req.hide_odds,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _active_benchmarks_dir() -> Path:
    if BENCHMARKS_DIR != _DEFAULT_BENCHMARKS_DIR:
        return BENCHMARKS_DIR
    return _benchmark_matrix.BENCHMARKS_DIR


@app.get("/api/benchmarks")
def api_list_benchmarks() -> dict[str, Any]:
    return {"benchmarks": list_benchmark_runs(_active_benchmarks_dir())}


@app.get("/api/benchmarks/{run_id}")
def api_get_benchmark(run_id: str) -> dict[str, Any]:
    try:
        return load_benchmark_summary(run_id, _active_benchmarks_dir())
    except BenchmarkValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except BenchmarkCorruptError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
