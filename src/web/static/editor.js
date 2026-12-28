let catalog = null;
let spec = null;

function setStatus(msg, isError) {
  const el = document.getElementById("edStatus");
  if (!el) return;
  el.textContent = msg || "";
  el.style.color = isError ? "#fca5a5" : "#86efac";
}

function escapeHtml(str) {
  return String(str == null ? "" : str)
    .replace(/&/g, "\x26amp;")
    .replace(/</g, "\x26lt;")
    .replace(/>/g, "\x26gt;")
    .replace(/"/g, "\x26quot;");
}

async function apiPost(url, payload) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload || {}),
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

function findPokemonMeta(name) {
  if (!catalog) return null;
  const low = String(name || "").toLowerCase();
  return catalog.pokemon.find((p) => p.name.toLowerCase() === low) || null;
}

function populateSavedDropdown(names) {
  const sel = document.getElementById("selSavedPos");
  if (!names || !names.length) {
    sel.innerHTML = `<option value="">(none saved yet)</option>`;
    return;
  }
  sel.innerHTML = names.map((n) => `<option value="${escapeHtml(n)}">${escapeHtml(n)}</option>`).join("");
}

function syncFormFromSpec() {
  document.getElementById("selYourDeck").value = spec.player_deck || "mega_lucario_hariyama_las_vegas";
  document.getElementById("selOppDeck").value = spec.opp_deck || "dragapult_ex_las_vegas";
  document.getElementById("inpTurnNum").value = spec.turn_number || 4;
  document.getElementById("selActiveTurn").value = spec.active_turn || "you";
  document.getElementById("selStadium").value = spec.stadium || "";
  document.getElementById("inpYourPrizes").value = spec.your_prizes || 6;
  document.getElementById("inpOppPrizes").value = spec.opp_prizes || 6;
  document.getElementById("inpOppHandSize").value = spec.opp_hand_size != null ? spec.opp_hand_size : 5;
  document.getElementById("selFightBonus").value = String(spec.your_fighting_bonus || 0);
  document.getElementById("chkKoLastTurn").checked = Boolean(spec.your_pokemon_ko_last_turn);
  document.getElementById("presetDesc").textContent = spec.description || "";
}

function syncSpecFromForm() {
  spec.player_deck = document.getElementById("selYourDeck").value;
  spec.opp_deck = document.getElementById("selOppDeck").value;
  spec.turn_number = Math.max(2, parseInt(document.getElementById("inpTurnNum").value || "4", 10));
  spec.active_turn = document.getElementById("selActiveTurn").value;
  spec.stadium = document.getElementById("selStadium").value;
  spec.your_prizes = Math.max(1, Math.min(6, parseInt(document.getElementById("inpYourPrizes").value || "6", 10)));
  spec.opp_prizes = Math.max(1, Math.min(6, parseInt(document.getElementById("inpOppPrizes").value || "6", 10)));
  spec.opp_hand_size = Math.max(0, parseInt(document.getElementById("inpOppHandSize").value || "5", 10));
  spec.your_fighting_bonus = parseInt(document.getElementById("selFightBonus").value || "0", 10);
  spec.your_pokemon_ko_last_turn = document.getElementById("chkKoLastTurn").checked;
}

