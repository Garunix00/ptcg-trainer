let currentState = null;
let lastPromptTs = Date.now();
let busy = false;
let inspectCardsRegistry = [];
let pickerSelectedUids = [];
let activeDragHandIdx = null;
let lastShownCoinTurnKey = null;
function registerInspectCard(obj) { inspectCardsRegistry.push(obj); return inspectCardsRegistry.length - 1; }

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

let thinkingIntervalId = null;
let thinkingStartedMs = 0;

function setBusy(isBusy, label) {
  busy = Boolean(isBusy);
  if (document.body) {
    document.body.classList.toggle("ui-busy", busy);
  }
  const bar = document.getElementById("thinkingBar");
  const txt = document.getElementById("thinkingText");
  const timer = document.getElementById("thinkingTimer");
  if (thinkingIntervalId !== null) {
    clearInterval(thinkingIntervalId);
    thinkingIntervalId = null;
  }
  if (busy && bar) {
    thinkingStartedMs = Date.now();
    if (txt) txt.textContent = label || "Thinking...";
    if (timer) timer.textContent = "0.0s";
    bar.style.display = "flex";
    thinkingIntervalId = setInterval(() => {
      const tEl = document.getElementById("thinkingTimer");
      if (tEl) tEl.textContent = ((Date.now() - thinkingStartedMs) / 1000).toFixed(1) + "s";
    }, 100);
  } else if (bar) {
    bar.style.display = "none";
  }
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
  const safeMonImg = safeImgUrl(mon.image_url);
  const imgHtml = safeMonImg
    ? `<img class="card-art" src="${escapeHtml(safeMonImg)}" alt="${escapeHtml(mon.name)}" />`
    : "";
  const energyHtml = (mon.energy || [])
    .map((e) => `<span class="energy-pip ${energyClass(e)}">${escapeHtml(e.slice(0, 3))}</span>`)
    .join("");
  const toolHtml = (mon.tool || [])
    .map((t) => `<span class="tool-badge">${escapeHtml(t)}</span>`)
    .join("");
  const slotTag = benchSlot ? `<span class="slot-badge">#${benchSlot}</span>` : "";
  const dmgBadge = mon.damage > 0 ? `<span class="dmg-counter-badge">${mon.damage}</span>` : "";
  const statusPills = [];
  (mon.conditions || []).forEach((c) => {
    const low = String(c).toLowerCase();
    const cls = low.includes("poison")
      ? "status-poisoned"
      : low.includes("confus")
      ? "status-confused"
      : low.includes("paraly")
      ? "status-paralyzed"
      : low.includes("burn")
      ? "status-burned"
      : "status-asleep";
    statusPills.push(`<span class="status-badge ${cls}">${escapeHtml(c)}</span>`);
  });
  if (mon.retreat_locked) {
    statusPills.push(`<span class="status-badge status-retreat">NO RETREAT</span>`);
  }
  const statusRow = statusPills.length ? `<div class="status-row">${statusPills.join("")}</div>` : "";
  const inspectId = registerInspectCard({ kind: "pokemon", card: mon });
  const isYours = role === "you-active" || role === "you-bench";
  const slotIdx = role === "you-active" ? 0 : (benchSlot ? benchSlot - 1 : 0);
  const zoneName = role === "you-active" ? "active" : "bench";
  let hasActionCls = "";
  if (isYours && currentState && currentState.interactive) {
    if (role === "you-active") {
      const ai = currentState.interactive.active || {};
      if ((ai.attacks && ai.attacks.length) || (ai.abilities && ai.abilities.length) || ai.retreat !== null) {
        hasActionCls = "has-action";
      }
    } else {
      const bi = (currentState.interactive.bench || {})[String(slotIdx)];
      if (bi && bi.abilities && bi.abilities.length) hasActionCls = "has-action";
    }
  }
  const clickHandler = isYours
    ? `onYourPokemonClick('${zoneName}', ${slotIdx}, ${inspectId})`
    : `openCardInspector(${inspectId})`;
  const dropAttrs = isYours
    ? `data-drop-zone="${zoneName}" data-drop-slot="${slotIdx}" ondragover="onCardDragOver(event)" ondrop="onPokemonDrop(event, '${zoneName}', ${slotIdx})"`
    : "";

  return `
    <div class="poke-card ${roleClass} ${prizeClass} ${hasActionCls}" ${dropAttrs} onclick="${clickHandler}" title="${isYours ? "Click for actions / inspect, or drop card here" : "Click to inspect " + escapeHtml(mon.name)}">
      ${slotTag}
      ${dmgBadge}
      ${imgHtml}
      <div class="poke-head">
        <div class="poke-name">${escapeHtml(mon.name)}</div>
        <span class="prize-tag ${prizeTagClass}">${mon.prizes}P</span>
      </div>
      ${statusRow}
      <div class="hp-bar-wrap"><div class="hp-bar-fill ${hpClass}" style="width:${pct}%"></div></div>
      <div class="hp-text"><span>${mon.hp}/${mon.max_hp} HP</span><span>${mon.damage > 0 ? "-" + mon.damage : "Full"}</span></div>
      <div class="badge-row">${energyHtml}${toolHtml}</div>
    </div>
  `;
}

