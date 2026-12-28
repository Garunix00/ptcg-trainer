let activeFormatId = "standard_2026_27";
let formatsList = [];
let currentReplayFile = "";
let currentStep = 0;
let totalSteps = 0;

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
    .replace(/"/g, "\x26quot;");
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
  wrap.innerHTML = formatsList
    .map((f) => {
      const isAct = f.format_id === activeFormatId;
      const marks = (f.legal_regulation_marks || []).join(", ");
      return `
        <div class="fmt-card ${isAct ? "active" : ""}" onclick="selectFormat('${escapeHtml(f.format_id)}')">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;margin-bottom:5px;">
            <span class="badge badge-${escapeHtml(f.status)}">${escapeHtml(f.status)}</span>
            <span style="font-size:11px;color:#94a3b8;">Marks: ${escapeHtml(marks)}</span>
          </div>
          <div style="font-weight:700;font-size:13px;margin-bottom:4px;">${escapeHtml(f.name)}</div>
          <div style="font-size:11.5px;color:#94a3b8;">${escapeHtml(f.notes)}</div>
        </div>
      `;
    })
    .join("");

  const cur = formatsList.find((f) => f.format_id === activeFormatId);
  if (cur) {
    document.getElementById("activeFmtTag").innerHTML = `<span class="badge badge-${escapeHtml(cur.status)}">${escapeHtml(cur.name)}</span>`;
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
    .map((m) => `<b>${escapeHtml(m.name)}</b> (${m.hp}/${m.max_hp} HP${m.energy.length ? ", " + m.energy.join("/") : ""})`)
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
  try {
    await apiPost("/api/replays/resume", {
      filename: currentReplayFile,
      step_index: currentStep,
      mode: "coaching",
      ai_level: "strong",
    });
    window.location.href = "/";
  } catch (err) {
    setStatus("Resume error: " + err.message, true);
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

    setStatus("Hub Ready", false);
  } catch (err) {
    setStatus("Init error: " + err.message, true);
  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initHub);
} else {
  initHub();
}