function renderPokemonSlot(side, benchIdx, slot) {
  const isActive = benchIdx === -1;
  const meta = findPokemonMeta(slot.name);
  const gmActive = String(spec.stadium || "").toLowerCase() === "gravity mountain";
  const effMaxHp = meta ? (meta.stage === "STAGE_2" && gmActive ? meta.max_hp - 30 : meta.max_hp) : 100;
  const remHp = Math.max(0, effMaxHp - (slot.damage || 0));

  const pokeOpts = catalog.pokemon
    .map((p) => `<option value="${escapeHtml(p.name)}" ${p.name === slot.name ? "selected" : ""}>${escapeHtml(p.name)} (${p.max_hp} HP)</option>`)
    .join("");
  const currentTool = (slot.tools && slot.tools.length) ? slot.tools[0] : "";
  const toolOpts =
    `<option value="">No Tool</option>` +
    catalog.tools
      .map((t) => `<option value="${escapeHtml(t.name)}" ${t.name === currentTool ? "selected" : ""}>${escapeHtml(t.name)}</option>`)
      .join("");

  const imgHtml = meta && meta.image_url
    ? `<img class="slot-thumb" src="${escapeHtml(meta.image_url)}" alt="${escapeHtml(slot.name)}" />`
    : `<div class="slot-thumb"></div>`;

  const ePills = (slot.energy || [])
    .map((e, ei) => `<span class="e-pill e-${escapeHtml(e)}" title="Click to remove" onclick="removeEnergy('${side}', ${benchIdx}, ${ei})">${escapeHtml(e.slice(0, 3).toUpperCase())} \u00d7</span>`)
    .join("");

  const addEBtns = catalog.energies
    .map((e) => `<button class="mini" onclick="addEnergy('${side}', ${benchIdx}, '${escapeHtml(e.key)}')">+${escapeHtml(e.key.slice(0, 1).toUpperCase())}</button>`)
    .join("");

  const rmBtn = isActive
    ? ""
    : `<button class="mini danger" onclick="removeBench('${side}', ${benchIdx})">Remove</button>`;

  const title = isActive ? "ACTIVE SPOT" : "BENCH #" + (benchIdx + 1);
  const cls = isActive ? (side === "opponent" ? "opp-active" : "active-slot") : "";

  return `
    <div class="slot-card ${cls}">
      <div class="slot-title-bar">
        <span>${title} \u00b7 ${remHp}/${effMaxHp} HP</span>
        ${rmBtn}
      </div>
      <div class="slot-top">
        ${imgHtml}
        <div class="slot-meta">
          <select onchange="updateSlotName('${side}', ${benchIdx}, this.value)">${pokeOpts}</select>
          <label style="font-size:11px;color:#94a3b8;display:flex;align-items:center;gap:6px;">
            Damage
            <input type="number" step="10" min="0" max="400" value="${slot.damage || 0}" style="width:74px;"
              onchange="updateSlotDamage('${side}', ${benchIdx}, this.value)" />
          </label>
          <select onchange="updateSlotTool('${side}', ${benchIdx}, this.value)">${toolOpts}</select>
        </div>
      </div>
      <div class="energy-bar">
        <span style="font-size:10.5px;color:#94a3b8;">Energy:</span>
        ${ePills || "<span style='font-size:10.5px;color:#64748b;'>None</span>"}
      </div>
      <div class="energy-bar">
        ${addEBtns}
      </div>
    </div>
  `;
}

function renderBoards() {
  const oppHtml = [renderPokemonSlot("opponent", -1, spec.opponent.active)]
    .concat((spec.opponent.bench || []).map((b, i) => renderPokemonSlot("opponent", i, b)))
    .join("");
  document.getElementById("oppBoardGrid").innerHTML = oppHtml;

  const yourHtml = [renderPokemonSlot("you", -1, spec.you.active)]
    .concat((spec.you.bench || []).map((b, i) => renderPokemonSlot("you", i, b)))
    .join("");
  document.getElementById("yourBoardGrid").innerHTML = yourHtml;

  renderCardChips("yourHandChips", "you", "hand");
  renderCardChips("yourDiscardChips", "you", "discard");
  renderCardChips("oppDiscardChips", "opponent", "discard");
}

function renderCardChips(containerId, side, zone) {
  const list = (spec[side] && spec[side][zone]) || [];
  const el = document.getElementById(containerId);
  if (!list.length) {
    el.innerHTML = `<span style="font-size:11.5px;color:#64748b;">Empty</span>`;
    return;
  }
  el.innerHTML = list
    .map((c, idx) => `<span class="chip">${escapeHtml(c)}<button onclick="removeZoneCard('${side}', '${zone}', ${idx})">\u00d7</button></span>`)
    .join("");
}

function getSlot(side, benchIdx) {
  return benchIdx === -1 ? spec[side].active : spec[side].bench[benchIdx];
}

