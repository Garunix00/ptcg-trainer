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
    .replace(/"/g, "\x26quot;")
    .replace(/'/g, "\x26#39;");
}

function safeImgUrl(url) {
  const s = String(url || "").trim();
  if (!s) return "";
  if (s.startsWith("/") && !s.startsWith("//")) return s;
  if (s.startsWith("https://") || s.startsWith("http://")) return s;
  return "";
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

  const safeArt = meta ? safeImgUrl(meta.image_url) : "";
  const imgHtml = safeArt
    ? `<img class="slot-thumb" src="${escapeHtml(safeArt)}" alt="${escapeHtml(slot.name)}" />`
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
  const out = document.getElementById("analysisOut");
  if (!out) return;
  out.textContent = "";
  const c = res.coach || {};

  const okHeader = document.createElement("div");
  okHeader.className = "ok-box";
  const bState = document.createElement("b");
  bState.textContent = "StateChecker: PASSED";
  okHeader.appendChild(bState);
  okHeader.appendChild(
    document.createTextNode(
      ` \u00b7 Turn ${res.turn_number} (${String(res.active_turn || "").toUpperCase()}) \u00b7 ${res.legal_action_count} legal action(s) \u00b7 Deck Left: You ${res.board_preview.your_deck_count} / Opp ${res.board_preview.opp_deck_count}`
    )
  );
  out.appendChild(okHeader);

  if (res.recommended_action) {
    const adv = document.createElement("div");
    adv.className = "advice-box";
    const b = document.createElement("b");
    b.textContent = "Coach Top Move: ";
    adv.appendChild(b);
    adv.appendChild(document.createTextNode(res.recommended_action));
    out.appendChild(adv);
  }

  const lines = Array.isArray(c.top_lines) ? c.top_lines : [];
  if (lines.length) {
    lines.slice(0, 3).forEach((line, idx) => {
      const card = document.createElement("div");
      card.className = idx === 0 ? "advice-box" : "coach-note";
      const eq = (!c.odds_hidden && line.win_equity_pct != null) ? ` (${line.win_equity_pct}%)` : "";
      const b = document.createElement("b");
      b.textContent = `#${line.rank || idx + 1}: ${line.action_label || ""}${eq}`;
      card.appendChild(b);
      if (line.why_plain_english) {
        const why = document.createElement("div");
        why.style.fontSize = "11.5px";
        why.style.marginTop = "3px";
        why.textContent = line.why_plain_english;
        card.appendChild(why);
      }
      out.appendChild(card);
    });
  }

  if (c.denial_warnings && c.denial_warnings.length) {
    c.denial_warnings.forEach((w) => {
      const wb = document.createElement("div");
      wb.className = "warning-box";
      const b = document.createElement("b");
      b.textContent = "WARNING: ";
      wb.appendChild(b);
      wb.appendChild(document.createTextNode(w));
      out.appendChild(wb);
    });
  } else {
    const ok = document.createElement("div");
    ok.className = "ok-box";
    ok.textContent = "No immediate lethal prize-map leaks detected.";
    out.appendChild(ok);
  }

  const mapBox = document.createElement("div");
  mapBox.style.fontSize = "12px";
  mapBox.style.marginBottom = "8px";
  const m1 = document.createElement("div");
  const m1b = document.createElement("b");
  m1b.textContent = "Your Easiest Map: ";
  m1.appendChild(m1b);
  m1.appendChild(document.createTextNode((c.your_easiest_map || []).join(" -> ") || "None"));
  mapBox.appendChild(m1);

  const m2 = document.createElement("div");
  m2.style.marginTop = "4px";
  const m2b = document.createElement("b");
  m2b.textContent = "Opp Easiest Map: ";
  m2.appendChild(m2b);
  m2.appendChild(document.createTextNode((c.opponent_easiest_map || []).join(" -> ") || "None"));
  mapBox.appendChild(m2);

  const wpDiv = document.createElement("div");
  wpDiv.style.marginTop = "6px";
  const wpB = document.createElement("b");
  wpB.textContent = "Est. Win Prob: ";
  wpDiv.appendChild(wpB);
  if (!c.odds_hidden && c.win_prob_pct != null) {
    wpDiv.appendChild(document.createTextNode(`${c.win_prob_pct}% `));
    const rel = document.createElement("span");
    rel.style.color = "#94a3b8";
    rel.style.fontSize = "10.5px";
    rel.textContent = `(${c.win_prob_reliability || ""})`;
    wpDiv.appendChild(rel);
  } else {
    wpDiv.appendChild(document.createTextNode("Hidden"));
  }
  mapBox.appendChild(wpDiv);
  out.appendChild(mapBox);

  const cpList = Array.isArray(c.opponent_counterplay) ? c.opponent_counterplay : [];
  if (cpList.length) {
    const cpTitle = document.createElement("div");
    cpTitle.style.fontSize = "11px";
    cpTitle.style.color = "#fca5a5";
    cpTitle.style.fontWeight = "700";
    cpTitle.style.marginBottom = "4px";
    cpTitle.textContent = "Opponent Counter-Play";
    out.appendChild(cpTitle);
    cpList.slice(0, 3).forEach((cp) => {
      const item = document.createElement("div");
      item.className = "threat-item";
      const pct = (!c.odds_hidden && cp.likelihood_pct != null) ? ` (${cp.likelihood_pct}%)` : "";
      const b = document.createElement("b");
      b.textContent = (cp.action || "Threat") + pct;
      item.appendChild(b);
      if (cp.description) {
        const d = document.createElement("div");
        d.style.color = "#cbd5e1";
        d.textContent = cp.description;
        item.appendChild(d);
      }
      out.appendChild(item);
    });
  }

  const thrRel = document.createElement("div");
  thrRel.style.fontSize = "11px";
  thrRel.style.color = "#94a3b8";
  thrRel.style.marginBottom = "4px";
  thrRel.textContent = c.threat_reliability || "";
  out.appendChild(thrRel);

  if (c.threats && c.threats.length) {
    c.threats.slice(0, 4).forEach((t) => {
      const ti = document.createElement("div");
      ti.className = "threat-item";
      const hdr = document.createElement("div");
      const b = document.createElement("b");
      b.textContent = t.name || "";
      hdr.appendChild(b);
      if (!c.odds_hidden && t.estimated_likelihood != null && t.in_hand_prob != null) {
        const nextPct = Math.round(t.estimated_likelihood * 100);
        const handPct = Math.round(t.in_hand_prob * 100);
        const sp = document.createElement("span");
        sp.style.color = "#fca5a5";
        sp.textContent = `${nextPct}% next / ${handPct}% hand`;
        hdr.appendChild(document.createTextNode(" \u00b7 "));
        hdr.appendChild(sp);
      }
      ti.appendChild(hdr);
      if (t.mitigation) {
        const mit = document.createElement("div");
        mit.style.color = "#cbd5e1";
        mit.textContent = t.mitigation;
        ti.appendChild(mit);
      }
      out.appendChild(ti);
    });
  }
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
