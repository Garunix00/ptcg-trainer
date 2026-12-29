let currentState = null;
let lastPromptTs = Date.now();
let busy = false;

function setUiMsg(msg, isError) {
  const el = document.getElementById("uiMsg");
  if (!el) return;
  el.textContent = msg || "";
  el.style.color = isError ? "#fca5a5" : "#86efac";
}

async function apiPost(url, payload) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: payload ? JSON.stringify(payload) : "{}",
  });
  const raw = await res.text();
  let data = {};
  try {
    data = raw ? JSON.parse(raw) : {};
  } catch (_e) {
    throw new Error("HTTP " + res.status + ": " + raw.slice(0, 180));
  }
  if (!res.ok) {
    throw new Error(data.detail || ("HTTP " + res.status));
  }
  return data;
}

function escapeHtml(str) {
  return String(str == null ? "" : str)
    .replace(/&/g, "\x26amp;")
    .replace(/</g, "\x26lt;")
    .replace(/>/g, "\x26gt;")
    .replace(/"/g, "\x26quot;");
}

function energyClass(e) {
  const k = String(e || "").toLowerCase();
  if (k.includes("fight")) return "e-fighting";
  if (k.includes("fire")) return "e-fire";
  if (k.includes("psych")) return "e-psychic";
  if (k.includes("dark")) return "e-dark";
  if (k.includes("grass")) return "e-grass";
  return "e-colorless";
}

function renderPokemonCard(mon, role, benchSlot) {
  const pct = Math.max(0, Math.min(100, Math.round((mon.hp / Math.max(1, mon.max_hp)) * 100)));
  const hpClass = pct <= 35 ? "low" : pct <= 65 ? "mid" : "";
  const prizeClass = mon.prizes === 3 ? "prize-3" : mon.prizes === 2 ? "prize-2" : "";
  const prizeTagClass = mon.prizes === 3 ? "p3" : mon.prizes === 2 ? "p2" : "";
  const roleClass = role === "you-active" ? "active-mon" : role === "opp-active" ? "opp-active-mon" : "";
  const imgHtml = mon.image_url
    ? `<img class="card-art" src="${escapeHtml(mon.image_url)}" alt="${escapeHtml(mon.name)}" />`
    : "";
  const energyHtml = (mon.energy || [])
    .map((e) => `<span class="energy-pip ${energyClass(e)}">${escapeHtml(e.slice(0, 3))}</span>`)
    .join("");
  const toolHtml = (mon.tool || [])
    .map((t) => `<span class="tool-badge">${escapeHtml(t)}</span>`)
    .join("");
  const slotTag = benchSlot ? `<span class="slot-badge">#${benchSlot}</span>` : "";
  const dmgBadge = mon.damage > 0 ? `<span class="dmg-counter-badge">${mon.damage}</span>` : "";

  return `
    <div class="poke-card ${roleClass} ${prizeClass}">
      ${slotTag}
      ${dmgBadge}
      ${imgHtml}
      <div class="poke-head">
        <div class="poke-name">${escapeHtml(mon.name)}</div>
        <span class="prize-tag ${prizeTagClass}">${mon.prizes}P</span>
      </div>
      <div class="hp-bar-wrap"><div class="hp-bar-fill ${hpClass}" style="width:${pct}%"></div></div>
      <div class="hp-text"><span>${mon.hp}/${mon.max_hp} HP</span><span>${mon.damage > 0 ? "-" + mon.damage : "Full"}</span></div>
      <div class="badge-row">${energyHtml}${toolHtml}</div>
    </div>
  `;
}

function renderBench5(benchList) {
  const cap = Math.max(5, benchList.length);
  const slots = [];
  for (let i = 0; i < cap; i++) {
    if (i < benchList.length) {
      slots.push(renderPokemonCard(benchList[i], "bench", i + 1));
    } else {
      slots.push(`<div class="empty-slot">Bench #${i + 1}</div>`);
    }
  }
  return slots.join("");
}

function renderPrizeStack(count, isOpp) {
  const pips = [];
  const c = Math.max(0, Math.min(6, Number(count || 0)));
  for (let i = 0; i < 6; i++) {
    const taken = i >= c ? "taken" : "";
    const oppCls = isOpp ? "opp-pip" : "";
    pips.push(`<div class="prize-pip ${oppCls} ${taken}"></div>`);
  }
  return `
    <div class="prize-cards-visual">${pips.join("")}</div>
    <div class="zone-count-tag">Prizes: ${c}</div>
  `;
}

function renderDeckDiscard(deckCount, discardList, modalTitle, sideKey) {
  const topCard = discardList.length ? discardList[discardList.length - 1] : null;
  const discArt = topCard && topCard.image_url
    ? `<img src="${escapeHtml(topCard.image_url)}" alt="${escapeHtml(topCard.name)}" />`
    : `<div class="pile-num">${discardList.length}</div>`;
  return `
    <div class="pile-pair">
      <div class="pile-box">
        <div class="pile-num">${deckCount}</div>
        <div class="pile-lbl">Deck</div>
      </div>
      <div class="pile-box clickable" onclick="openDiscardModal('${escapeHtml(modalTitle)}', currentState.${sideKey}.discard)" title="Inspect Discard Pile">
        ${discArt}
        <div class="pile-lbl">Discard (${discardList.length})</div>
      </div>
    </div>
  `;
}

function renderHandCard(card) {
  const imgHtml = card.image_url
    ? `<img src="${escapeHtml(card.image_url)}" alt="${escapeHtml(card.name)}" />`
    : "";
  return `
    <div class="hand-card">
      ${imgHtml}
      <div><b>${escapeHtml(card.name)}</b></div>
    </div>
  `;
}

function openDiscardModal(title, cards) {
  document.getElementById("discardModalTitle").textContent = title + " (" + cards.length + " cards)";
  const body = document.getElementById("discardModalBody");
  if (!cards.length) {
    body.innerHTML = "<span style='color:#94a3b8;'>Discard pile is empty.</span>";
  } else {
    body.innerHTML = cards.map(renderHandCard).join("");
  }
  document.getElementById("discardModal").classList.add("open");
}

function renderEmptyBoard() {
  document.getElementById("oppBench").innerHTML = renderBench5([]);
  document.getElementById("yourBench").innerHTML = renderBench5([]);
  document.getElementById("oppActive").innerHTML = `<div class="empty-slot" style="width:148px;min-height:165px;">Opp Active</div>`;
  document.getElementById("yourActive").innerHTML = `<div class="empty-slot" style="width:148px;min-height:165px;">Your Active</div>`;
  document.getElementById("oppPrizesZone").innerHTML = renderPrizeStack(6, true);
  document.getElementById("yourPrizesZone").innerHTML = renderPrizeStack(6, false);
}

function renderState(st) {
  currentState = st;
  lastPromptTs = Date.now();

  if (st.meta && typeof st.meta.cached_images === "number") {
    document.getElementById("artStatus").textContent =
      st.meta.cached_images > 0
        ? "Cached card images: " + st.meta.cached_images
        : "Using offline card tiles";
  }

  if (!st.active) {
    renderEmptyBoard();
    return;
  }

  const pills = [];
  pills.push(`<span class="pill ${st.mode}">${st.mode.toUpperCase()}</span>`);
  pills.push(`<span class="pill">Turn ${st.turn_number}</span>`);
  pills.push(`<span class="pill clock">${escapeHtml(st.clock.formatted)}</span>`);
  if (st.bo3) {
    const ms = st.match_score;
    pills.push(`<span class="pill">Bo3 G${ms.game_number}: ${ms.p1_wins}-${ms.p2_wins}-${ms.ties}</span>`);
  }
  pills.push(`<span class="pill">AI: ${escapeHtml(st.ai_level)}</span>`);
  document.getElementById("statusPills").innerHTML = pills.join("");

  const isCoach = st.mode === "coaching";
  document.getElementById("btnCoach").disabled = !isCoach || st.done || busy;
  document.getElementById("btnUndo").disabled = !isCoach || busy;
  document.getElementById("btnSaveReplay").disabled = busy;
  document.getElementById("chkLiveHideOdds").checked = Boolean(st.hide_odds);
  document.getElementById("chkLiveHideOdds").disabled = !isCoach;

  const wb = document.getElementById("winnerBanner");
  if (st.done) {
    const nextBtn = st.can_next_bo3_game
      ? `<button class="primary" onclick="startNextBo3Game()">Start Game ${st.match_score.game_number + 1}</button>`
      : "";
    wb.innerHTML = `<span>Game ${st.match_score.game_number} Complete \u00b7 Winner: ${escapeHtml(st.winner)} (Score: ${st.match_score.p1_wins}-${st.match_score.p2_wins}-${st.match_score.ties})</span>${nextBtn}`;
    wb.style.display = "flex";
  } else {
    wb.style.display = "none";
  }

  // Opponent Back Row & Active
  document.getElementById("oppTitle").innerHTML = `Opponent: <b>${escapeHtml(st.match_score.deck2_name)}</b>`;
  document.getElementById("oppHandBadge").innerHTML = `Hand: <b>${st.opponent.hand_count}</b>`;
  document.getElementById("oppPrizesZone").innerHTML = renderPrizeStack(st.opponent.prize_count, true);
  document.getElementById("oppBenchCount").textContent = st.opponent.bench.length + " / 5";
  document.getElementById("oppBench").innerHTML = renderBench5(st.opponent.bench);
  document.getElementById("oppPilesZone").innerHTML = renderDeckDiscard(
    st.opponent.deck_count,
    st.opponent.discard,
    "Opponent Discard",
    "opponent"
  );
  document.getElementById("oppActive").innerHTML = st.opponent.active.length
    ? st.opponent.active.map((m) => renderPokemonCard(m, "opp-active")).join("")
    : `<div class="empty-slot" style="width:148px;min-height:165px;">Empty Active</div>`;

  // Center Left: Stadium Slot
  const stadSlot = document.getElementById("stadiumSlot");
  if (st.stadium && st.stadium.length) {
    const stad = st.stadium[0];
    stadSlot.className = "table-card-slot filled";
    stadSlot.innerHTML =
      (stad.image_url ? `<img src="${escapeHtml(stad.image_url)}" alt="${escapeHtml(stad.name)}" />` : "") +
      `<div class="table-card-name">${escapeHtml(stad.name)}</div>`;
  } else {
    stadSlot.className = "table-card-slot";
    stadSlot.innerHTML = `<span style="color:#64748b;font-size:11px;">No Stadium</span>`;
  }

  // Center Right: Trainer Play Zone + Active Buff
  const trZone = document.getElementById("trainerZone");
  const lastTr = st.last_played_trainer;
  if (lastTr) {
    trZone.className = "table-card-slot trainer-filled";
    trZone.innerHTML =
      (lastTr.image_url ? `<img src="${escapeHtml(lastTr.image_url)}" alt="${escapeHtml(lastTr.name)}" />` : "") +
      `<div class="table-card-name">${escapeHtml(lastTr.name)}</div>` +
      `<div class="table-card-sub">${escapeHtml(lastTr.actor)} \u00b7 ${escapeHtml(lastTr.kind)} (T${lastTr.turn})</div>`;
  } else {
    trZone.className = "table-card-slot";
    trZone.innerHTML = `<span style="color:#64748b;font-size:11px;">Items \x26 Supporters</span>`;
  }

  const buff = st.self.fighting_damage_bonus || 0;
  document.getElementById("buffBox").innerHTML =
    buff > 0 ? `<span class="pill buff">+${buff} Fighting Dmg<br/>(Premium Power Pro)</span>` : "";

  // Your Active & Back Row
  document.getElementById("yourActive").innerHTML = st.self.active.length
    ? st.self.active.map((m) => renderPokemonCard(m, "you-active")).join("")
    : `<div class="empty-slot" style="width:148px;min-height:165px;">Empty Active</div>`;
  document.getElementById("yourTitle").innerHTML = `You: <b>${escapeHtml(st.match_score.deck1_name)}</b>`;
  document.getElementById("yourHandSummary").innerHTML = `Hand: <b>${st.self.hand_count}</b>`;
  document.getElementById("yourPrizesZone").innerHTML = renderPrizeStack(st.self.prize_count, false);
  document.getElementById("yourBenchCount").textContent = st.self.bench.length + " / 5";
  document.getElementById("yourBench").innerHTML = renderBench5(st.self.bench);
  document.getElementById("yourPilesZone").innerHTML = renderDeckDiscard(
    st.self.deck_count,
    st.self.discard,
    "Your Discard",
    "self"
  );

  // Hand
  document.getElementById("handCountLabel").textContent = st.self.hand_count + " card(s)";
  document.getElementById("yourHand").innerHTML = st.self.hand.map(renderHandCard).join("");

  // Prompt & Legal Actions
  const pb = document.getElementById("promptBanner");
  if (st.prompt_tips) {
    pb.textContent = "PROMPT: " + st.prompt_tips;
    pb.style.display = "block";
  } else {
    pb.style.display = "none";
  }

  const recIdx =
    st.coach && st.coach.pre_move_advice ? st.coach.pre_move_advice.action_index : null;
  const actions = st.legal_actions || [];
  document.getElementById("actionCount").textContent = actions.length + " distinct move(s)";
  const grid = document.getElementById("actionsGrid");
  if (st.done) {
    grid.innerHTML = "<span style='color:#94a3b8;'>Game over. Start a new match or next Bo3 game.</span>";
  } else {
    grid.innerHTML = actions
      .map((a) => {
        const dup = a.duplicate_count > 1 ? ` <span style="opacity:0.7;">(\u00d7${a.duplicate_count})</span>` : "";
        const recClass = recIdx === a.index ? "recommended" : "";
        return `<button class="act-btn cat-${escapeHtml(a.category)} ${recClass}" onclick="sendAction(${a.index})">${escapeHtml(a.label)}${dup}</button>`;
      })
      .join("");
  }

  renderCoach(st);

  const entries = st.event_log || [];
  const logHdr = document.getElementById("logHeaderTitle");
  if (logHdr) logHdr.textContent = "Match Log (" + entries.length + ")";
  const logEl = document.getElementById("eventLog");
  logEl.innerHTML = entries
    .map((e) => `<div class="log-line log-${escapeHtml(e.actor)}">[${escapeHtml(e.actor)}] ${escapeHtml(e.text)}</div>`)
    .join("");
  logEl.scrollTop = logEl.scrollHeight;
}

function renderCoach(st) {
  const body = document.getElementById("coachBody");
  if (st.mode !== "coaching" || !st.coach) {
    body.innerHTML =
      "<div class='coach-note'><b>Regular Mode Active:</b> Live Coach, Pre-Move Advice, and Undo are disabled for realistic tournament practice.</div>";
    return;
  }

  const c = st.coach;
  let html = "";

  if (c.pre_move_advice) {
    html += `<div class="advice-box"><b>Coach Recommends:</b> ${escapeHtml(c.pre_move_advice.action_label)}</div>`;
  }
  if (c.last_coach_note) {
    html += `<div class="coach-note">${escapeHtml(c.last_coach_note)}</div>`;
  }

  if (c.denial_warnings && c.denial_warnings.length) {
    html += c.denial_warnings.map((w) => `<div class="warning-box"><b>WARNING:</b> ${escapeHtml(w)}</div>`).join("");
  } else {
    html += `<div class="ok-box">No immediate lethal prize-map leaks detected.</div>`;
  }

  const yourMap = (c.your_easiest_map || []).join(" -> ") || "None";
  const oppMap = (c.opponent_easiest_map || []).join(" -> ") || "None";
  html += `
    <div style="margin-bottom:8px;font-size:12px;">
      <div><b>Your Easiest Map:</b> ${escapeHtml(yourMap)}</div>
      <div style="margin-top:4px;"><b>Opp Easiest Map:</b> ${escapeHtml(oppMap)}</div>
    </div>
  `;

  html += `<div style="font-size:11px;color:#94a3b8;margin-bottom:4px;">${escapeHtml(c.threat_reliability)}</div>`;
  if (c.threats && c.threats.length) {
    html += c.threats
      .slice(0, 4)
      .map((t) => {
        const nextPct = Math.round((t.estimated_likelihood || 0) * 100);
        const handPct = Math.round((t.in_hand_prob || 0) * 100);
        return `
          <div class="threat-item">
            <div><b>${escapeHtml(t.name)}</b> \u00b7 <span style="color:#fca5a5;">${nextPct}% next / ${handPct}% hand</span></div>
            <div style="color:#cbd5e1;">${escapeHtml(t.mitigation)}</div>
            <div style="color:#94a3b8;font-size:11px;">Cost: ${escapeHtml(t.play_around_cost)}</div>
          </div>
        `;
      })
      .join("");
  } else {
    html += `<div style="font-size:12px;color:#94a3b8;">No high-priority opponent threats right now.</div>`;
  }

  if (!c.odds_hidden) {
    html += `
      <div style="margin-top:10px;padding-top:8px;border-top:1px solid #334155;">
        <div style="font-size:12.5px;"><b>Est. Win Prob:</b> ${c.win_prob_pct}%</div>
        <div style="font-size:10.5px;color:#94a3b8;">${escapeHtml(c.win_prob_reliability)}</div>
      </div>
    `;
    const entries = Object.entries(c.draw_and_prize_odds || {}).slice(0, 6);
    if (entries.length) {
      const rows = entries
        .map(
          ([k, v]) =>
            `<tr><td>${escapeHtml(k)}</td><td>${v.unseen_copies}</td><td>${v.draw_next_card_pct}%</td><td>${v.at_least_one_prized_pct}%</td></tr>`
        )
        .join("");
      html += `
        <table class="odds-table">
          <thead><tr><th>Key Card</th><th>Left</th><th>Draw 1</th><th>Prized</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      `;
    }
  } else {
    html += `<div style="margin-top:8px;font-size:11.5px;color:#94a3b8;">Win/Draw/Prize odds hidden.</div>`;
  }

  body.innerHTML = html;
}

async function startMatch() {
  if (busy) return;
  busy = true;
  setUiMsg("Starting match...", false);
  try {
    const rawSeed = document.getElementById("inpSeed").value.trim();
    const payload = {
      player_deck: document.getElementById("selPlayerDeck").value,
      opp_deck: document.getElementById("selOppDeck").value,
      mode: document.getElementById("selMode").value,
      ai_level: document.getElementById("selAiLevel").value,
      bo3: document.getElementById("chkBo3").checked,
      hide_odds: document.getElementById("chkHideOdds").checked,
      seed: rawSeed ? parseInt(rawSeed, 10) : null,
    };
    const st = await apiPost("/api/match/new", payload);
    busy = false;
    setUiMsg("Match running", false);
    renderState(st);
  } catch (err) {
    busy = false;
    setUiMsg("Error: " + err.message, true);
  }
}

async function sendAction(idx) {
  if (busy) return;
  busy = true;
  const elapsed = Math.max(1, Math.round((Date.now() - lastPromptTs) / 1000));
  try {
    const st = await apiPost("/api/match/action", { action_index: idx, elapsed_seconds: elapsed });
    busy = false;
    renderState(st);
  } catch (err) {
    busy = false;
    setUiMsg("Action error: " + err.message, true);
  }
}

async function askCoach() {
  if (busy) return;
  busy = true;
  try {
    const res = await apiPost("/api/match/coach");
    busy = false;
    renderState(res.state);
  } catch (err) {
    busy = false;
    setUiMsg("Coach error: " + err.message, true);
  }
}

async function doUndo() {
  if (busy) return;
  busy = true;
  try {
    const st = await apiPost("/api/match/undo");
    busy = false;
    renderState(st);
  } catch (err) {
    busy = false;
    setUiMsg("Undo error: " + err.message, true);
  }
}

async function saveReplay() {
  try {
    const res = await apiPost("/api/match/save-replay");
    setUiMsg("Saved replay: " + res.filename, false);
    const st = await (await fetch("/api/match/state")).json();
    renderState(st);
  } catch (err) {
    setUiMsg("Save error: " + err.message, true);
  }
}

async function startNextBo3Game() {
  try {
    const st = await apiPost("/api/match/next-game");
    renderState(st);
  } catch (err) {
    setUiMsg("Next game error: " + err.message, true);
  }
}

async function initApp() {
  document.getElementById("btnStartMatch").addEventListener("click", startMatch);
  document.getElementById("btnCoach").addEventListener("click", askCoach);
  document.getElementById("btnUndo").addEventListener("click", doUndo);
  document.getElementById("btnSaveReplay").addEventListener("click", saveReplay);
  document.getElementById("chkLiveHideOdds").addEventListener("change", async (e) => {
    const st = await apiPost("/api/match/toggle-odds", { hide_odds: e.target.checked });
    renderState(st);
  });
  document.getElementById("btnCloseModal").addEventListener("click", () => {
    document.getElementById("discardModal").classList.remove("open");
  });
  const copyBtn = document.getElementById("btnCopyLog");
  if (copyBtn) {
    copyBtn.addEventListener("click", async () => {
      const lines = (currentState && currentState.event_log ? currentState.event_log : [])
        .map((e) => "[" + e.actor + "] " + e.text)
        .join("\n");
      try {
        await navigator.clipboard.writeText(lines);
        setUiMsg("Copied full match log (" + (currentState.event_log || []).length + " lines)", false);
      } catch (_e) {
        setUiMsg("Select & copy from Match Log box", true);
      }
    });
  }

  renderEmptyBoard();
  setUiMsg("UI Ready", false);
  try {
    const st = await (await fetch("/api/match/state")).json();
    renderState(st);
  } catch (e) {
    setUiMsg("Init error: " + e.message, true);
  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initApp);
} else {
  initApp();
}