function updateSlotName(side, benchIdx, val) {
  getSlot(side, benchIdx).name = val;
  renderBoards();
}
function updateSlotDamage(side, benchIdx, val) {
  const dmg = Math.max(0, Math.round((parseInt(val || "0", 10) || 0) / 10) * 10);
  getSlot(side, benchIdx).damage = dmg;
  renderBoards();
}
function updateSlotTool(side, benchIdx, val) {
  getSlot(side, benchIdx).tools = val ? [val] : [];
  renderBoards();
}
function addEnergy(side, benchIdx, key) {
  const s = getSlot(side, benchIdx);
  s.energy = s.energy || [];
  s.energy.push(key);
  renderBoards();
}
function removeEnergy(side, benchIdx, eIdx) {
  const s = getSlot(side, benchIdx);
  s.energy.splice(eIdx, 1);
  renderBoards();
}
function removeBench(side, benchIdx) {
  spec[side].bench.splice(benchIdx, 1);
  renderBoards();
}
function addBench(side) {
  if (spec[side].bench.length >= 5) {
    setStatus("Bench is already full (5 Pokemon max).", true);
    return;
  }
  const defaultName = side === "you" ? "Riolu" : "Drakloak";
  spec[side].bench.push({ name: defaultName, damage: 0, energy: [], tools: [] });
  renderBoards();
}
function addZoneCard(side, zone, selectId) {
  const val = document.getElementById(selectId).value;
  if (!val) return;
  spec[side][zone] = spec[side][zone] || [];
  spec[side][zone].push(val);
  renderBoards();
}
function removeZoneCard(side, zone, idx) {
  spec[side][zone].splice(idx, 1);
  renderBoards();
}

function renderAnalysis(res) {
  const c = res.coach;
  let html = `<div class="ok-box"><b>StateChecker: PASSED</b> \u00b7 Turn ${res.turn_number} (${res.active_turn.toUpperCase()}) \u00b7 ${res.legal_action_count} legal action(s) \u00b7 Deck Left: You ${res.board_preview.your_deck_count} / Opp ${res.board_preview.opp_deck_count}</div>`;

  if (res.recommended_action) {
    html += `<div class="advice-box"><b>Coach Top Move:</b> ${escapeHtml(res.recommended_action)}</div>`;
  }

  if (c.denial_warnings && c.denial_warnings.length) {
    html += c.denial_warnings.map((w) => `<div class="warning-box"><b>WARNING:</b> ${escapeHtml(w)}</div>`).join("");
  } else {
    html += `<div class="ok-box">No immediate lethal prize-map leaks detected.</div>`;
  }

  html += `
    <div style="font-size:12px;margin-bottom:8px;">
      <div><b>Your Easiest Map:</b> ${escapeHtml((c.your_easiest_map || []).join(" -> ") || "None")}</div>
      <div style="margin-top:4px;"><b>Opp Easiest Map:</b> ${escapeHtml((c.opponent_easiest_map || []).join(" -> ") || "None")}</div>
      <div style="margin-top:6px;"><b>Est. Win Prob:</b> ${c.win_prob_pct}% <span style="color:#94a3b8;font-size:10.5px;">(${escapeHtml(c.win_prob_reliability)})</span></div>
    </div>
  `;

  html += `<div style="font-size:11px;color:#94a3b8;margin-bottom:4px;">${escapeHtml(c.threat_reliability)}</div>`;
  if (c.threats && c.threats.length) {
    html += c.threats.slice(0, 4).map((t) => {
      const nextPct = Math.round((t.estimated_likelihood || 0) * 100);
      const handPct = Math.round((t.in_hand_prob || 0) * 100);
      return `
        <div class="threat-item">
          <div><b>${escapeHtml(t.name)}</b> \u00b7 <span style="color:#fca5a5;">${nextPct}% next / ${handPct}% hand</span></div>
          <div style="color:#cbd5e1;">${escapeHtml(t.mitigation)}</div>
        </div>
      `;
    }).join("");
  }

  document.getElementById("analysisOut").innerHTML = html;
}

async function runAnalyze() {
  syncSpecFromForm();
  setStatus("Validating state with ptcg-engine StateChecker...", false);
  try {
    const res = await apiPost("/api/editor/analyze", { spec: spec, hide_odds: false });
    renderAnalysis(res);
    setStatus("Valid engine state! Live Coach updated.", false);
  } catch (err) {
    document.getElementById("analysisOut").innerHTML = `<div class="warning-box"><b>Validation Error:</b> ${escapeHtml(err.message)}</div>`;
    setStatus("Validation failed: " + err.message, true);
  }
}

async function savePosition() {
  syncSpecFromForm();
  const name = document.getElementById("inpSaveName").value.trim() || "custom_position";
  spec.name = name;
  setStatus("Validating and saving...", false);
  try {
    const res = await apiPost("/api/editor/save", { name: name, spec: spec });
    populateSavedDropdown(res.saved_positions);
    document.getElementById("selSavedPos").value = res.name;
    setStatus("Saved verified position: " + res.name + ".json", false);
  } catch (err) {
    setStatus("Save error: " + err.message, true);
  }
}

