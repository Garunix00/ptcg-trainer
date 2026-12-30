let activeFormatId = "standard_2026_27";
let formatsList = [];
let currentReplayFile = "";
let currentStep = 0;
let totalSteps = 0;
let currentBenchmarkSummary = null;
let selectedMatrixCell = null;
let selectedMatrixTd = null;

function setStatus(msg, isError) {
  const el = document.getElementById("hubStatus");
  if (!el) return;
  el.textContent = msg || "";
  el.style.color = isError ? "#fca5a5" : "#86efac";
}

function escapeHtml(str) {
  return String(str == null ? "" : str)
    .replace(/&/g, "\x26amp;")
    .replace(/</g, "\x26lt;")
    .replace(/>/g, "\x26gt;")
    .replace(/"/g, "\x26quot;")
    .replace(/'/g, "\x26#39;");
}

async function apiPost(url, payload) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload || {}),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || ("HTTP " + res.status));
  return data;
}

function renderFormats() {
  const wrap = document.getElementById("fmtCards");
  wrap.textContent = "";
  for (const f of formatsList) {
    const isAct = f.format_id === activeFormatId;
    const marks = (f.legal_regulation_marks || []).join(", ");
    const card = document.createElement("div");
    card.className = "fmt-card" + (isAct ? " active" : "");
    card.addEventListener("click", () => selectFormat(f.format_id));

    const topRow = document.createElement("div");
    topRow.style.display = "flex";
    topRow.style.justifyContent = "space-between";
    topRow.style.alignItems = "center";
    topRow.style.gap = "6px";
    topRow.style.marginBottom = "5px";

    const badge = document.createElement("span");
    badge.className = "badge badge-" + String(f.status || "");
    badge.textContent = String(f.status || "");

    const marksEl = document.createElement("span");
    marksEl.style.fontSize = "11px";
    marksEl.style.color = "#94a3b8";
    marksEl.textContent = "Marks: " + marks;

    topRow.appendChild(badge);
    topRow.appendChild(marksEl);

    const title = document.createElement("div");
    title.style.fontWeight = "700";
    title.style.fontSize = "13px";
    title.style.marginBottom = "4px";
    title.textContent = String(f.name || "");

    const notes = document.createElement("div");
    notes.style.fontSize = "11.5px";
    notes.style.color = "#94a3b8";
    notes.textContent = String(f.notes || "");

    card.appendChild(topRow);
    card.appendChild(title);
    card.appendChild(notes);
    wrap.appendChild(card);
  }

  const cur = formatsList.find((f) => f.format_id === activeFormatId);
  const tagEl = document.getElementById("activeFmtTag");
  tagEl.textContent = "";
  if (cur) {
    const curBadge = document.createElement("span");
    curBadge.className = "badge badge-" + String(cur.status || "");
    curBadge.textContent = String(cur.name || "");
    tagEl.appendChild(curBadge);
  }
}

async function selectFormat(fid) {
  try {
    await apiPost("/api/formats/select", { format_id: fid });
    activeFormatId = fid;
    renderFormats();
    setStatus("Switched active format to " + fid, false);
    if (document.getElementById("txtDeck").value.trim()) {
      await checkDeck();
    }
  } catch (err) {
    setStatus("Format error: " + err.message, true);
  }
}

async function checkDeck() {
  const text = document.getElementById("txtDeck").value.trim();
  if (!text) return;
  try {
    const res = await apiPost("/api/formats/check-deck", {
      format_id: activeFormatId,
      deck_text: text,
    });
    document.getElementById("deckSummary").textContent =
      res.total_cards + " cards | " + res.playable_lines + "/" + res.line_count + " lines engine-playable";
    const rows = res.entries
      .map((e) => {
        const cCls = e.catalog_status.startsWith("LEGAL") ? "st-ok" : e.catalog_status.includes("PREVIEW") ? "st-warn" : "st-bad";
        const eCls = e.engine_status === "ENGINE_VERIFIED" ? "st-ok" : e.engine_status === "SPEC_ONLY" ? "st-warn" : "st-bad";
        return `
          <tr>
            <td>${e.qty}</td>
            <td><b>${escapeHtml(e.name)}</b></td>
            <td>${escapeHtml(e.set_code)} ${escapeHtml(e.number)}</td>
            <td class="${cCls}">${escapeHtml(e.catalog_status)}</td>
            <td class="${eCls}">${escapeHtml(e.engine_status)}</td>
          </tr>
        `;
      })
      .join("");
    document.getElementById("deckResults").innerHTML = `
      <table class="chk">
        <thead><tr><th>Qty</th><th>Card</th><th>Set</th><th>Format Legality</th><th>Engine Status</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    `;
  } catch (err) {
    setStatus("Deck check error: " + err.message, true);
  }
}