function renderBench5(benchList, benchCap, isSelf) {
  const cap = Math.max(5, Number(benchCap || 5), benchList.length);
  const slots = [];
  for (let i = 0; i < cap; i++) {
    if (i < benchList.length) {
      slots.push(renderPokemonCard(benchList[i], isSelf ? "you-bench" : "opp-bench", i + 1));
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
  const safeDiscImg = topCard ? safeImgUrl(topCard.image_url) : "";
  const discArt = safeDiscImg
    ? `<img src="${escapeHtml(safeDiscImg)}" alt="${escapeHtml(topCard.name)}" />`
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

function renderHandCard(card, handIdx) {
  const safeHandImg = safeImgUrl(card.image_url);
  const imgHtml = safeHandImg
    ? `<img src="${escapeHtml(safeHandImg)}" alt="${escapeHtml(card.name)}" draggable="false" />`
    : "";
  const inspectId = registerInspectCard({ kind: "card", card: card });
  const isHand = typeof handIdx === "number";
  const hInfo = isHand && currentState && currentState.interactive && currentState.interactive.hand
    ? currentState.interactive.hand[String(handIdx)]
    : null;
  const playable = Boolean(
    hInfo && (
      hInfo.play_bench !== null ||
      hInfo.play_trainer !== null ||
      hInfo.play_stadium !== null ||
      (hInfo.hand_abilities && hInfo.hand_abilities.length > 0) ||
      (hInfo.targets && hInfo.targets.length > 0)
    )
  );
  const dragAttrs = playable
    ? `draggable="true" ondragstart="onHandDragStart(event, ${handIdx})" ondragend="onHandDragEnd(event)"`
    : "";
  const playCls = playable ? "playable" : "";
  const tip = playable
    ? `Drag ${escapeHtml(card.name)} onto the board to play, or click to inspect`
    : `Click to inspect ${escapeHtml(card.name)}`;
  return `
    <div class="hand-card ${playCls}" ${dragAttrs} onclick="openCardInspector(${inspectId})" title="${tip}">
      ${imgHtml}
      <div><b>${escapeHtml(card.name)}</b></div>
    </div>
  `;
}


function closeCardInspector() {
  const m = document.getElementById("cardInspectModal");
  if (m) m.classList.remove("open");
}

async function openCardInspector(inspectId, boardCtx) {
  const entry = inspectCardsRegistry[inspectId];
  if (!entry || !entry.card) return;
  const c = entry.card;
  const modal = document.getElementById("cardInspectModal");
  const titleEl = document.getElementById("inspectModalTitle");
  const bodyEl = document.getElementById("inspectModalBody");
  if (!modal || !titleEl || !bodyEl) return;

  titleEl.textContent = c.name + (c.set_name ? ` (${c.set_name} ${c.number || ""})` : "");
  const safeInitImg = safeImgUrl(c.image_url);
  const initialImg = safeInitImg
    ? `<img src="${escapeHtml(safeInitImg)}" alt="${escapeHtml(c.name)}" />`
    : `<div style="color:#64748b;padding:40px 12px;text-align:center;">No cached art</div>`;
  bodyEl.innerHTML = `
    <div class="inspect-art-wrap">${initialImg}</div>
    <div class="inspect-info"><div style="color:#94a3b8;">Loading card details...</div></div>
  `;
  modal.classList.add("open");

  try {
    const q = new URLSearchParams({
      name: c.name || "",
      set_code: c.set_name || "",
      number: c.number || "",
    });
    const info = await (await fetch("/api/card/info?" + q.toString())).json();
    const artUrl = safeImgUrl(info.image_url || c.image_url);
    const artHtml = artUrl
      ? `<img src="${escapeHtml(artUrl)}" alt="${escapeHtml(info.name || c.name)}" />`
      : `<div style="color:#64748b;padding:40px 12px;text-align:center;">No cached art</div>`;

    const metaPills = [];
    if (info.supertype) metaPills.push(`<span class="pill">${escapeHtml(info.supertype)}</span>`);
    if (info.stage) metaPills.push(`<span class="pill">${escapeHtml(info.stage)}</span>`);
    if (info.card_type && info.card_type !== "NONE") metaPills.push(`<span class="pill">${escapeHtml(info.card_type)}</span>`);
    if (info.hp) metaPills.push(`<span class="pill">Printed HP: ${info.hp}</span>`);
    if (info.prizes) metaPills.push(`<span class="pill">${info.prizes} Prize(s)</span>`);
    if (info.id) metaPills.push(`<span class="pill">${escapeHtml(info.id)}</span>`);

    let sections = "";
    if (entry.kind === "pokemon") {
      const conds = (c.conditions || []).slice();
      if (c.retreat_locked) conds.push("NO RETREAT");
      const statusTxt = conds.length ? conds.join(", ") : "None";
      const eTxt = (c.energy || []).length ? c.energy.join(", ") : "None";
      const tTxt = (c.tool || []).length ? c.tool.join(", ") : "None";
      const attList = c.attachments || [];
      let attChipsHtml = "";
      if (attList.length) {
        attChipsHtml = `<div class="inspect-att-grid">` + attList.map((att) => {
          const aId = registerInspectCard({ kind: "card", card: att });
          const safeAttImg = safeImgUrl(att.image_url);
          const img = safeAttImg ? `<img src="${escapeHtml(safeAttImg)}" alt="${escapeHtml(att.name)}" />` : "";
          return `<div class="inspect-att-chip" onclick="openCardInspector(${aId})">${img}<span>${escapeHtml(att.name)} <small style="color:#94a3b8;">(${escapeHtml(att.kind)})</small></span></div>`;
        }).join("") + `</div>`;
      }
      let actBtnsHtml = "";
      const inter = currentState && currentState.interactive;
      if (boardCtx && inter && !(currentState && currentState.is_choosing_card)) {
        const btns = [];
        if (boardCtx.zone === "active") {
          const ai = inter.active || {};
          (ai.abilities || []).forEach((ab) => {
            btns.push(`<button class="act-btn cat-ability" onclick="closeCardInspector(); sendAction(${ab.index});">Use Ability: ${escapeHtml(ab.name)}</button>`);
          });
          (ai.attacks || []).forEach((a) => {
            btns.push(`<button class="act-btn cat-attack" onclick="closeCardInspector(); sendAction(${a.index});">Attack: ${escapeHtml(a.label)}</button>`);
          });
          if (ai.retreat !== null && ai.retreat !== undefined) {
            btns.push(`<button class="act-btn cat-pass" onclick="closeCardInspector(); sendAction(${ai.retreat});">Retreat</button>`);
          }
        } else if (boardCtx.zone === "bench") {
          const bi = (inter.bench || {})[String(boardCtx.slot)];
          (bi && bi.abilities ? bi.abilities : []).forEach((ab) => {
            btns.push(`<button class="act-btn cat-ability" onclick="closeCardInspector(); sendAction(${ab.index});">Use Ability: ${escapeHtml(ab.name)}</button>`);
          });
        }
        if (btns.length) {
          actBtnsHtml = `<div class="inspect-actions-row">${btns.join("")}</div>`;
        }
      }
      sections += `
        <div class="inspect-section">
          <div class="inspect-section-title">Live Board Status & Attachments</div>
          <div class="inspect-text">HP: <b>${c.hp}/${c.max_hp}</b> (${c.damage > 0 ? c.damage + " damage" : "Full HP"})
Status: <b>${escapeHtml(statusTxt)}</b>
Energy: ${escapeHtml(eTxt)}
Tools: ${escapeHtml(tTxt)}</div>
          ${attChipsHtml}
          ${actBtnsHtml}
        </div>
      `;
    }

    if (info.abilities && info.abilities.length) {
      sections += info.abilities
        .map(
          (ab) => `
          <div class="inspect-section">
            <div class="inspect-section-title">Ability \u00b7 ${escapeHtml(ab.name)}</div>
            <div class="inspect-text">${escapeHtml(ab.text || "")}</div>
          </div>`
        )
        .join("");
    }

    if (info.attacks && info.attacks.length) {
      sections += info.attacks
        .map((atk) => {
          const costHtml = (atk.cost || [])
            .map((e) => `<span class="energy-pip ${energyClass(e)}">${escapeHtml(e.slice(0, 3))}</span>`)
            .join(" ");
          const dmgStr = atk.damage ? `${atk.damage}` : "";
          return `
            <div class="inspect-section">
              <div class="inspect-section-title">Attack</div>
              <div class="inspect-atk-head">
                <span>${costHtml || "<span class='pill'>0 Cost</span>"} ${escapeHtml(atk.name)}</span>
                <span style="color:#f97316;">${escapeHtml(dmgStr)}</span>
              </div>
              ${atk.text ? `<div class="inspect-text">${escapeHtml(atk.text)}</div>` : ""}
            </div>`;
        })
        .join("");
    }

    if (info.text) {
      sections += `
        <div class="inspect-section">
          <div class="inspect-section-title">Card Text</div>
          <div class="inspect-text">${escapeHtml(info.text)}</div>
        </div>
      `;
    }

    if (info.supertype === "POKEMON") {
      const wk = (info.weakness || []).join(", ") || "None";
      const rs = (info.resistance || []).join(", ") || "None";
      const ret = typeof info.retreat_cost === "number" ? info.retreat_cost : "?";
      const ev = (info.evolve_from || []).length ? ` \u00b7 Evolves from: ${info.evolve_from.join(", ")}` : "";
      sections += `
        <div class="inspect-section">
          <div class="inspect-section-title">Stats</div>
          <div class="inspect-text">Weakness: ${escapeHtml(wk)} \u00b7 Resistance: ${escapeHtml(rs)} \u00b7 Retreat: ${ret}${escapeHtml(ev)}</div>
        </div>
      `;
    }

    bodyEl.innerHTML = `
      <div class="inspect-art-wrap">${artHtml}</div>
      <div class="inspect-info">
        <div class="inspect-meta-pills">${metaPills.join("")}</div>
        ${sections}
      </div>
    `;
  } catch (err) {
    bodyEl.innerHTML = `
      <div class="inspect-art-wrap">${initialImg}</div>
      <div class="inspect-info"><div style="color:#fca5a5;">Could not load details: ${escapeHtml(err.message)}</div></div>
    `;
  }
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
  const btnCoach = document.getElementById("btnCoach");
  const btnUndo = document.getElementById("btnUndo");
  const coachPanel = document.getElementById("coachPanel");
  if (btnCoach) btnCoach.style.display = "";
  if (btnUndo) btnUndo.style.display = "";
  if (coachPanel) coachPanel.style.display = "";
  document.getElementById("oppBench").innerHTML = renderBench5([]);
  document.getElementById("yourBench").innerHTML = renderBench5([]);
  document.getElementById("oppActive").innerHTML = `<div class="empty-slot" style="width:148px;min-height:165px;">Opp Active</div>`;
  document.getElementById("yourActive").innerHTML = `<div class="empty-slot" style="width:148px;min-height:165px;">Your Active</div>`;
  document.getElementById("oppPrizesZone").innerHTML = renderPrizeStack(6, true);
  document.getElementById("yourPrizesZone").innerHTML = renderPrizeStack(6, false);
}

function syncCustomDeckDropdowns(customDecks) {
  ["selPlayerDeck", "selOppDeck"].forEach((selId) => {
    const sel = document.getElementById(selId);
    if (!sel) return;
    const prevVal = sel.value;
    const existingGroup = sel.querySelector('optgroup[data-custom-decks="1"]');
    if (existingGroup) existingGroup.remove();
    if (!customDecks || !customDecks.length) return;
    const grp = document.createElement("optgroup");
    grp.label = "Custom Imported Decks";
    grp.setAttribute("data-custom-decks", "1");
    customDecks.forEach((d) => {
      const opt = document.createElement("option");
      opt.value = d.key;
      opt.textContent = d.label;
      grp.appendChild(opt);
    });
    sel.appendChild(grp);
    if (prevVal && Array.from(sel.options).some((o) => o.value === prevVal)) {
      sel.value = prevVal;
    }
  });
}

function renderState(st) {
  currentState = st;
  inspectCardsRegistry = [];
  lastPromptTs = Date.now();

  if (st.meta && typeof st.meta.cached_images === "number") {
    document.getElementById("artStatus").textContent =
      st.meta.cached_images > 0
        ? "Cached card images: " + st.meta.cached_images
        : "Using offline card tiles";
  }
  if (st.meta && Array.isArray(st.meta.custom_decks)) {
    syncCustomDeckDropdowns(st.meta.custom_decks);
  }

  if (!st.active) {
    renderEmptyBoard();
    return;
  }

  const pills = [];
  pills.push(`<span class="pill ${st.mode}">${st.mode.toUpperCase()}</span>`);
  if (st.going_first === "you") {
    pills.push(`<span class="pill" style="border-color:#22c55e;color:#86efac;">YOU GO FIRST</span>`);
  } else if (st.going_first === "opponent") {
    pills.push(`<span class="pill" style="border-color:#f59e0b;color:#fde68a;">YOU GO SECOND</span>`);
  }
  pills.push(`<span class="pill">Turn ${st.turn_number}</span>`);
  pills.push(`<span class="pill clock">${escapeHtml(st.clock.formatted)}</span>`);
  if (st.bo3) {
    const ms = st.match_score;
    pills.push(`<span class="pill">Bo3 G${ms.game_number}: ${ms.p1_wins}-${ms.p2_wins}-${ms.ties}</span>`);
  }
  pills.push(`<span class="pill">AI: ${escapeHtml(st.ai_level)}</span>`);
  document.getElementById("statusPills").innerHTML = pills.join("");

  const isCoach = st.mode === "coaching";
  const isRegular = st.mode === "regular";
  const btnCoach = document.getElementById("btnCoach");
  const btnUndo = document.getElementById("btnUndo");
  const coachPanel = document.getElementById("coachPanel");
  if (btnCoach) {
    btnCoach.style.display = isRegular ? "none" : "";
    btnCoach.disabled = !isCoach || st.done || busy;
  }
  if (btnUndo) {
    btnUndo.style.display = isRegular ? "none" : "";
    btnUndo.disabled = !isCoach || busy;
  }
  if (coachPanel) {
    coachPanel.style.display = isRegular ? "none" : "";
  }
  document.getElementById("btnSaveReplay").disabled = busy;
  document.getElementById("chkLiveHideOdds").checked = Boolean(st.hide_odds);
  document.getElementById("chkLiveHideOdds").disabled = !isCoach;

  const wb = document.getElementById("winnerBanner");
  wb.textContent = "";
  if (st.done) {
    const summarySpan = document.createElement("span");
    summarySpan.textContent = `Game ${st.match_score.game_number} Complete \u00b7 Winner: ${st.winner} (Score: ${st.match_score.p1_wins}-${st.match_score.p2_wins}-${st.match_score.ties})`;
    wb.appendChild(summarySpan);
    if (isCoach) {
      const revBtn = document.createElement("button");
      revBtn.id = "btnViewPostgameReview";
      revBtn.type = "button";
      revBtn.textContent = "Post-Game Mistake Review";
      revBtn.addEventListener("click", async () => {
        try {
          const res = await fetch("/api/match/review");
          if (res.ok) {
            const data = await res.json();
            if (currentState && currentState.coach) {
              currentState.coach.mistake_review = data.review || data;
              renderCoach(currentState);
            }
          }
        } catch (_e) {
          // ignore if panel already rendered
        }
        const revEl = document.getElementById("coachReviewSection");
        if (revEl) revEl.scrollIntoView({ behavior: "smooth", block: "nearest" });
      });
      wb.appendChild(revBtn);
    }
    if (st.can_next_bo3_game) {
      const nextBtn = document.createElement("button");
      nextBtn.className = "primary";
      nextBtn.type = "button";
      nextBtn.textContent = `Start Game ${st.match_score.game_number + 1}`;
      nextBtn.addEventListener("click", startNextBo3Game);
      wb.appendChild(nextBtn);
    }
    wb.style.display = "flex";
  } else {
    wb.style.display = "none";
  }

  // Opponent Back Row & Active
  document.getElementById("oppTitle").innerHTML = `Opponent: <b>${escapeHtml(st.match_score.deck2_name)}</b>`;
  document.getElementById("oppHandBadge").innerHTML = `Hand: <b>${st.opponent.hand_count}</b>`;
  document.getElementById("oppPrizesZone").innerHTML = renderPrizeStack(st.opponent.prize_count, true);
  const oppCap = st.opponent.bench_size || 5;
  document.getElementById("oppBenchCount").textContent = st.opponent.bench.length + " / " + oppCap;
  const oppBenchEl = document.getElementById("oppBench");
  oppBenchEl.className = "bench-grid" + (oppCap > 5 ? " bench-8" : "");
  oppBenchEl.innerHTML = renderBench5(st.opponent.bench, oppCap, false);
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
    const sId = registerInspectCard({ kind: "card", card: stad });
    stadSlot.className = "table-card-slot filled";
    stadSlot.onclick = () => openCardInspector(sId);
    stadSlot.title = "Click to inspect " + stad.name;
    const safeStadImg = safeImgUrl(stad.image_url);
    stadSlot.innerHTML =
      (safeStadImg ? `<img src="${escapeHtml(safeStadImg)}" alt="${escapeHtml(stad.name)}" />` : "") +
      `<div class="table-card-name">${escapeHtml(stad.name)}</div>`;
  } else {
    stadSlot.className = "table-card-slot";
    stadSlot.onclick = null;
    stadSlot.title = "";
    stadSlot.innerHTML = `<span style="color:#64748b;font-size:11px;">No Stadium</span>`;
  }

  // Center Right: Trainer Play Zone + Active Buff
  const trZone = document.getElementById("trainerZone");
  const lastTr = st.last_played_trainer;
  if (lastTr) {
    const tId = registerInspectCard({ kind: "card", card: lastTr });
    trZone.className = "table-card-slot trainer-filled";
    trZone.onclick = () => openCardInspector(tId);
    trZone.title = "Click to inspect " + lastTr.name;
    const safeTrImg = safeImgUrl(lastTr.image_url);
    trZone.innerHTML =
      (safeTrImg ? `<img src="${escapeHtml(safeTrImg)}" alt="${escapeHtml(lastTr.name)}" />` : "") +
      `<div class="table-card-name">${escapeHtml(lastTr.name)}</div>` +
      `<div class="table-card-sub">${escapeHtml(lastTr.actor)} \u00b7 ${escapeHtml(lastTr.kind)} (T${lastTr.turn})</div>`;
  } else {
    trZone.className = "table-card-slot";
    trZone.onclick = null;
    trZone.title = "";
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
  const yourCap = st.self.bench_size || 5;
  document.getElementById("yourBenchCount").textContent = st.self.bench.length + " / " + yourCap;
  const yourBenchEl = document.getElementById("yourBench");
  yourBenchEl.className = "bench-grid" + (yourCap > 5 ? " bench-8" : "");
  yourBenchEl.innerHTML = renderBench5(st.self.bench, yourCap, true);
  document.getElementById("yourPilesZone").innerHTML = renderDeckDiscard(
    st.self.deck_count,
    st.self.discard,
    "Your Discard",
    "self"
  );

  // Hand
  document.getElementById("handCountLabel").textContent = st.self.hand_count + " card(s)";
  document.getElementById("yourHand").innerHTML = st.self.hand.map((c, i) => renderHandCard(c, i)).join("");

  // Prompt & Legal Actions
  const pb = document.getElementById("promptBanner");
  if (st.prompt_tips) {
    pb.textContent = "PROMPT: " + st.prompt_tips;
    pb.style.display = "block";
  } else {
    pb.style.display = "none";
  }

  const topLines = (st.coach && Array.isArray(st.coach.top_lines)) ? st.coach.top_lines : [];
  const recIdx = topLines.length
    ? topLines[0].action_index
    : (st.coach && st.coach.pre_move_advice ? st.coach.pre_move_advice.action_index : null);
  const altIndices = new Set(topLines.slice(1, 3).map((l) => l.action_index));
  const actions = st.legal_actions || [];
  document.getElementById("actionCount").textContent = actions.length + " distinct move(s)";
  const grid = document.getElementById("actionsGrid");
  grid.textContent = "";
  if (st.done) {
    const doneSpan = document.createElement("span");
    doneSpan.style.color = "#94a3b8";
    doneSpan.textContent = "Game over. Start a new match or next Bo3 game.";
    grid.appendChild(doneSpan);
  } else {
    actions.forEach((a) => {
      const btn = document.createElement("button");
      btn.type = "button";
      const cat = String(a.category || "other").replace(/[^a-zA-Z0-9_-]/g, "");
      let cls = `act-btn cat-${cat}`;
      if (recIdx === a.index) cls += " recommended";
      else if (altIndices.has(a.index)) cls += " recommended-alt";
      btn.className = cls;
      btn.dataset.actionIndex = String(a.index);
      btn.textContent = a.label || "";
      if (a.duplicate_count > 1) {
        const dupSpan = document.createElement("span");
        dupSpan.style.opacity = "0.7";
        dupSpan.textContent = ` (\u00d7${a.duplicate_count})`;
        btn.appendChild(dupSpan);
      }
      btn.addEventListener("click", () => sendAction(a.index));
      grid.appendChild(btn);
    });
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
  if (st.last_coin_flip) {
    const cKey =
      st.last_coin_flip.id !== undefined && st.last_coin_flip.id !== null
        ? String(st.last_coin_flip.id)
        : st.last_coin_flip.turn + "|" + st.last_coin_flip.text;
    if (cKey !== lastShownCoinTurnKey) {
      lastShownCoinTurnKey = cKey;
      showCoinFlipModal(st.last_coin_flip);
    }
  }
  if (st.card_picker && !st.done) {
    openVisualPicker(st.card_picker);
  } else {
    closeVisualPicker();
  }
}

function makeGradeBadge(grade) {
  const g = String(grade || "").toUpperCase().replace(/[^A-Z]/g, "");
  const label = g || "GOOD";
  const badge = document.createElement("span");
  badge.className = "grade-badge grade-" + label.toLowerCase();
  badge.textContent = label;
  return badge;
}

function highlightActionButton(actionIdx) {
  if (actionIdx === null || actionIdx === undefined) return;
  const btns = document.querySelectorAll("#actionsGrid .act-btn");
  btns.forEach((b) => b.classList.remove("coach-focus"));
  const match = document.querySelector(`#actionsGrid .act-btn[data-action-index="${Number(actionIdx)}"]`);
  if (match) {
    match.classList.add("coach-focus");
    match.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
}

function renderCoach(st) {
  const body = document.getElementById("coachBody");
  if (!body) return;
  body.textContent = "";
  if (st.mode !== "coaching" || !st.coach) {
    const note = document.createElement("div");
    note.className = "coach-note";
    const b = document.createElement("b");
    b.textContent = "Regular Mode Active: ";
    note.appendChild(b);
    note.appendChild(
      document.createTextNode("Live Coach, Pre-Move Advice, and Undo are disabled for realistic tournament practice.")
    );
    body.appendChild(note);
    return;
  }

  const c = st.coach;
  const oddsHidden = Boolean(c.odds_hidden);

  // 1. Win Equity Bar
  const eqWrap = document.createElement("div");
  eqWrap.className = "win-equity-wrap";
  const eqHdr = document.createElement("div");
  eqHdr.className = "win-equity-hdr";
  const eqTitle = document.createElement("span");
  eqTitle.textContent = "Win Equity";
  eqHdr.appendChild(eqTitle);
  const eqVal = document.createElement("span");
  if (!oddsHidden && typeof c.win_prob_pct === "number" && !Number.isNaN(c.win_prob_pct)) {
    eqVal.textContent = c.win_prob_pct.toFixed(1) + "%";
  } else {
    eqVal.textContent = "Hidden";
  }
  eqHdr.appendChild(eqVal);
  eqWrap.appendChild(eqHdr);

  if (!oddsHidden && typeof c.win_prob_pct === "number" && !Number.isNaN(c.win_prob_pct)) {
    const bar = document.createElement("div");
    bar.className = "win-equity-bar";
    const fill = document.createElement("div");
    fill.className = "win-equity-fill";
    fill.style.width = Math.max(0, Math.min(100, c.win_prob_pct)) + "%";
    bar.appendChild(fill);
    eqWrap.appendChild(bar);
  }
  const eqSub = document.createElement("div");
  eqSub.className = "win-equity-sub";
  eqSub.textContent = oddsHidden
    ? "Win/Draw/Prize odds hidden."
    : (c.win_prob_reliability || "Calibrated Stage 5B Evaluation");
  eqWrap.appendChild(eqSub);
  body.appendChild(eqWrap);

  // 2. Last Move Review Badge
  if (c.last_move_review && c.last_move_review.grade) {
    const rev = c.last_move_review;
    const revBox = document.createElement("div");
    revBox.className = "move-review-box";
    const topRow = document.createElement("div");
    topRow.style.display = "flex";
    topRow.style.alignItems = "center";
    topRow.style.gap = "6px";
    topRow.style.flexWrap = "wrap";
    topRow.appendChild(makeGradeBadge(rev.grade));
    const chosenTxt = document.createElement("span");
    let label = `Last Move: ${rev.chosen_label || ""}`;
    if (!oddsHidden && typeof rev.equity_delta_pct === "number" && !Number.isNaN(rev.equity_delta_pct)) {
      const sign = rev.equity_delta_pct >= 0 ? "+" : "";
      label += ` (${sign}${rev.equity_delta_pct.toFixed(1)}%)`;
    }
    chosenTxt.textContent = label;
    topRow.appendChild(chosenTxt);
    revBox.appendChild(topRow);
    const revNote = rev.why || rev.note || "";
    if (revNote) {
      const noteDiv = document.createElement("div");
      noteDiv.style.color = "#cbd5e1";
      noteDiv.style.fontSize = "11px";
      noteDiv.style.marginTop = "3px";
      noteDiv.textContent = revNote;
      revBox.appendChild(noteDiv);
    }
    body.appendChild(revBox);
  }

  // 3. Top-3 Search Lines
  const lines = (Array.isArray(c.top_lines) && c.top_lines.length)
    ? c.top_lines
    : (c.pre_move_advice
      ? [{
          rank: 1,
          action_index: c.pre_move_advice.action_index,
          action_label: c.pre_move_advice.action_label,
          turn_plan: [],
          win_equity_pct: c.win_prob_pct,
          equity_delta_pct: 0.0,
          grade_label: "EXCELLENT",
          why_plain_english: c.last_coach_note || "",
          citations: [],
        }]
      : []);

  if (lines.length) {
    const listEl = document.createElement("div");
    listEl.className = "coach-lines-list";
    lines.slice(0, 3).forEach((line, idx) => {
      const card = document.createElement("div");
      card.className = "coach-line-card " + (idx === 0 ? "recommended" : "recommended-alt");
      card.title = "Click to highlight this move button";
      card.addEventListener("click", () => highlightActionButton(line.action_index));

      const hdr = document.createElement("div");
      hdr.className = "coach-line-hdr";
      const left = document.createElement("span");
      left.textContent = `#${line.rank || idx + 1} ${line.action_label || ""}`;
      hdr.appendChild(left);

      const right = document.createElement("span");
      right.style.display = "inline-flex";
      right.style.alignItems = "center";
      right.style.gap = "5px";
      if (line.grade_label) {
        right.appendChild(makeGradeBadge(line.grade_label));
      }
      if (!oddsHidden && typeof line.win_equity_pct === "number" && !Number.isNaN(line.win_equity_pct)) {
        const eqSpan = document.createElement("span");
        eqSpan.style.fontSize = "11px";
        eqSpan.style.color = "#86efac";
        eqSpan.textContent = line.win_equity_pct.toFixed(1) + "%";
        right.appendChild(eqSpan);
      }
      hdr.appendChild(right);
      card.appendChild(hdr);

      if (Array.isArray(line.turn_plan) && line.turn_plan.length > 1) {
        const planDiv = document.createElement("div");
        planDiv.className = "coach-line-plan";
        planDiv.textContent = "Line: " + line.turn_plan.join(" -> ");
        card.appendChild(planDiv);
      }
      if (line.why_plain_english) {
        const whyDiv = document.createElement("div");
        whyDiv.className = "coach-line-why";
        whyDiv.textContent = line.why_plain_english;
        card.appendChild(whyDiv);
      }
      if (Array.isArray(line.citations) && line.citations.length) {
        const citList = document.createElement("div");
        citList.className = "citation-list";
        line.citations.forEach((cit) => {
          const pill = document.createElement("span");
          const isPriv = Boolean(cit && (cit.is_private || String(cit.expert || "").startsWith("Local Private Note")));
          pill.className = "citation-pill" + (isPriv ? " citation-private" : "");
          if (typeof cit === "string") {
            pill.textContent = cit;
          } else {
            const src = cit.expert || cit.source || "Expert Note";
            const summary = cit.advice || cit.summary || cit.text || "";
            const clipped = summary.length > 140 ? summary.slice(0, 137) + "..." : summary;
            pill.textContent = clipped ? `${src}: ${clipped}` : src;
            if (summary) pill.title = summary;
          }
          citList.appendChild(pill);
        });
        card.appendChild(citList);
      }
      listEl.appendChild(card);
    });
    body.appendChild(listEl);
  }

  if (c.last_coach_note) {
    const note = document.createElement("div");
    note.className = "coach-note";
    note.textContent = c.last_coach_note;
    body.appendChild(note);
  }

  // 4. Denial Warnings
  if (c.denial_warnings && c.denial_warnings.length) {
    c.denial_warnings.forEach((w) => {
      const wb = document.createElement("div");
      wb.className = "warning-box";
      const b = document.createElement("b");
      b.textContent = "WARNING: ";
      wb.appendChild(b);
      wb.appendChild(document.createTextNode(w));
      body.appendChild(wb);
    });
  } else {
    const ok = document.createElement("div");
    ok.className = "ok-box";
    ok.textContent = "No immediate lethal prize-map leaks detected.";
    body.appendChild(ok);
  }

  // 5. Opponent Counter-Play
  const cpList = Array.isArray(c.opponent_counterplay) ? c.opponent_counterplay : [];
  if (cpList.length) {
    const cpBox = document.createElement("div");
    cpBox.className = "counterplay-section";
    const cpTitle = document.createElement("div");
    cpTitle.className = "counterplay-title";
    cpTitle.textContent = "Opponent Counter-Play";
    cpBox.appendChild(cpTitle);
    cpList.slice(0, 3).forEach((cp) => {
      const item = document.createElement("div");
      item.className = "counterplay-item";
      const hdr = document.createElement("div");
      const b = document.createElement("b");
      b.textContent = cp.action || "Expected Response";
      hdr.appendChild(b);
      if (!oddsHidden && typeof cp.likelihood_pct === "number" && !Number.isNaN(cp.likelihood_pct)) {
        const lk = document.createElement("span");
        lk.style.color = "#fca5a5";
        lk.textContent = ` (${cp.likelihood_pct.toFixed(0)}%)`;
        hdr.appendChild(lk);
      }
      item.appendChild(hdr);
      if (cp.description) {
        const desc = document.createElement("div");
        desc.style.color = "#cbd5e1";
        desc.textContent = cp.description;
        item.appendChild(desc);
      }
      cpBox.appendChild(item);
    });
    body.appendChild(cpBox);
  }

  // 6. Collapsible Prize Map, Threats & Draw Odds
  const details = document.createElement("details");
  details.className = "coach-details";
  const summary = document.createElement("summary");
  summary.textContent = "Prize Map, Threats & Draw Odds";
  details.appendChild(summary);

  const mapDiv = document.createElement("div");
  mapDiv.style.margin = "8px 0";
  mapDiv.style.fontSize = "12px";
  const m1 = document.createElement("div");
  const m1b = document.createElement("b");
  m1b.textContent = "Your Easiest Map: ";
  m1.appendChild(m1b);
  m1.appendChild(document.createTextNode((c.your_easiest_map || []).join(" -> ") || "None"));
  mapDiv.appendChild(m1);
  const m2 = document.createElement("div");
  m2.style.marginTop = "4px";
  const m2b = document.createElement("b");
  m2b.textContent = "Opp Easiest Map: ";
  m2.appendChild(m2b);
  m2.appendChild(document.createTextNode((c.opponent_easiest_map || []).join(" -> ") || "None"));
  mapDiv.appendChild(m2);
  details.appendChild(mapDiv);

  const relDiv = document.createElement("div");
  relDiv.style.fontSize = "11px";
  relDiv.style.color = "#94a3b8";
  relDiv.style.marginBottom = "4px";
  relDiv.textContent = c.threat_reliability || "";
  details.appendChild(relDiv);

  if (c.threats && c.threats.length) {
    c.threats.slice(0, 4).forEach((t) => {
      const ti = document.createElement("div");
      ti.className = "threat-item";
      const hdr = document.createElement("div");
      const b = document.createElement("b");
      b.textContent = t.name || "";
      hdr.appendChild(b);
      if (!oddsHidden && typeof t.estimated_likelihood === "number" && typeof t.in_hand_prob === "number") {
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
      if (t.play_around_cost) {
        const cost = document.createElement("div");
        cost.style.color = "#94a3b8";
        cost.style.fontSize = "11px";
        cost.textContent = "Cost: " + t.play_around_cost;
        ti.appendChild(cost);
      }
      details.appendChild(ti);
    });
  } else {
    const emptyThr = document.createElement("div");
    emptyThr.style.fontSize = "12px";
    emptyThr.style.color = "#94a3b8";
    emptyThr.textContent = "No high-priority opponent threats right now.";
    details.appendChild(emptyThr);
  }

  if (!oddsHidden) {
    const entries = Object.entries(c.draw_and_prize_odds || {}).slice(0, 6);
    if (entries.length) {
      const tbl = document.createElement("table");
      tbl.className = "odds-table";
      const thead = document.createElement("thead");
      const htr = document.createElement("tr");
      ["Key Card", "Left", "Draw 1", "Prized"].forEach((col) => {
        const th = document.createElement("th");
        th.textContent = col;
        htr.appendChild(th);
      });
      thead.appendChild(htr);
      tbl.appendChild(thead);
      const tbody = document.createElement("tbody");
      entries.forEach(([k, v]) => {
        const tr = document.createElement("tr");
        [k, String(v.unseen_copies), v.draw_next_card_pct + "%", v.at_least_one_prized_pct + "%"].forEach((val) => {
          const td = document.createElement("td");
          td.textContent = val;
          tr.appendChild(td);
        });
        tbody.appendChild(tr);
      });
      tbl.appendChild(tbody);
      details.appendChild(tbl);
    }
  }
  body.appendChild(details);

  // 7. Post-Game Mistake Review
  if (c.mistake_review && (st.done || (c.mistake_review.top_mistakes && c.mistake_review.top_mistakes.length))) {
    const mr = c.mistake_review;
    const revSec = document.createElement("div");
    revSec.id = "coachReviewSection";
    revSec.className = "review-panel";
    const rTitle = document.createElement("div");
    rTitle.style.fontWeight = "700";
    rTitle.style.fontSize = "12.5px";
    rTitle.style.color = "#fde68a";
    rTitle.textContent = "Post-Game Mistake Review";
    revSec.appendChild(rTitle);
    if (mr.summary) {
      const sumDiv = document.createElement("div");
      sumDiv.style.fontSize = "11.5px";
      sumDiv.style.color = "#cbd5e1";
      sumDiv.style.marginTop = "3px";
      sumDiv.textContent = mr.summary;
      revSec.appendChild(sumDiv);
    }
    (mr.top_mistakes || []).slice(0, 3).forEach((m) => {
      const item = document.createElement("div");
      item.className = "review-item";
      const hdr = document.createElement("div");
      hdr.style.display = "flex";
      hdr.style.alignItems = "center";
      hdr.style.gap = "5px";
      hdr.appendChild(makeGradeBadge(m.grade || "INACCURACY"));
      const tSpan = document.createElement("span");
      let txt = `T${m.turn_number || "?"}: ${m.chosen_label || ""}`;
      if (!oddsHidden && typeof m.equity_delta_pct === "number") {
        txt += ` (${m.equity_delta_pct.toFixed(1)}%)`;
      }
      tSpan.textContent = txt;
      hdr.appendChild(tSpan);
      item.appendChild(hdr);
      if (m.best_label) {
        const bestDiv = document.createElement("div");
        bestDiv.style.color = "#86efac";
        bestDiv.textContent = "Best: " + m.best_label;
        item.appendChild(bestDiv);
      }
      revSec.appendChild(item);
    });
    body.appendChild(revSec);
  }
}

async function startMatch() {
  if (busy) return;
  const aiTier = document.getElementById("selAiLevel").value;
  setBusy(true, aiTier === "master" ? "Master AI initializing..." : "Starting match...");
  setUiMsg("Starting match...", false);
  try {
    const rawSeed = document.getElementById("inpSeed").value.trim();
    const payload = {
      player_deck: document.getElementById("selPlayerDeck").value,
      opp_deck: document.getElementById("selOppDeck").value,
      mode: document.getElementById("selMode").value,
      ai_level: aiTier,
      bo3: document.getElementById("chkBo3").checked,
      hide_odds: document.getElementById("chkHideOdds").checked,
      seed: rawSeed ? parseInt(rawSeed, 10) : null,
    };
    const st = await apiPost("/api/match/new", payload);
    setBusy(false);
    setUiMsg("Match running", false);
    renderState(st);
  } catch (err) {
    setBusy(false);
    setUiMsg("Error: " + err.message, true);
  }
}

async function sendAction(idx) {
  if (busy) return;
  const isMaster = currentState && currentState.ai_level === "master";
  setBusy(true, isMaster ? "Master AI thinking..." : "Resolving move...");
  const elapsed = Math.max(1, Math.round((Date.now() - lastPromptTs) / 1000));
  try {
    const st = await apiPost("/api/match/action", { action_index: idx, elapsed_seconds: elapsed });
    setBusy(false);
    renderState(st);
  } catch (err) {
    setBusy(false);
    setUiMsg("Action error: " + err.message, true);
  }
}

async function askCoach() {
  if (busy) return;
  setBusy(true, "Coach analyzing top 3 lines...");
  try {
    const res = await apiPost("/api/match/coach");
    setBusy(false);
    renderState(res.state);
  } catch (err) {
    setBusy(false);
    setUiMsg("Coach error: " + err.message, true);
  }
}

async function doUndo() {
  if (busy) return;
  setBusy(true, "Undoing move...");
  try {
    const st = await apiPost("/api/match/undo");
    setBusy(false);
    renderState(st);
  } catch (err) {
    setBusy(false);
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
  const btnCloseInspect = document.getElementById("btnCloseInspect");
  if (btnCloseInspect) btnCloseInspect.addEventListener("click", closeCardInspector);
  const inspectModalEl = document.getElementById("cardInspectModal");
  if (inspectModalEl) {
    inspectModalEl.addEventListener("click", (e) => {
      if (e.target === inspectModalEl) closeCardInspector();
    });
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeCardInspector();
      const dm = document.getElementById("discardModal");
      if (dm) dm.classList.remove("open");
      const cm = document.getElementById("coinFlipModal");
      if (cm) cm.classList.remove("open");
    }
  });
  const chkDeck = document.getElementById("chkShowFullDeck");
  if (chkDeck) chkDeck.addEventListener("change", renderVisualPickerGrid);
  const inpFilt = document.getElementById("inpPickerFilter");
  if (inpFilt) inpFilt.addEventListener("input", renderVisualPickerGrid);
  const btnConf = document.getElementById("btnPickerConfirm");
  if (btnConf) btnConf.addEventListener("click", confirmVisualPicker);
  const btnDec = document.getElementById("btnPickerDecline");
  if (btnDec) btnDec.addEventListener("click", declineVisualPicker);
  const btnCloseCoin = document.getElementById("btnCloseCoin");
  if (btnCloseCoin) {
    btnCloseCoin.addEventListener("click", () => {
      document.getElementById("coinFlipModal").classList.remove("open");
    });
  }
  const coinModalEl = document.getElementById("coinFlipModal");
  if (coinModalEl) {
    coinModalEl.addEventListener("click", (e) => {
      if (e.target === coinModalEl) coinModalEl.classList.remove("open");
    });
  }
  const btnClosePm = document.getElementById("btnClosePokeMenu");
  if (btnClosePm) btnClosePm.addEventListener("click", closePokeMenu);
  const pmEl = document.getElementById("pokeMenuModal");
  if (pmEl) pmEl.addEventListener("click", (e) => { if (e.target === pmEl) closePokeMenu(); });

  const ybEl = document.getElementById("yourBench");
  if (ybEl) { ybEl.addEventListener("dragover", onCardDragOver); ybEl.addEventListener("drop", onBenchDrop); }
  const tzEl = document.getElementById("trainerZone");
  if (tzEl) { tzEl.addEventListener("dragover", onCardDragOver); tzEl.addEventListener("drop", onTrainerZoneDrop); }
  const stEl = document.getElementById("stadiumSlot");
  if (stEl) { stEl.addEventListener("dragover", onCardDragOver); stEl.addEventListener("drop", onStadiumDrop); }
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


// ===== VISUAL CARD PICKER (DECK / HAND / BENCH / PRIZE CHECK) =====
function closeVisualPicker() {
  const m = document.getElementById("cardPickerModal");
  if (m) m.classList.remove("open");
  pickerSelectedUids = [];
}

function openVisualPicker(picker) {
  pickerSelectedUids = [];
  const modal = document.getElementById("cardPickerModal");
  if (!modal) return;
  document.getElementById("pickerModalTitle").textContent =
    picker.from_deck ? "Search Your Deck (Visual Picker & Prize Check)" : "Select Card(s)";
  document.getElementById("pickerTips").textContent = picker.tips || "Choose card(s) to continue.";
  const toggleWrap = document.getElementById("pickerDeckToggleWrap");
  const chk = document.getElementById("chkShowFullDeck");
  if (toggleWrap && chk) {
    toggleWrap.style.display = picker.from_deck ? "inline-flex" : "none";
    chk.checked = false;
  }
  const filt = document.getElementById("inpPickerFilter");
  if (filt) filt.value = "";
  const decBtn = document.getElementById("btnPickerDecline");
  if (decBtn) {
    decBtn.style.display = picker.min_select === 0 && picker.zero_action_index !== null && picker.zero_action_index !== undefined
      ? "inline-block"
      : "none";
  }
  renderVisualPickerGrid();
  modal.classList.add("open");
}

function renderVisualPickerGrid() {
  const picker = currentState && currentState.card_picker;
  if (!picker) return;
  const showFull = Boolean(document.getElementById("chkShowFullDeck") && document.getElementById("chkShowFullDeck").checked);
  const q = (document.getElementById("inpPickerFilter") ? document.getElementById("inpPickerFilter").value : "").trim().toLowerCase();
  const list = (picker.from_deck && showFull && picker.full_deck && picker.full_deck.length)
    ? picker.full_deck
    : picker.cards;

  const grid = document.getElementById("pickerCardsGrid");
  const filtered = q ? list.filter((c) => c.name.toLowerCase().includes(q)) : list;

  grid.innerHTML = filtered.map((c) => {
    const isSel = c.uid && pickerSelectedUids.includes(c.uid);
    const disCls = c.selectable ? "" : "disabled-card";
    const selCls = isSel ? "selected" : "";
    const badge = isSel ? `<span class="picker-check-badge">\u2713</span>` : "";
    const safePickImg = safeImgUrl(c.image_url);
    const imgHtml = safePickImg
      ? `<img src="${escapeHtml(safePickImg)}" alt="${escapeHtml(c.name)}" />`
      : `<div style="height:140px;display:flex;align-items:center;justify-content:center;color:#64748b;font-size:11px;">${escapeHtml(c.name)}</div>`;
    const clickAttr = c.selectable && c.uid ? `onclick="togglePickerCard('${c.uid}')"` : "";
    return `
      <div class="picker-card ${disCls} ${selCls}" ${clickAttr}>
        ${badge}
        ${imgHtml}
        <div class="picker-card-name">${escapeHtml(c.name)}</div>
        <div class="picker-card-zone">${escapeHtml(c.zone || "")}${c.hp ? " \u00b7 " + c.hp + " HP" : ""}</div>
      </div>
    `;
  }).join("");

  const key = pickerSelectedUids.slice().sort().join(",");
  const matchedIdx = picker.combo_to_action ? picker.combo_to_action[key] : undefined;
  const rangeTxt = picker.min_select === picker.max_select
    ? `${pickerSelectedUids.length} / ${picker.max_select}`
    : `${pickerSelectedUids.length} (${picker.min_select}\u2013${picker.max_select})`;
  document.getElementById("pickerSelectionCount").textContent = "Selected: " + rangeTxt;
  const confirmBtn = document.getElementById("btnPickerConfirm");
  confirmBtn.disabled = matchedIdx === undefined;
}

function togglePickerCard(uid) {
  const picker = currentState && currentState.card_picker;
  if (!picker) return;
  const idx = pickerSelectedUids.indexOf(uid);
  if (idx >= 0) {
    pickerSelectedUids.splice(idx, 1);
  } else {
    if (picker.max_select === 1) {
      pickerSelectedUids = [uid];
    } else if (pickerSelectedUids.length < picker.max_select) {
      pickerSelectedUids.push(uid);
    }
  }
  renderVisualPickerGrid();
}

function confirmVisualPicker() {
  const picker = currentState && currentState.card_picker;
  if (!picker) return;
  const key = pickerSelectedUids.slice().sort().join(",");
  const actIdx = picker.combo_to_action ? picker.combo_to_action[key] : undefined;
  if (actIdx === undefined) return;
  closeVisualPicker();
  sendAction(actIdx);
}

function declineVisualPicker() {
  const picker = currentState && currentState.card_picker;
  if (!picker || picker.zero_action_index === undefined || picker.zero_action_index === null) return;
  closeVisualPicker();
  sendAction(picker.zero_action_index);
}

// ===== DRAG & DROP FROM HAND =====
function clearDropHighlights() {
  document.querySelectorAll(".drop-highlight").forEach((el) => el.classList.remove("drop-highlight"));
}

function onHandDragStart(ev, handIdx) {
  activeDragHandIdx = handIdx;
  if (ev.dataTransfer) {
    ev.dataTransfer.setData("text/plain", String(handIdx));
    ev.dataTransfer.effectAllowed = "move";
  }
  if (ev.currentTarget) ev.currentTarget.classList.add("dragging");

  const hInfo = currentState && currentState.interactive && currentState.interactive.hand
    ? currentState.interactive.hand[String(handIdx)]
    : null;
  if (!hInfo) return;
  if (hInfo.play_bench !== null || (hInfo.hand_abilities && hInfo.hand_abilities.length)) {
    const rack = document.getElementById("yourBench");
    if (rack) rack.classList.add("drop-highlight");
  }
  if (hInfo.play_trainer !== null) {
    const tz = document.getElementById("trainerZone");
    if (tz) tz.classList.add("drop-highlight");
  }
  if (hInfo.play_stadium !== null) {
    const st = document.getElementById("stadiumSlot");
    if (st) st.classList.add("drop-highlight");
  }
  (hInfo.targets || []).forEach((t) => {
    const sel = `[data-drop-zone="${t.zone}"][data-drop-slot="${t.slot}"]`;
    const el = document.querySelector(sel);
    if (el) el.classList.add("drop-highlight");
  });
}

function onHandDragEnd(ev) {
  if (ev.currentTarget) ev.currentTarget.classList.remove("dragging");
  activeDragHandIdx = null;
  clearDropHighlights();
}

function onCardDragOver(ev) {
  ev.preventDefault();
}

function onPokemonDrop(ev, zone, slot) {
  ev.preventDefault();
  ev.stopPropagation();
  const hIdx = activeDragHandIdx;
  clearDropHighlights();
  if (hIdx === null || !currentState || !currentState.interactive) return;
  const hInfo = currentState.interactive.hand[String(hIdx)];
  if (!hInfo) return;
  const match = (hInfo.targets || []).find((t) => t.zone === zone && t.slot === slot);
  if (match) {
    sendAction(match.index);
  } else if (zone === "bench" && hInfo.play_bench !== null) {
    sendAction(hInfo.play_bench);
  }
}

function onBenchDrop(ev) {
  ev.preventDefault();
  const hIdx = activeDragHandIdx;
  clearDropHighlights();
  if (hIdx === null || !currentState || !currentState.interactive) return;
  const hInfo = currentState.interactive.hand[String(hIdx)];
  if (!hInfo) return;
  if (hInfo.play_bench !== null) {
    sendAction(hInfo.play_bench);
  } else if (hInfo.hand_abilities && hInfo.hand_abilities.length) {
    sendAction(hInfo.hand_abilities[0].index);
  }
}

function onTrainerZoneDrop(ev) {
  ev.preventDefault();
  const hIdx = activeDragHandIdx;
  clearDropHighlights();
  if (hIdx === null || !currentState || !currentState.interactive) return;
  const hInfo = currentState.interactive.hand[String(hIdx)];
  if (hInfo && hInfo.play_trainer !== null) {
    sendAction(hInfo.play_trainer);
  }
}

function onStadiumDrop(ev) {
  ev.preventDefault();
  const hIdx = activeDragHandIdx;
  clearDropHighlights();
  if (hIdx === null || !currentState || !currentState.interactive) return;
  const hInfo = currentState.interactive.hand[String(hIdx)];
  if (hInfo && hInfo.play_stadium !== null) {
    sendAction(hInfo.play_stadium);
  }
}

// ===== CLICK ON YOUR POKEMON -> ACTION MENU (ATTACKS / ABILITIES / RETREAT / INSPECT) =====
function closePokeMenu() {
  const m = document.getElementById("pokeMenuModal");
  if (m) m.classList.remove("open");
}

function onYourPokemonClick(zone, slot, inspectId) {
  openCardInspector(inspectId, { zone: zone, slot: slot });
}

function showCoinFlipModal(flip) {
  const modal = document.getElementById("coinFlipModal");
  if (!modal) return;
  const first = (flip.results && flip.results[0]) || "HEADS";
  const disc = document.getElementById("coinDisc");
  disc.textContent = flip.summary || first;
  disc.className = "coin-disc" + (first === "TAILS" ? " tails" : "");
  document.getElementById("coinResultTitle").textContent = flip.summary || first;
  document.getElementById("coinResultText").textContent = flip.text || "";
  modal.classList.add("open");
}