async function playFromPosition() {
  syncSpecFromForm();
  spec.name = document.getElementById("inpSaveName").value.trim() || spec.name || "Custom Position";
  setStatus("Launching live match from custom position...", false);
  try {
    await apiPost("/api/editor/play", {
      spec: spec,
      mode: document.getElementById("selPlayMode").value,
      ai_level: document.getElementById("selPlayAi").value,
      hide_odds: false,
      seed: null,
    });
    window.location.href = "/";
  } catch (err) {
    document.getElementById("analysisOut").innerHTML = `<div class="warning-box"><b>Launch Error:</b> ${escapeHtml(err.message)}</div>`;
    setStatus("Launch failed: " + err.message, true);
  }
}

async function loadSavedPosition() {
  const name = document.getElementById("selSavedPos").value;
  if (!name) return;
  try {
    const res = await fetch("/api/editor/position/" + encodeURIComponent(name));
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Load failed");
    if (!data.spec || !data.spec.you || !data.spec.opponent) {
      throw new Error("Legacy summary-only position file; pick a preset or save a full position from this editor.");
    }
    spec = data.spec;
    document.getElementById("inpSaveName").value = name;
    syncFormFromSpec();
    renderBoards();
    setStatus("Loaded saved position: " + name, false);
  } catch (err) {
    setStatus("Load error: " + err.message, true);
  }
}

function loadSelectedPreset() {
  const pid = document.getElementById("selPreset").value;
  const found = catalog.presets.find((p) => p.preset_id === pid);
  if (!found) return;
  spec = JSON.parse(JSON.stringify(found.spec));
  document.getElementById("inpSaveName").value = pid;
  syncFormFromSpec();
  renderBoards();
  setStatus("Loaded preset: " + found.name, false);
}

async function initEditor() {
  try {
    const res = await fetch("/api/editor/catalog");
    catalog = await res.json();

    document.getElementById("selPreset").innerHTML = catalog.presets
      .map((p) => `<option value="${escapeHtml(p.preset_id)}">${escapeHtml(p.name)}</option>`)
      .join("");
    populateSavedDropdown(catalog.saved_positions || []);

    document.getElementById("selStadium").innerHTML =
      `<option value="">None</option>` +
      catalog.stadiums.map((s) => `<option value="${escapeHtml(s.name)}">${escapeHtml(s.name)}</option>`).join("");

    const cardOpts = catalog.cards
      .map((c) => `<option value="${escapeHtml(c.name)}">${escapeHtml(c.name)}</option>`)
      .join("");
    document.getElementById("selYourHandAdd").innerHTML = cardOpts;
    document.getElementById("selYourDiscardAdd").innerHTML = cardOpts;
    document.getElementById("selOppDiscardAdd").innerHTML = cardOpts;

    document.getElementById("btnLoadPreset").addEventListener("click", loadSelectedPreset);
    document.getElementById("btnLoadSaved").addEventListener("click", loadSavedPosition);
    document.getElementById("btnSavePos").addEventListener("click", savePosition);
    document.getElementById("btnAnalyze").addEventListener("click", runAnalyze);
    document.getElementById("btnPlayHere").addEventListener("click", playFromPosition);
    document.getElementById("btnAddOppBench").addEventListener("click", () => addBench("opponent"));
    document.getElementById("btnAddYourBench").addEventListener("click", () => addBench("you"));
    document.getElementById("btnAddYourHand").addEventListener("click", () => addZoneCard("you", "hand", "selYourHandAdd"));
    document.getElementById("btnAddYourDiscard").addEventListener("click", () => addZoneCard("you", "discard", "selYourDiscardAdd"));
    document.getElementById("btnAddOppDiscard").addEventListener("click", () => addZoneCard("opponent", "discard", "selOppDiscardAdd"));
    document.getElementById("selStadium").addEventListener("change", () => {
      syncSpecFromForm();
      renderBoards();
    });

    loadSelectedPreset();
    await runAnalyze();
  } catch (err) {
    setStatus("Init error: " + err.message, true);
  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initEditor);
} else {
  initEditor();
}