async function refreshReplays() {
  const res = await (await fetch("/api/replays")).json();
  const sel = document.getElementById("selReplay");
  const list = res.replays || [];
  if (!list.length) {
    sel.innerHTML = `<option value="">(no saved replays yet - click Save Replay during a match)</option>`;
    return;
  }
  sel.innerHTML = list
    .map((r) => `<option value="${escapeHtml(r.filename)}">${escapeHtml(r.filename)} (${r.step_count} steps | ${escapeHtml(r.deck1_name)} vs ${escapeHtml(r.deck2_name)})</option>`)
    .join("");
}

function fmtMonList(mons) {
  if (!mons || !mons.length) return "<span style='color:#64748b;'>Empty</span>";
  return mons
    .map((m) => {
      const eList = Array.isArray(m.energy) ? m.energy : [];
      const eStr = eList.length ? ", " + eList.map(escapeHtml).join("/") : "";
      return `<b>${escapeHtml(m.name)}</b> (${Number(m.hp)}/${Number(m.max_hp)} HP${eStr})`;
    })
    .join(" | ");
}

async function inspectStep(stepIdx) {
  if (!currentReplayFile) return;
  try {
    const res = await apiPost("/api/replays/step", {
      filename: currentReplayFile,
      step_index: stepIdx,
    });
    currentStep = res.step_index;
    totalSteps = res.total_steps;
    const rng = document.getElementById("rngStep");
    rng.max = String(totalSteps);
    rng.value = String(currentStep);
    document.getElementById("lblStep").textContent = currentStep + " / " + totalSteps;
    document.getElementById("replayControls").style.display = "block";

    const stad = res.stadium.length ? res.stadium[0].name : "None";
    const lastTxt = res.last_action ? res.last_action.action_label : "Initial setup";
    const recentHtml = (res.recent_steps || [])
      .map((s) => `<div style="font-family:Consolas,monospace;font-size:11px;color:#cbd5e1;">[P${s.acting_player}] ${escapeHtml(s.action_label)}</div>`)
      .join("");

    document.getElementById("replayBoard").innerHTML = `
      <div style="margin-bottom:6px;color:#7dd3fc;"><b>Turn ${res.turn_number}</b> \u00b7 Stadium: <b>${escapeHtml(stad)}</b> \u00b7 Last Move: ${escapeHtml(lastTxt)}</div>
      <div><b>Opp Active:</b> ${fmtMonList(res.opponent.active)}</div>
      <div style="margin-top:3px;"><b>Opp Bench:</b> ${fmtMonList(res.opponent.bench)}</div>
      <div style="margin-top:3px;color:#94a3b8;font-size:11.5px;">Opp Prizes: ${res.opponent.prize_count} | Hand: ${res.opponent.hand_count} | Deck: ${res.opponent.deck_count} | Discard: ${res.opponent.discard_count}</div>
      <hr style="border-color:#293548;margin:8px 0;" />
      <div><b>Your Active:</b> ${fmtMonList(res.self.active)}</div>
      <div style="margin-top:3px;"><b>Your Bench:</b> ${fmtMonList(res.self.bench)}</div>
      <div style="margin-top:3px;color:#94a3b8;font-size:11.5px;">Your Prizes: ${res.self.prize_count} | Hand: ${res.self.hand_count} | Deck: ${res.self.deck_count} | Discard: ${res.self.discard_count}</div>
      <div style="margin-top:8px;padding-top:6px;border-top:1px solid #293548;"><b>Recent Steps:</b>${recentHtml || "<div style='color:#64748b;'>Start of game</div>"}</div>
    `;
  } catch (err) {
    setStatus("Replay error: " + err.message, true);
  }
}

async function resumeReplay() {
  if (!currentReplayFile) return;
  const modeEl = document.getElementById("selReplayMode");
  const aiEl = document.getElementById("selReplayAiLevel");
  const mode = modeEl ? modeEl.value : "coaching";
  const aiLevel = aiEl ? aiEl.value : "strong";
  try {
    await apiPost("/api/replays/resume", {
      filename: currentReplayFile,
      step_index: currentStep,
      mode,
      ai_level: aiLevel,
      hide_odds: false,
    });
    window.location.href = "/";
  } catch (err) {
    setStatus("Resume error: " + err.message, true);
  }
}

function fmtWinRate(rate, naText) {
  if (rate == null || Number.isNaN(Number(rate))) return naText || "\u2014";
  return (Number(rate) * 100).toFixed(1) + "%";
}

function makeEl(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text != null) el.textContent = String(text);
  return el;
}

async function refreshBenchmarks() {
  const sel = document.getElementById("selBenchmarkRun");
  const badge = document.getElementById("benchmarkBadge");
  if (!sel) return true;
  try {
    const res = await fetch("/api/benchmarks");
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || ("HTTP " + res.status));
    const runs = Array.isArray(data.benchmarks) ? data.benchmarks : [];
    sel.textContent = "";
    if (!runs.length) {
      const opt = makeEl("option", "", "(no benchmark runs yet \u2014 run scripts/bench_stage5_matrix.py)");
      opt.value = "";
      sel.appendChild(opt);
      currentBenchmarkSummary = null;
      selectedMatrixCell = null;
      selectedMatrixTd = null;
      if (badge) badge.textContent = "0 runs found";
      renderEmptyBenchmarkState();
      return true;
    }
    for (const r of runs) {
      const opt = document.createElement("option");
      opt.value = String(r.run_id || "");
      opt.textContent =
        String(r.run_id || "") +
        " (" +
        String(r.focus || "?") +
        " | " +
        String(r.ai_level || "?") +
        " | " +
        String(r.games || 0) +
        "g | caps:" +
        String(r.step_caps || 0) +
        " | crash:" +
        String(r.crashes || 0) +
        ")";
      sel.appendChild(opt);
    }
    if (badge) badge.textContent = runs.length + " run" + (runs.length === 1 ? "" : "s") + " available";
    return await loadBenchmarkRun(runs[0].run_id);
  } catch (err) {
    if (badge) badge.textContent = "Error loading runs";
    setStatus("Benchmark list error: " + err.message, true);
    return false;
  }
}

function renderEmptyBenchmarkState() {
  const meta = document.getElementById("benchmarkMeta");
  const spot = document.getElementById("coreSpotlight");
  const wrap = document.getElementById("matrixTableWrap");
  const insp = document.getElementById("pairingInspector");
  if (meta) meta.style.display = "none";
  if (spot) spot.textContent = "";
  if (insp) insp.style.display = "none";
  if (wrap) {
    wrap.textContent = "";
    const msg = makeEl(
      "div",
      "",
      "No completed benchmark runs in data/benchmarks/. Run: python scripts/bench_stage5_matrix.py --focus core --games-per-pairing 4"
    );
    msg.style.padding = "12px";
    msg.style.color = "#94a3b8";
    wrap.appendChild(msg);
  }
}

async function loadBenchmarkRun(runId) {
  if (!runId) {
    renderEmptyBenchmarkState();
    return true;
  }
  try {
    const res = await fetch("/api/benchmarks/" + encodeURIComponent(runId));
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || ("HTTP " + res.status));
    currentBenchmarkSummary = data;
    selectedMatrixCell = null;
    selectedMatrixTd = null;
    renderBenchmarkView();
    return true;
  } catch (err) {
    setStatus("Benchmark load error: " + err.message, true);
    return false;
  }
}

function renderCoreSpotlight(summary) {
  const spotWrap = document.getElementById("coreSpotlight");
  if (!spotWrap) return;
  spotWrap.textContent = "";
  const items = Array.isArray(summary.core_spotlight) ? summary.core_spotlight : [];
  for (const sp of items) {
    const card = makeEl("div", "core-card");
    card.appendChild(makeEl("div", "core-card-title", sp.label || sp.deck_key));

    const statLine = makeEl(
      "div",
      "",
      "Decided WR: " +
        fmtWinRate(sp.decided_win_rate) +
        " (" +
        String(sp.wins || 0) +
        "-" +
        String(sp.losses || 0) +
        " in " +
        String(sp.games || 0) +
        " non-mirror g)"
    );
    statLine.style.marginBottom = "4px";
    card.appendChild(statLine);

    const bestText = (sp.best_matchups || [])
      .map((m) => String(m.opponent_short || m.opponent) + " " + fmtWinRate(m.decided_win_rate))
      .join(", ");
    const worstText = (sp.worst_matchups || [])
      .map((m) => String(m.opponent_short || m.opponent) + " " + fmtWinRate(m.decided_win_rate))
      .join(", ");

    const bestEl = makeEl("div", "", "Best: " + (bestText || "\u2014"));
    bestEl.style.color = "#86efac";
    bestEl.style.fontSize = "11.5px";
    card.appendChild(bestEl);

    const worstEl = makeEl("div", "", "Worst: " + (worstText || "\u2014"));
    worstEl.style.color = "#fca5a5";
    worstEl.style.fontSize = "11.5px";
    card.appendChild(worstEl);

    spotWrap.appendChild(card);
  }
}

function renderMatrixTable(summary) {
  const wrap = document.getElementById("matrixTableWrap");
  if (!wrap) return;
  wrap.textContent = "";

  const allDecks = Array.isArray(summary.decks) ? summary.decks : [];
  const filterVal = String((document.getElementById("txtMatrixFilter") || {}).value || "")
    .trim()
    .toLowerCase();
  const coreOnly = Boolean((document.getElementById("chkCoreOnly") || {}).checked);

  const rowDecks = allDecks.filter((d) => {
    if (coreOnly && !d.is_core) return false;
    if (!filterVal) return true;
    return (
      String(d.key || "").toLowerCase().includes(filterVal) ||
      String(d.label || "").toLowerCase().includes(filterVal) ||
      String(d.short || "").toLowerCase().includes(filterVal)
    );
  });
  const colDecks = allDecks;

  if (!rowDecks.length) {
    const empty = makeEl("div", "", "No decks match the current filter.");
    empty.style.padding = "12px";
    empty.style.color = "#94a3b8";
    wrap.appendChild(empty);
    return;
  }

  const table = makeEl("table", "mtx-table");
  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  headRow.appendChild(makeEl("th", "", "Row vs Col (Decided WR)"));
  for (const cd of colDecks) {
    const th = makeEl("th", "", cd.short || cd.key);
    th.title = String(cd.label || cd.key);
    headRow.appendChild(th);
  }
  thead.appendChild(headRow);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  const matrix = summary.matrix || {};

  for (const rd of rowDecks) {
    const tr = document.createElement("tr");
    const rowTh = makeEl("th", "", (rd.is_core ? "\u2605 " : "") + String(rd.short || rd.key));
    rowTh.title = String(rd.label || rd.key);
    tr.appendChild(rowTh);

    const rowMap = matrix[rd.key] || {};
    for (const cd of colDecks) {
      const cell = rowMap[cd.key];
      const td = document.createElement("td");
      td.className = "mtx-cell";

      if (rd.key === cd.key && (!cell || cell.is_mirror)) {
        td.classList.add("mtx-mir");
        td.textContent = "MIR";
        td.title = "Mirror: " + String(rd.short || rd.key);
      } else if (!cell || cell.decided_win_rate == null) {
        td.classList.add("mtx-na");
        td.textContent = "\u2014";
        td.title = String(rd.short || rd.key) + " vs " + String(cd.short || cd.key) + ": no decided games";
      } else {
        const wr = Number(cell.decided_win_rate);
        if (wr >= 0.55) td.classList.add("mtx-fav");
        else if (wr <= 0.45) td.classList.add("mtx-unfav");
        else td.classList.add("mtx-even");
        td.textContent = fmtWinRate(wr);
        td.title =
          String(rd.short || rd.key) +
          " vs " +
          String(cd.short || cd.key) +
          ": " +
          String(cell.wins) +
          "-" +
          String(cell.losses) +
          " (caps:" +
          String(cell.step_caps) +
          ", crash:" +
          String(cell.crashes) +
          ")";
      }

      if (
        selectedMatrixCell &&
        selectedMatrixCell.rowKey === rd.key &&
        selectedMatrixCell.colKey === cd.key
      ) {
        td.classList.add("mtx-selected");
        selectedMatrixTd = td;
      }

      td.addEventListener("click", () => {
        if (selectedMatrixTd) {
          selectedMatrixTd.classList.remove("mtx-selected");
        }
        selectedMatrixCell = { rowKey: rd.key, colKey: cd.key };
        selectedMatrixTd = td;
        td.classList.add("mtx-selected");
        renderPairingInspector(summary, rd.key, cd.key);
      });
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  wrap.appendChild(table);
}

function renderPairingInspector(summary, rowKey, colKey) {
  const box = document.getElementById("pairingInspector");
  if (!box) return;
  const cell = ((summary.matrix || {})[rowKey] || {})[colKey];
  if (!cell) {
    box.style.display = "none";
    return;
  }

  const decksByKey = {};
  for (const d of summary.decks || []) {
    decksByKey[d.key] = d;
  }
  const rowLabel = (decksByKey[rowKey] && decksByKey[rowKey].label) || rowKey;
  const colLabel = (decksByKey[colKey] && decksByKey[colKey].label) || colKey;
  const pairing = (summary.pairings || {})[cell.pair_key] || {};
  const cfg = summary.config || {};

  box.textContent = "";
  box.style.display = "block";

  const heading = makeEl("div", "", rowLabel + " vs " + colLabel);
  heading.style.fontWeight = "700";
  heading.style.fontSize = "13px";
  heading.style.color = "#7dd3fc";
  heading.style.marginBottom = "6px";
  box.appendChild(heading);

  const summaryParts = cell.is_mirror
    ? [
        "MIRROR",
        "Games: " + String(cell.games),
        "Seat 1 Wins: " + String(cell.seat1_wins),
        "Seat 2 Wins: " + String(cell.seat2_wins),
        "Draws: " + String(cell.engine_draws),
        "Step Caps: " + String(cell.step_caps),
        "Crashes: " + String(cell.crashes),
        "Avg Turns: " + String(cell.avg_turns),
      ]
    : [
        "Decided WR: " + fmtWinRate(cell.decided_win_rate),
        "Overall WR: " + fmtWinRate(cell.overall_win_rate),
        "W-L: " + String(cell.wins) + "-" + String(cell.losses),
        "Seat 1/2 Wins: " + String(cell.seat1_wins) + "/" + String(cell.seat2_wins),
        "Draws: " + String(cell.engine_draws),
        "Step Caps: " + String(cell.step_caps),
        "Crashes: " + String(cell.crashes),
        "Avg Steps: " + String(cell.avg_steps),
        "Avg Turns: " + String(cell.avg_turns),
      ];
  const statRow = makeEl("div", "", summaryParts.join(" | "));
  statRow.style.color = "#e2e8f0";
  statRow.style.marginBottom = "8px";
  box.appendChild(statRow);

  const samples = Array.isArray(pairing.sample_games) ? pairing.sample_games : [];
  if (samples.length) {
    const sTitle = makeEl("div", "", "Sample Games (" + samples.length + "):");
    sTitle.style.fontWeight = "700";
    sTitle.style.marginBottom = "4px";
    box.appendChild(sTitle);

    const tbl = makeEl("table", "chk");
    const thd = document.createElement("thead");
    const htr = document.createElement("tr");
    for (const h of ["#", "Seed", "Seat P1", "Seat P2", "Outcome", "Steps", "Turns"]) {
      htr.appendChild(makeEl("th", "", h));
    }
    thd.appendChild(htr);
    tbl.appendChild(thd);

    const tb = document.createElement("tbody");
    for (const sg of samples.slice(0, 10)) {
      const tr = document.createElement("tr");
      tr.appendChild(makeEl("td", "", sg.game_index));
      tr.appendChild(makeEl("td", "", sg.seed));
      tr.appendChild(makeEl("td", "", sg.seat_p1));
      tr.appendChild(makeEl("td", "", sg.seat_p2));
      tr.appendChild(makeEl("td", "", sg.outcome));
      tr.appendChild(makeEl("td", "", sg.steps));
      tr.appendChild(makeEl("td", "", sg.turns));
      tb.appendChild(tr);
    }
    tbl.appendChild(tb);
    box.appendChild(tbl);

    const first = samples[0];
    const safeTokenRe = /^[A-Za-z0-9_-]+$/;
    const p1Tok = String(first.seat_p1 || "");
    const p2Tok = String(first.seat_p2 || "");
    const aiTok = String(cfg.ai_level || "strong");
    const oppAiTok = String(cfg.opp_ai_level || aiTok);
    const p1AiTok = String(first.p1_ai || (first.swapped ? oppAiTok : aiTok));
    const p2AiTok = String(first.p2_ai || (first.swapped ? aiTok : oppAiTok));
    const seedNum = Number(first.seed);
    const maxStepsNum = Number(cfg.max_steps || 1200);
    const mbNum = Number(cfg.move_budget != null ? cfg.move_budget : 0.5);
    if (
      safeTokenRe.test(p1Tok) &&
      safeTokenRe.test(p2Tok) &&
      safeTokenRe.test(aiTok) &&
      safeTokenRe.test(oppAiTok) &&
      safeTokenRe.test(p1AiTok) &&
      safeTokenRe.test(p2AiTok) &&
      Number.isInteger(seedNum) &&
      Number.isInteger(maxStepsNum) &&
      Number.isFinite(mbNum) &&
      mbNum >= 0.05 &&
      mbNum <= 20
    ) {
      const reproCmd =
        "python scripts/bench_stage5_matrix.py --repro-p1 " +
        p1Tok +
        " --repro-p2 " +
        p2Tok +
        " --repro-seed " +
        String(seedNum) +
        " --ai-level " +
        aiTok +
        " --opp-ai-level " +
        oppAiTok +
        " --p1-ai " +
        p1AiTok +
        " --p2-ai " +
        p2AiTok +
        " --move-budget " +
        String(mbNum) +
        " --max-steps " +
        String(maxStepsNum);
      const reproLbl = makeEl("div", "", "Reproduce Game #" + String(first.game_index) + ":");
      reproLbl.style.marginTop = "8px";
      reproLbl.style.color = "#94a3b8";
      box.appendChild(reproLbl);
      box.appendChild(makeEl("code", "repro-code", reproCmd));
    }
  }

  const pairAnoms = (summary.anomalies || []).filter((a) => a.pair_key === cell.pair_key);
  if (pairAnoms.length) {
    const aTitle = makeEl("div", "", "Pairing Anomalies (" + pairAnoms.length + "):");
    aTitle.style.fontWeight = "700";
    aTitle.style.color = "#fca5a5";
    aTitle.style.marginTop = "8px";
    box.appendChild(aTitle);
    for (const an of pairAnoms.slice(0, 5)) {
      const line = makeEl(
        "div",
        "",
        "g=" +
          String(an.game_index) +
          " seed=" +
          String(an.seed) +
          " [" +
          String(an.kind) +
          (an.crash_kind ? ":" + String(an.crash_kind) : "") +
          "] " +
          String(an.error_message || "")
      );
      line.style.fontSize = "11.5px";
      line.style.color = "#fecaca";
      box.appendChild(line);
    }
  }
}

function renderBenchmarkView() {
  const summary = currentBenchmarkSummary;
  if (!summary) {
    renderEmptyBenchmarkState();
    return;
  }
  const meta = document.getElementById("benchmarkMeta");
  const cfg = summary.config || {};
  const totals = summary.totals || {};
  if (meta) {
    meta.textContent = "";
    meta.style.display = "flex";
    const chips = [
      "Run: " + String(summary.run_id || ""),
      "Focus: " + String(cfg.focus || ""),
      "AI: " + String(cfg.ai_level || ""),
      "Opp AI: " + String(cfg.opp_ai_level || cfg.ai_level || ""),
      "Budget: " + String(cfg.move_budget != null ? cfg.move_budget : 0.5) + "s",
      "Games/Pair: " + String(cfg.games_per_pairing || 0),
      "Seed: " + String(cfg.base_seed || 0),
      "Pairings: " + String(totals.completed_pairings || 0) + "/" + String(totals.planned_pairings || 0),
      "Games: " + String(totals.games || 0),
      "Decided: " + String(totals.decided_games || 0),
      "Draws: " + String(totals.engine_draws || 0),
      "Caps: " + String(totals.step_caps || 0),
      "Crashes: " + String(totals.crashes || 0),
    ];
    if (totals.anomalies_truncated) {
      chips.push("Anomalies Truncated (" + String(totals.anomalies_recorded) + " shown)");
    }
    for (const c of chips) {
      const sp = makeEl("span", "", c);
      meta.appendChild(sp);
    }
  }
  renderCoreSpotlight(summary);
  renderMatrixTable(summary);
  const insp = document.getElementById("pairingInspector");
  if (insp && !selectedMatrixCell) {
    insp.style.display = "none";
  }
}

async function initHub() {
  try {
    const fRes = await (await fetch("/api/formats")).json();
    activeFormatId = fRes.active_format_id;
    formatsList = fRes.formats || [];
    renderFormats();
    await refreshReplays();

    document.getElementById("btnCheckDeck").addEventListener("click", checkDeck);
    document.getElementById("btnSampleDeck").addEventListener("click", () => {
      document.getElementById("txtDeck").value =
        "4 Dreepy TWM 128\n3 Dragapult ex TWM 130\n3 Mega Lucario ex MEG 77\n4 Lillie's Determination MEG 119\n1 Mega Lucario Z ex FF 58";
      checkDeck();
    });
    document.getElementById("btnRefreshReplays").addEventListener("click", refreshReplays);
    document.getElementById("btnLoadReplay").addEventListener("click", () => {
      currentReplayFile = document.getElementById("selReplay").value;
      if (currentReplayFile) inspectStep(0);
    });
    document.getElementById("btnStepStart").addEventListener("click", () => inspectStep(0));
    document.getElementById("btnStepPrev").addEventListener("click", () => inspectStep(currentStep - 1));
    document.getElementById("btnStepNext").addEventListener("click", () => inspectStep(currentStep + 1));
    document.getElementById("btnStepEnd").addEventListener("click", () => inspectStep(totalSteps));
    document.getElementById("rngStep").addEventListener("change", (e) => inspectStep(parseInt(e.target.value, 10)));
    document.getElementById("btnResumeReplay").addEventListener("click", resumeReplay);

    let benchOk = true;
    try {
      const selBench = document.getElementById("selBenchmarkRun");
      const btnBench = document.getElementById("btnRefreshBenchmarks");
      const txtFilter = document.getElementById("txtMatrixFilter");
      const chkCore = document.getElementById("chkCoreOnly");
      if (selBench) {
        selBench.addEventListener("change", () => loadBenchmarkRun(selBench.value));
      }
      if (btnBench) {
        btnBench.addEventListener("click", refreshBenchmarks);
      }
      if (txtFilter) {
        txtFilter.addEventListener("input", () => {
          if (currentBenchmarkSummary) renderMatrixTable(currentBenchmarkSummary);
        });
      }
      if (chkCore) {
        chkCore.addEventListener("change", () => {
          if (currentBenchmarkSummary) renderMatrixTable(currentBenchmarkSummary);
        });
      }
      benchOk = await refreshBenchmarks();
    } catch (benchErr) {
      benchOk = false;
      setStatus("Matchup Matrix init warning: " + benchErr.message, true);
    }

    if (benchOk) {
      setStatus("Hub Ready", false);
    }
  } catch (err) {
    setStatus("Init error: " + err.message, true);
  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initHub);
} else {
  initHub();
}
