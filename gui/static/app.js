/* TSUMIKI-GUI v1.0 — Analog IC Schematic & Layout Co-Design Workbench
 * Supports Direct Hugging Face Hub (ZeroGPU / CUDA), Local vLLM, BYO API, and CPU Showcase Mode.
 */

const I18N = {
  en: {
    selectTaskTitle: "Select RC-PEX benchmark circuit",
    customSpice: "Custom SPICE",
    customSpiceTitle: "Paste any SKY130 SPICE .subckt netlist",
    bestOfK: "⚡ Best-of-K",
    bestOfKTitle: "Generate K candidates in parallel via TSUMIKI (Pass@K), auto-select best & compare",
    autoLayout: "✨ 1-Shot",
    autoLayoutTitle: "Generate 1 layout candidate from schematic",
    autoRepair: "🔄 Step",
    autoRepairTitle: "Run live step-by-step verify & DRC/LVS repair loop (rounds selectable next to button)",
    diffOverlay: "⇄ Diff",
    diffOverlayTitle: "Overlay previous layout (Before/After visual comparison)",
    capHeat: "◉ Cap",
    capHeatTitle: "Color routed nets by extracted parasitic capacitance (fF heatmap)",
    stopLoop: "⏹ Stop",
    runLayout: "▶ Run",
    runLayoutTitle: "Execute build(c) in sandbox and render GDS (Ctrl+S)",
    runGrade: "✓ Verify",
    runGradeTitle: "Run Magic DRC + Netgen LVS + KLayout + ngspice RC-PEX (or geometry check in CPU Space)",
    autoGrade: "Auto-Verify",
    autoGradeTitle: "Automatically run verification after layout generation",
    runPex: "RC-PEX",
    runPexTitle: "Run post-layout ngspice RC-PEX electrical verification",
    undoTitle: "Undo (Ctrl+Z)",
    redoTitle: "Redo (Ctrl+Shift+Z)",
    downloadGdsTitle: "Download output.gds",
    llmConfigTitle: "LLM model & endpoint settings",
    paneSchematic: "📐 Schematic & Netlist",
    tabSchem: "Schematic",
    tabDevices: "Devices",
    tabNets: "Nets",
    schemHint: "Click device/net to cross-probe (scroll to zoom)",
    toolSelect: "↖ Select/Move",
    toolSelectTitle: "Select / Drag-Move (S)",
    toolPan: "✋ Pan",
    toolPanTitle: "Pan (H / Middle-click / Shift+Drag)",
    toolRuler: "📏 Ruler",
    toolRulerTitle: "Distance Ruler (K)",
    clearRulers: "Clear",
    rotCcwTitle: "Rotate CCW 90° (Shift+R)",
    rotCwTitle: "Rotate CW 90° (R)",
    mirrorTitle: "Mirror X (M)",
    flipTitle: "Flip S/D (X)",
    guardTitle: "Toggle Guard Ring (G)",
    addRingTitle: "Add wide VDD/VSS power_ring directive",
    shieldNetTitle: "Add VSS shield_net directive for selected net",
    fitTitle: "Fit View (F)",
    stipple: "Stipple",
    drcOverlay: "DRC",
    metaOverlay: "Pins",
    applyProp: "Apply",
    nudgeHint: "Arrow keys: nudge by Snap",
    tabCopilot: "🤖 LLM FB",
    tabVerify: "🔍 DRC/LVS/PEX",
    fbPlaceholder: "Give natural-language feedback (e.g. 'Place M1/M2 in a common-centroid row', 'Fix DRC/LVS errors', 'Improve RC-PEX gain/offset').\nCurrent build(c) (including manual edits), selection, and verification report are automatically attached.",
    fbContext: "Context: Code + Selection + DRC/LVS/PEX",
    askLlm: "💬 Discuss",
    askLlmTitle: "Ask/discuss with the LLM about DRC/LVS/PEX or layout strategy without overwriting code",
    clearChat: "Clear",
    sendFb: "▶ Edit Layout (Ctrl+Enter)",
    runCodeBtn: "▶ Run (Ctrl+S)",
    spiceModalTitle: "Import Custom SPICE Netlist",
    spiceTaskIdLbl: "Circuit Name (Task ID)",
    spiceBodyLbl: "SPICE `.subckt` (SKY130: `nfet`, `pfet`, `cap_mim`, `res_high_po`)",
    cancel: "Cancel",
    loadSpice: "Load Circuit",
    llmModalTitle: "LLM Backend Settings",
    cfgProviderLbl: "Provider / Model",
    cfgBaseUrlLbl: "Base URL (Local vLLM / OpenAI-compatible; unused for HF Hub Direct)",
    cfgModelLbl: "Model Name / HF Adapter ID",
    cfgApiKeyLbl: "API Key (leave empty for HF Hub Direct / local vLLM)",
    cfgTempLbl: "Temperature (TSUMIKI optimal: 0.6)",
    cfgFallbackLbl: "Auto-fallback to Showcase / Heuristic if offline",
    testConn: "Test Connection",
    close: "Close",
    save: "Save",
    unselectedHud: "Unselected (Click device/net · Drag/Arrows move · R rotate · F fit)",
    emptyCanvas: "Click '⚡ Best-of-K', '🔄 Step (5R)', or '✨ 1-Shot' to synthesize SKY130 GDS",
    noVerifyYet: "No verification results yet. Click '✓ Verify' in the top bar.",
    execLogEmpty: "Execution log will appear here.",
    gdsNotGen: "No GDS yet",
    devCols: ["Device", "Kind", "W/L", "nf/m", "Nets"],
    netCols: ["Net", "Type", "Cap (fF)", "Connected Pins"],
    chips: [
      { label: "Fix DRC", fb: "Fix all Magic/KLayout DRC violations cleanly." },
      { label: "Fix LVS", fb: "Fix all LVS mismatches (opens, shorts, swapped terminals)." },
      { label: "Pass RC-PEX", fb: "Optimize symmetry, matching, and routing to pass all RC-PEX electrical specs." },
      { label: "Common-Centroid", fb: "Place the matched/differential pair symmetrically in a common-centroid row." },
      { label: "Power Ring", fb: "Add a bold wide VDD/VSS power_ring with multi-cut vias and clean boundary pins." },
    ],
    serveHint:
      "Serve TSUMIKI locally with vLLM (Hugging Face Hub LoRA):\n" +
      "  bash scripts/serve_tsumiki_9b.sh   # 1x GPU (Qwen/Qwen3.5-9B + keio-csg/tsumiki-9b-lora)\n" +
      "  bash scripts/serve_tsumiki_27b.sh  # 1x 48GB+ or 2x GPU (keio-csg/tsumiki-27b-fp8)",
  },
  ja: {
    selectTaskTitle: "RC-PEX ベンチマーク回路を選択",
    customSpice: "SPICE入力",
    customSpiceTitle: "任意のSKY130 SPICE .subcktを貼り付け",
    bestOfK: "⚡ 並列Best-of-K",
    bestOfKTitle: "TSUMIKIでK候補を並列生成→自動採点し最良候補を選択＆比較切替",
    autoLayout: "✨ 1発生成",
    autoLayoutTitle: "スケマから1候補生成",
    autoRepair: "🔄 逐次修復",
    autoRepairTitle: "検証・DRC/LVS自動修正ループを1ラウンドずつライブ実行（右の回数で上限指定）",
    diffOverlay: "⇄ 差分",
    diffOverlayTitle: "直前レイアウトとの Before/After 差分をオーバーレイ比較",
    capHeat: "◉ 容量",
    capHeatTitle: "抽出寄生容量(fF)に応じて配線ネットをヒートマップ着色",
    stopLoop: "⏹ 停止",
    runLayout: "▶ 実行",
    runLayoutTitle: "現在のbuild(c)を実行してGDSを再描画 (Ctrl+S)",
    runGrade: "✓ 検証",
    runGradeTitle: "Magic DRC + Netgen LVS + KLayout + ngspice RC-PEXを実行（CPU環境では幾何検証）",
    autoGrade: "自動検証",
    autoGradeTitle: "レイアウト生成後に自動で検証を実行",
    runPex: "RC-PEX",
    runPexTitle: "ngspice ポストレイアウト RC-PEX 電気特性検証を実行",
    undoTitle: "元に戻す (Ctrl+Z)",
    redoTitle: "やり直す (Ctrl+Shift+Z)",
    downloadGdsTitle: "output.gds をダウンロード",
    llmConfigTitle: "LLMモデル・エンドポイント設定",
    paneSchematic: "📐 回路図 & ネットリスト",
    tabSchem: "回路図",
    tabDevices: "素子表",
    tabNets: "ネット",
    schemHint: "素子/ネットをクリックでレイアウトと連動（ホイールでズーム）",
    toolSelect: "↖ 選択/移動",
    toolSelectTitle: "選択 / ドラッグ移動 (S)",
    toolPan: "✋ パン",
    toolPanTitle: "パン (H / 中ボタン / Shift+ドラッグ)",
    toolRuler: "📏 ルーラー",
    toolRulerTitle: "距離計測ルーラー (K)",
    clearRulers: "消去",
    rotCcwTitle: "反時計回り 90° (Shift+R)",
    rotCwTitle: "時計回り 90° (R)",
    mirrorTitle: "X軸反転 Mirror (M)",
    flipTitle: "S/D反転 Flip (X)",
    guardTitle: "Guard Ring ON/OFF (G)",
    addRingTitle: "太幅 VDD/VSS power_ring を追加",
    shieldNetTitle: "選択中ネットに VSS shield_net を追加",
    fitTitle: "全体表示 (F)",
    stipple: "パターン",
    drcOverlay: "DRC枠",
    metaOverlay: "ピン",
    applyProp: "適用",
    nudgeHint: "矢印キー: Snap単位で微調整",
    tabCopilot: "🤖 LLM FB",
    tabVerify: "🔍 DRC/LVS/PEX",
    fbPlaceholder: "LLMへの指示を入力（例：「差動対をコモンセントロイドにして」「DRCエラー直して」「RC-PEXを満たすように配線改善」）\n人手修正後のコード・選択素子・最新検証結果が自動で渡されます。",
    fbContext: "文脈: コード + 選択 + DRC/LVS/PEX",
    askLlm: "💬 相談",
    askLlmTitle: "コードを書き換えずにDRC/LVS/PEXや配置方針をLLMと会話",
    clearChat: "消去",
    sendFb: "▶ 修正適用 (Ctrl+Enter)",
    runCodeBtn: "▶ 実行 (Ctrl+S)",
    spiceModalTitle: "SPICE ネットリスト入力",
    spiceTaskIdLbl: "回路名 (Task ID)",
    spiceBodyLbl: "SPICE `.subckt` (SKY130: `nfet`, `pfet`, `cap_mim`, `res_high_po`)",
    cancel: "キャンセル",
    loadSpice: "読み込む",
    llmModalTitle: "LLM バックエンド設定",
    cfgProviderLbl: "プロバイダ / モデル",
    cfgBaseUrlLbl: "Base URL (ローカルvLLM / OpenAI互換。HF Hub Directでは空欄)",
    cfgModelLbl: "Model Name / HF Adapter ID",
    cfgApiKeyLbl: "API Key (HF Hub Direct / ローカルvLLMは空欄でOK)",
    cfgTempLbl: "Temperature (TSUMIKI 推奨: 0.6)",
    cfgFallbackLbl: "オフライン時は検証済みショーケース / Heuristicへ自動フォールバック",
    testConn: "接続テスト",
    close: "閉じる",
    save: "保存",
    unselectedHud: "未選択（クリックで選択 · ドラッグ/矢印で移動 · R回転 · F全体）",
    emptyCanvas: "上部の「⚡ 並列Best-of-K」「🔄 逐次修復 (5R)」「✨ 1発生成」で GDS を生成してください",
    noVerifyYet: "まだ検証は実行されていません。上部の「✓ 検証」を押してください。",
    execLogEmpty: "実行ログがここに表示されます。",
    gdsNotGen: "GDS未生成",
    devCols: ["素子", "種別", "W/L", "nf/m", "接続ネット"],
    netCols: ["ネット", "属性", "容量 (fF)", "接続端子"],
    chips: [
      { label: "DRC修正", fb: "DRCエラーをすべて解消して" },
      { label: "LVS修正", fb: "LVS不一致（未接続・ショート・端子ミス）を直して" },
      { label: "PEX特性改善", fb: "RC-PEXの電気特性（利得・オフセット・周波数等）を満たすように対称配置と配線を改善して" },
      { label: "対称/CC化", fb: "差動対をコモンセントロイド/対称配置に改善して" },
      { label: "電源強化", fb: "VDD/VSSのpower_ringを太くして配置を整えて" },
    ],
    serveHint:
      "TSUMIKI をローカル GPU (vLLM) で起動する例:\n" +
      "  bash scripts/serve_tsumiki_9b.sh   # 1x GPU (Qwen/Qwen3.5-9B + keio-csg/tsumiki-9b-lora)\n" +
      "  bash scripts/serve_tsumiki_27b.sh  # 1x 48GB+ or 2x GPU (keio-csg/tsumiki-27b-fp8)",
  },
};

const MODEL_PRESETS = {
  hf_9b: {
    provider: "hf_local",
    base_url: "",
    model: "keio-csg/tsumiki-9b-lora",
    base_model: "Qwen/Qwen3.5-9B",
    temperature: 0.6,
  },
  hf_27b: {
    provider: "hf_local",
    base_url: "",
    model: "keio-csg/tsumiki-27b-lora",
    base_model: "Qwen/Qwen3.8-27B",
    temperature: 0.6,
  },
  vllm_27b: {
    provider: "tsumiki_27b",
    base_url: "http://127.0.0.1:8000/v1",
    model: "tsumiki-27b",
    base_model: "Qwen/Qwen3.8-27B",
    temperature: 0.6,
  },
  vllm_9b: {
    provider: "tsumiki_9b",
    base_url: "http://127.0.0.1:8000/v1",
    model: "tsumiki-9b",
    base_model: "Qwen/Qwen3.5-9B",
    temperature: 0.6,
  },
  heuristic: {
    provider: "heuristic",
    base_url: "",
    model: "heuristic",
    base_model: "",
    temperature: 0.0,
  },
};

const state = {
  lang: "en",
  tasks: [],
  task: null,
  schematic: null,
  code: "",
  history: [],
  historyIdx: -1,
  snapshots: [], // [{ label, code, viewer, meta, grade }]
  activeSnapshotIdx: -1,
  chatMessages: [], // [{ role: 'user'|'assistant', content }]
  stopLoopRequested: false,
  viewer: null,
  meta: null,
  prevMeta: null,
  prevViewer: null,
  grade: null,
  execError: null,
  visibleLayers: new Set(),
  stippleEnabled: true,
  stippleCache: {},
  showDiff: false,
  showCapHeat: false,
  selectedItem: null,
  selectedNet: null,
  highlightDrcBox: null,
  tool: "select",
  snapUm: 0.1,
  showDrc: true,
  showMeta: true,
  rulers: [],
  rulerDraft: null,
  cam: { cx: 0, cy: 0, pxPerUm: 35, initialized: false },
  schemCam: { x: 0, y: 0, k: 1 },
  drag: null,
  hfGpu: { available: false, zero_gpu: false, cuda: false, gpu_name: null },
  magicAvailable: false,
  llmReachable: false,
  llmCfg: {
    provider: "hf_local",
    base_url: "",
    model: "keio-csg/tsumiki-9b-lora",
    base_model: "Qwen/Qwen3.5-9B",
    api_key: "",
    temperature: 0.6,
    fallback_heuristic: true,
  },
};

const $ = (id) => document.getElementById(id);
const T = (key) => (I18N[state.lang] || I18N.en)[key] || key;

function escapeHtml(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function loadPreferences() {
  try {
    const savedLang = localStorage.getItem("tsumiki_gui_lang_v4");
    if (savedLang === "en" || savedLang === "ja") state.lang = savedLang;
    const raw = localStorage.getItem("tsumiki_gui_llm_cfg_v4");
    if (raw) Object.assign(state.llmCfg, JSON.parse(raw));
  } catch {}
}

function applyLanguage() {
  document.documentElement.lang = state.lang;
  $("btnLangToggle").textContent = state.lang === "en" ? "日本語" : "EN";
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    const k = el.dataset.i18n;
    if (I18N[state.lang][k]) el.textContent = I18N[state.lang][k];
  });
  document.querySelectorAll("[data-i18n-title]").forEach((el) => {
    const k = el.dataset.i18nTitle;
    if (I18N[state.lang][k]) el.title = I18N[state.lang][k];
  });
  document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
    const k = el.dataset.i18nPlaceholder;
    if (I18N[state.lang][k]) el.placeholder = I18N[state.lang][k];
  });
  $("cfgServeHint").textContent = T("serveHint");
  renderQuickChips();
  renderTaskSelectOptions();
  renderLeftTables();
  renderLsw();
  updateSelectionHud();
  renderVerifySummary();
  drawLayout();
}

function renderQuickChips() {
  const wrap = $("quickChips");
  wrap.innerHTML = "";
  for (const ch of T("chips")) {
    const btn = document.createElement("button");
    btn.className = "chip";
    btn.textContent = ch.label;
    btn.onclick = () => callLlm("feedback", ch.fb);
    wrap.appendChild(btn);
  }
}

function currentModelLabel() {
  const p = state.llmCfg.provider;
  if (p === "hf_local") {
    const m = state.llmCfg.model || "keio-csg/tsumiki-9b-lora";
    return m.includes("27b") ? `TSUMIKI-27B (${m})` : `TSUMIKI-9B (${m})`;
  }
  if (p === "tsumiki_27b") return `TSUMIKI-27B (${state.llmCfg.model || "tsumiki-27b"})`;
  if (p === "tsumiki_9b") return `TSUMIKI-9B (${state.llmCfg.model || "tsumiki-9b"})`;
  if (p === "heuristic") return "Heuristic (Offline CPU)";
  return `${p}:${state.llmCfg.model || "model"}`;
}

function detectPresetKey(cfg) {
  if (cfg.provider === "heuristic") return "heuristic";
  if (cfg.provider === "hf_local") {
    if ((cfg.model || "").includes("27b")) return "hf_27b";
    return "hf_9b";
  }
  if (cfg.provider === "tsumiki_27b") return "vllm_27b";
  if (cfg.provider === "tsumiki_9b") return "vllm_9b";
  return null;
}

function updateLlmBadge() {
  const sel = $("modelQuickSelect");
  if (sel) {
    const key = detectPresetKey(state.llmCfg);
    if (key) sel.value = key;
  }
  const dot = $("llmStatusDot");
  if (dot) {
    dot.classList.toggle("online", state.llmReachable);
    dot.classList.toggle("offline", !state.llmReachable);
    if (state.llmCfg.provider === "hf_local") {
      if (state.hfGpu && state.hfGpu.available) {
        const hw = state.hfGpu.zero_gpu ? "ZeroGPU" : (state.hfGpu.gpu_name || "CUDA");
        dot.title = `ZeroGPU/CUDA Live (${hw}): ${currentModelLabel()}`;
      } else {
        dot.title = `CPU Demo Mode (Instant SKY130 compiler + verified TSUMIKI-27B showcase). Attach GPU or set endpoint in ⚙.`;
      }
    } else {
      dot.title = state.llmReachable
        ? `Connected: ${currentModelLabel()} (${state.llmCfg.base_url || "local"})`
        : `Offline: ${currentModelLabel()} (${state.llmCfg.base_url || "-"})`;
    }
  }
}

function switchRightTab(tabName) {
  const container = $("rightTabs");
  if (!container) return;
  const btn = container.querySelector(`.tab-btn[data-tab="${tabName}"]`);
  if (!btn) return;
  const pane = container.closest(".pane");
  container.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
  btn.classList.add("active");
  pane.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
  const panel = $(`tab-${tabName}`);
  if (panel) panel.classList.add("active");
}

function syncCheckChips() {
  const autoOn = Boolean($("chkAutoGrade") && $("chkAutoGrade").checked);
  const pexOn = Boolean($("chkRunPex") && $("chkRunPex").checked);
  const hasPex = Boolean(state.task && state.task.has_pex);
  if ($("lblAutoGrade")) $("lblAutoGrade").classList.toggle("active", autoOn);
  if ($("lblRunPex")) {
    $("lblRunPex").classList.toggle("active", pexOn);
    $("lblRunPex").classList.toggle("na", Boolean(state.task) && !hasPex);
    $("lblRunPex").title = !state.task || hasPex
      ? (pexOn ? "RC-PEX ON: ngspice post-layout electrical simulation enabled" : "RC-PEX OFF: DRC + LVS + KLayout only (faster)")
      : "Selected circuit has no RC-PEX testbench (DRC/LVS/KLayout only)";
  }
  updateStagePills();
}

async function probeLlmStatus() {
  try {
    const res = await apiJson("/api/llm/status", "POST", state.llmCfg);
    state.llmReachable = Boolean(res.reachable);
    if (state.llmCfg.provider === "hf_local") {
      state.hfGpu = {
        available: Boolean(res.reachable),
        zero_gpu: res.mode === "zerogpu",
        cuda: res.mode === "cuda",
        gpu_name: res.gpu_name || null,
      };
    }
  } catch {
    state.llmReachable = false;
  }
  updateLlmBadge();
}

// =====================================================================
// LIVE ACTIVITY / PROGRESS / ETA HUD
// =====================================================================
const activity = { timerId: null, startedAt: 0, etaTarget: 15, stage: "", detail: "", pct: 10 };

function startActivity(stage, detail, etaSec = 15, pct = 12) {
  activity.startedAt = performance.now();
  activity.etaTarget = Math.max(1, Number(etaSec) || 15);
  activity.stage = stage;
  activity.detail = detail || "";
  activity.pct = pct;
  $("activityOverlay").classList.remove("hidden");
  renderActivityHud();
  if (activity.timerId) clearInterval(activity.timerId);
  activity.timerId = setInterval(renderActivityHud, 120);
}

function updateActivity({ stage, detail, etaSec, pct } = {}) {
  if (stage !== undefined) activity.stage = stage;
  if (detail !== undefined) activity.detail = detail;
  if (etaSec !== undefined) {
    const elapsed = (performance.now() - activity.startedAt) / 1000;
    activity.etaTarget = elapsed + Math.max(0, Number(etaSec) || 0);
  }
  if (pct !== undefined) activity.pct = Math.max(4, Math.min(99, Number(pct)));
  renderActivityHud();
}

function renderActivityHud() {
  const elapsed = (performance.now() - activity.startedAt) / 1000;
  const rem = Math.max(0, Math.ceil(activity.etaTarget - elapsed));
  const etaTxt = rem > 0 ? `ETA ~${rem}s` : (state.lang === "en" ? "finishing..." : "まもなく完了...");
  $("activityStage").textContent = activity.stage;
  $("activityDetail").textContent = activity.detail;
  $("activityTimer").textContent = `${elapsed.toFixed(1)}s · ${etaTxt}`;
  const autoPct = Math.min(94, activity.pct + Math.min(18, elapsed * 0.6));
  $("activityFill").style.width = `${Math.max(activity.pct, autoPct).toFixed(1)}%`;
}

function stopActivity() {
  if (activity.timerId) {
    clearInterval(activity.timerId);
    activity.timerId = null;
  }
  $("activityOverlay").classList.add("hidden");
}

function setStatus(msg, isErr = false) {
  const el = $("statusMsg");
  el.textContent = msg;
  el.style.color = isErr ? "#fca5a5" : "#8b98ab";
}

function appendChat(role, text, record = true) {
  const box = $("chatHistory");
  const div = document.createElement("div");
  div.className = `chat-msg ${role}`;
  div.textContent = text;
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
  if (record && (role === "user" || role === "assistant")) {
    state.chatMessages.push({ role, content: text });
    if (state.chatMessages.length > 20) state.chatMessages.shift();
  }
}

function pushHistory(code) {
  if (state.history[state.historyIdx] === code) return;
  state.history = state.history.slice(0, state.historyIdx + 1);
  state.history.push(code);
  state.historyIdx = state.history.length - 1;
}

function setCode(code, record = true) {
  state.code = code;
  $("codeEditor").value = code;
  if (record) pushHistory(code);
}

function recordSnapshot(label) {
  state.snapshots.push({
    label,
    code: state.code,
    viewer: state.viewer,
    meta: state.meta,
    grade: state.grade,
  });
  if (state.snapshots.length > 12) state.snapshots.shift();
  state.activeSnapshotIdx = state.snapshots.length - 1;
  renderTimeline();
}

function renderTimeline() {
  const bar = $("timelineBar");
  bar.innerHTML = "";
  state.snapshots.forEach((snap, idx) => {
    const btn = document.createElement("button");
    btn.className = `tl-pill ${idx === state.activeSnapshotIdx ? "active" : ""}`;
    const drc = snap.grade ? snap.grade.drc_count : null;
    const badge = drc === 0 && snap.grade?.lvs_match ? "✓" : (drc != null ? `D${drc}` : "");
    btn.textContent = badge ? `${snap.label}:${badge}` : snap.label;
    btn.onclick = () => {
      state.activeSnapshotIdx = idx;
      setCode(snap.code, false);
      state.viewer = snap.viewer;
      state.meta = snap.meta;
      state.grade = snap.grade;
      renderTimeline();
      renderLsw();
      renderVerifySummary();
      renderLeftTables();
      updateStagePills();
      drawLayout();
    };
    bar.appendChild(btn);
  });
}

async function apiJson(url, method = "GET", body = null) {
  const opts = { method, headers: {} };
  if (body !== null) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(url, opts);
  return await res.json();
}

function updateStagePills() {
  const pills = document.querySelectorAll("#stagePills .pill");
  const g = state.grade;
  const hasExec = Boolean(state.viewer);
  const pexOn = Boolean($("chkRunPex") && $("chkRunPex").checked);
  const hasPex = Boolean(state.task && state.task.has_pex);

  pills.forEach((p) => {
    const k = p.dataset.stage;
    p.classList.remove("pass", "fail", "off");
    if (k === "exec") {
      if (state.execError) p.classList.add("fail");
      else if (hasExec) p.classList.add("pass");
      return;
    }
    if (k === "PEX") {
      if (g && g.stages && g.stages.PEX !== null && g.stages.PEX !== undefined) {
        p.textContent = g.pex_electrical && g.pex_electrical.total_count
          ? `RC-PEX ${g.pex_electrical.passed_count}/${g.pex_electrical.total_count}`
          : "RC-PEX";
        p.classList.add(g.stages.PEX ? "pass" : "fail");
      } else if (!pexOn) {
        p.textContent = "RC-PEX: OFF";
        p.classList.add("off");
      } else if (state.task && !hasPex) {
        p.textContent = "RC-PEX: N/A";
        p.classList.add("off");
      } else {
        p.textContent = "RC-PEX";
      }
      return;
    }
    if (g && g.stages && k in g.stages && g.stages[k] !== null && g.stages[k] !== undefined) {
      p.classList.add(g.stages[k] ? "pass" : "fail");
    }
  });

  const vBtn = document.querySelector('#rightTabs .tab-btn[data-tab="verify"]');
  if (vBtn) {
    const baseLbl = T("tabVerify");
    if (g && g.pex_electrical && g.pex_electrical.ran && g.pex_electrical.total_count) {
      vBtn.textContent = `${baseLbl} (${g.pex_electrical.passed_count}/${g.pex_electrical.total_count})`;
    } else if (g && g.lightweight_mode) {
      vBtn.textContent = `${baseLbl} ${g.structure?.pass ? "✓" : "!"}`;
    } else if (g) {
      vBtn.textContent = `${baseLbl} ${g.drc_count === 0 && g.lvs_match ? "✓" : "!"}`;
    } else {
      vBtn.textContent = baseLbl;
    }
  }
}

// =====================================================================
// STIPPLE PATTERNS
// =====================================================================
function getStipplePattern(ctx, key, color) {
  const cacheKey = `${key}:${color}`;
  if (state.stippleCache[cacheKey]) return state.stippleCache[cacheKey];
  const off = document.createElement("canvas");
  off.width = 8;
  off.height = 8;
  const octx = off.getContext("2d");
  octx.strokeStyle = color;
  octx.fillStyle = color;

  if (key === "nwell") {
    octx.lineWidth = 1;
    octx.beginPath(); octx.moveTo(0, 8); octx.lineTo(8, 0); octx.stroke();
  } else if (key === "diff" || key === "tap") {
    octx.fillRect(1, 1, 2, 2); octx.fillRect(5, 5, 2, 2);
  } else if (key === "poly" || key === "res_id") {
    octx.lineWidth = 1.4;
    octx.beginPath(); octx.moveTo(0, 0); octx.lineTo(8, 8); octx.stroke();
  } else if (key === "m1" || key === "m3") {
    octx.lineWidth = 1.2;
    octx.beginPath(); octx.moveTo(0, 2); octx.lineTo(8, 2); octx.moveTo(0, 6); octx.lineTo(8, 6); octx.stroke();
  } else if (key === "m2" || key === "m4") {
    octx.lineWidth = 1.2;
    octx.beginPath(); octx.moveTo(2, 0); octx.lineTo(2, 8); octx.moveTo(6, 0); octx.lineTo(6, 8); octx.stroke();
  } else if (key === "capm") {
    octx.lineWidth = 1;
    octx.beginPath(); octx.moveTo(0, 0); octx.lineTo(8, 8); octx.moveTo(8, 0); octx.lineTo(0, 8); octx.stroke();
  } else {
    octx.fillRect(0, 0, 8, 8);
  }

  const pat = ctx.createPattern(off, "repeat");
  state.stippleCache[cacheKey] = pat;
  return pat;
}

const VIA_LAYER_KEYS = new Set(["licon", "mcon", "via1", "via2", "via3", "via4"]);

// =====================================================================
// TASK LOADING & TOPOLOGY-AWARE ANALOG SCHEMATIC
// =====================================================================
function renderTaskSelectOptions() {
  const sel = $("taskSelect");
  const cur = sel.value || (state.task && state.task.id) || "";
  sel.innerHTML = "";
  for (const t of state.tasks) {
    const opt = document.createElement("option");
    opt.value = t.id;
    const lbl = state.lang === "en" ? (t.label_en || t.id) : (t.label_ja || t.id);
    opt.textContent = `${lbl} (${t.device_count}d)`;
    sel.appendChild(opt);
  }
  if (cur && state.tasks.some((t) => t.id === cur)) sel.value = cur;
}

async function autoLoadShowcaseLayout() {
  if (!state.task) return;
  try {
    startActivity(
      "SKY130 Showcase Compile",
      "Loading verified TSUMIKI-27B layout & compiling live SKY130 GDS...",
      4,
      30
    );
    const data = await apiJson("/api/llm", "POST", {
      task: state.task,
      mode: "generate",
      code: "",
      feedback: "",
      llm_cfg: state.llmCfg,
      lang: state.lang,
      auto_run: true,
      level: "L1",
    });
    if (data && data.ok && data.code) {
      setCode(data.code, true);
      state.cam.initialized = false;
      applyExecutionResult(data.execution, data.viewer);
      if (data.message) appendChat("assistant", data.message);
      recordSnapshot("Showcase");
      setStatus(
        "CPU Demo Mode: Instant SKY130 compiler + verified TSUMIKI-27B showcase. Attach ZeroGPU/GPU or set an endpoint in ⚙ for live LLM synthesis."
      );
    }
  } catch (err) {
    console.warn("Showcase auto-load skipped:", err);
  } finally {
    stopActivity();
  }
}

async function initTasks() {
  const health = await apiJson("/api/health").catch(() => null);
  if (health) {
    state.magicAvailable = Boolean(health.magic_available);
    if (health.hf_gpu) {
      state.hfGpu = health.hf_gpu;
    }
    if (health.defaults && !localStorage.getItem("tsumiki_gui_llm_cfg_v4")) {
      state.llmCfg.provider = health.defaults.provider || "hf_local";
      state.llmCfg.model = health.defaults.model || "keio-csg/tsumiki-9b-lora";
      state.llmCfg.base_model = health.defaults.base_model || "Qwen/Qwen3.5-9B";
      state.llmCfg.base_url = state.llmCfg.provider === "hf_local" ? "" : (health.defaults.base_url || "http://127.0.0.1:8000/v1");
    }
  }
  await probeLlmStatus();

  const data = await apiJson("/api/tasks");
  if (!data.ok) return setStatus("Failed to load tasks", true);
  state.tasks = data.tasks;
  renderTaskSelectOptions();
  if (state.tasks.length > 0) {
    $("taskSelect").value = state.tasks[0].id;
    await loadTask(state.tasks[0].id);

    if (state.hfGpu && state.hfGpu.available) {
      state.llmReachable = true;
      updateLlmBadge();
      const hw = state.hfGpu.zero_gpu ? "ZeroGPU" : (state.hfGpu.gpu_name || "CUDA");
      setStatus(`ZeroGPU/CUDA Live (${hw}) · Ready to synthesize with ${currentModelLabel()}.`);
    } else {
      setStatus(
        "CPU Demo Mode: Instant SKY130 compiler + verified TSUMIKI-27B showcase. Attach ZeroGPU/GPU or set an endpoint in ⚙ for live LLM synthesis."
      );
      await autoLoadShowcaseLayout();
    }
  }
}

async function loadTask(taskId) {
  setStatus(state.lang === "en" ? `Loading ${taskId}...` : `タスク ${taskId} 読み込み中...`);
  const data = await apiJson(`/api/task/${encodeURIComponent(taskId)}`);
  if (!data.ok) return setStatus(data.error || "Load failed", true);
  applyLoadedTask(data.task, data.schematic);
}

function applyLoadedTask(task, schematic) {
  state.task = task;
  state.schematic = schematic;
  state.viewer = null;
  state.meta = null;
  state.grade = null;
  state.execError = null;
  state.selectedItem = null;
  state.selectedNet = null;
  state.highlightDrcBox = null;
  state.rulers = [];
  state.snapshots = [];
  state.activeSnapshotIdx = -1;
  state.chatMessages = [];
  state.schemCam = { x: 0, y: 0, k: 1 };
  state.cam.initialized = false;
  setCode("", true);
  $("execLog").textContent = T("execLogEmpty");
  $("chatHistory").innerHTML = "";
  renderTimeline();

  const name = state.lang === "en" ? (task.label_en || task.id) : (task.label_ja || task.id);
  const modelLabel = currentModelLabel();
  const welcome = state.lang === "en"
    ? `Loaded "${name}" (${task.devices.length} devices, ${task.ports.length} ports).\nClick "⚡ Best-of-K", "🔄 Step (5R)", or "✨ 1-Shot" to synthesize and verify with ${modelLabel}.`
    : `「${name}」（素子 ${task.devices.length} / ピン ${task.ports.length}）を読み込みました。\n上部の「⚡ 並列Best-of-K」「🔄 逐次修復 (5R)」「✨ 1発生成」で ${modelLabel} によるレイアウト生成＋検証ができます。`;
  appendChat("assistant", welcome);

  renderSchematic();
  renderLeftTables();
  renderLsw();
  renderVerifySummary();
  updateSelectionHud();
  drawLayout();
  syncCheckChips();
  setStatus(`Loaded ${name} (${task.devices.length} devs, bound ${task.area_bound_um2 || "-"} µm²)`);
}

function netColor(netName) {
  const u = (netName || "").toUpperCase();
  if (u.includes("VDD") || u.includes("VPWR")) return "#f87171";
  if (u.includes("VSS") || u.includes("GND")) return "#60a5fa";
  const palette = ["#34d399", "#fbbf24", "#c084fc", "#22d3ee", "#fb923c", "#f472b6", "#a3e635"];
  let h = 0;
  for (let i = 0; i < netName.length; i++) h = (h * 31 + netName.charCodeAt(i)) | 0;
  return palette[Math.abs(h) % palette.length];
}

function renderSchematic() {
  const svg = $("schemSvg");
  const sc = state.schematic;
  if (!sc) {
    svg.innerHTML = "";
    return;
  }
  svg.setAttribute("viewBox", `0 0 ${sc.width} ${sc.height}`);
  const ns = "http://www.w3.org/2000/svg";
  svg.innerHTML = "";

  const defs = document.createElementNS(ns, "defs");
  defs.innerHTML = `<pattern id="schemGrid" width="24" height="24" patternUnits="userSpaceOnUse"><path d="M 24 0 L 0 0 0 24" fill="none" stroke="#161d29" stroke-width="1"/></pattern>`;
  svg.appendChild(defs);

  const gRoot = document.createElementNS(ns, "g");
  gRoot.setAttribute("transform", `translate(${state.schemCam.x},${state.schemCam.y}) scale(${state.schemCam.k})`);
  svg.appendChild(gRoot);

  const bg = document.createElementNS(ns, "rect");
  bg.setAttribute("width", sc.width);
  bg.setAttribute("height", sc.height);
  bg.setAttribute("fill", "url(#schemGrid)");
  gRoot.appendChild(bg);

  const pexCaps = (state.grade && state.grade.pex && state.grade.pex.total_fF) || {};

  // Draw orthogonal Manhattan net wires & junctions
  for (const net of sc.nets) {
    const isSel = state.selectedNet === net.name;
    const col = isSel ? "#22d3ee" : netColor(net.name);
    const opacity = state.selectedNet && !isSel ? 0.16 : (net.is_power ? 0.50 : 0.82);
    const sw = isSel ? 2.8 : (net.is_power ? 1.8 : 1.5);

    const gNet = document.createElementNS(ns, "g");
    gNet.style.cursor = "pointer";
    gNet.addEventListener("click", (e) => {
      e.stopPropagation();
      selectNet(net.name);
    });

    for (const seg of net.segments || []) {
      const line = document.createElementNS(ns, "line");
      line.setAttribute("x1", seg[0]); line.setAttribute("y1", seg[1]);
      line.setAttribute("x2", seg[2]); line.setAttribute("y2", seg[3]);
      line.setAttribute("stroke", col);
      line.setAttribute("stroke-width", sw);
      line.setAttribute("stroke-opacity", opacity);
      if (net.is_power) line.setAttribute("stroke-dasharray", "6 3");
      gNet.appendChild(line);
    }
    for (const j of net.junctions || []) {
      const dot = document.createElementNS(ns, "circle");
      dot.setAttribute("cx", j[0]); dot.setAttribute("cy", j[1]);
      dot.setAttribute("r", isSel ? 3.8 : 2.5);
      dot.setAttribute("fill", col);
      dot.setAttribute("fill-opacity", opacity);
      gNet.appendChild(dot);
    }

    if (isSel && net.segments && net.segments.length > 0) {
      const s0 = net.segments[0];
      const mx = (s0[0] + s0[2]) / 2;
      const my = (s0[1] + s0[3]) / 2 - 6;
      const cap = pexCaps[net.name];
      const txt = document.createElementNS(ns, "text");
      txt.setAttribute("x", mx);
      txt.setAttribute("y", my);
      txt.setAttribute("text-anchor", "middle");
      txt.setAttribute("fill", "#22d3ee");
      txt.setAttribute("font-size", "10");
      txt.setAttribute("font-weight", "bold");
      txt.setAttribute("font-family", "monospace");
      txt.textContent = cap != null ? `${net.name} (${cap.toFixed(1)} fF)` : net.name;
      gNet.appendChild(txt);
    }
    gRoot.appendChild(gNet);
  }

  // Draw Ports
  for (const p of sc.ports) {
    const isSel = state.selectedNet === p.name;
    const gP = document.createElementNS(ns, "g");
    gP.style.cursor = "pointer";
    gP.addEventListener("click", (e) => {
      e.stopPropagation();
      selectNet(p.name);
    });
    if (p.rail === "vss") {
      const tri = document.createElementNS(ns, "polygon");
      tri.setAttribute("points", `${p.sx - 10},${p.sy + 4} ${p.sx + 10},${p.sy + 4} ${p.sx},${p.sy + 16}`);
      tri.setAttribute("fill", "none");
      tri.setAttribute("stroke", isSel ? "#22d3ee" : "#60a5fa");
      tri.setAttribute("stroke-width", 1.8);
      gP.appendChild(tri);
    }
    const rect = document.createElementNS(ns, "rect");
    rect.setAttribute("x", p.sx - 30);
    rect.setAttribute("y", p.sy - 10);
    rect.setAttribute("width", 60);
    rect.setAttribute("height", 20);
    rect.setAttribute("rx", 4);
    rect.setAttribute("fill", isSel ? "#164e63" : "#151d2b");
    rect.setAttribute("stroke", isSel ? "#22d3ee" : netColor(p.name));
    rect.setAttribute("stroke-width", isSel ? 2 : 1.2);
    gP.appendChild(rect);

    const txt = document.createElementNS(ns, "text");
    txt.setAttribute("x", p.sx);
    txt.setAttribute("y", p.sy + 4);
    txt.setAttribute("text-anchor", "middle");
    txt.setAttribute("fill", "#e2e8f0");
    txt.setAttribute("font-size", "10");
    txt.setAttribute("font-family", "monospace");
    txt.textContent = p.name;
    gP.appendChild(txt);
    gRoot.appendChild(gP);
  }

  // Draw Analog Devices
  for (const d of sc.devices) {
    const isSel = state.selectedItem && state.selectedItem.units && d.unit_ids.some((u) => state.selectedItem.units.includes(u));
    const mx = d.mirror_x ? -1 : 1;
    const gD = document.createElementNS(ns, "g");
    gD.style.cursor = "pointer";
    gD.addEventListener("click", (e) => {
      e.stopPropagation();
      selectDeviceByName(d.id);
    });

    const box = document.createElementNS(ns, "rect");
    box.setAttribute("x", d.sx - 44);
    box.setAttribute("y", d.sy - 42);
    box.setAttribute("width", 88);
    box.setAttribute("height", 84);
    box.setAttribute("rx", 7);
    box.setAttribute("fill", isSel ? "rgba(59,130,246,0.22)" : "rgba(20,25,34,0.92)");
    box.setAttribute("stroke", isSel ? "#60a5fa" : "#283244");
    box.setAttribute("stroke-width", isSel ? 2.2 : 1);
    gD.appendChild(box);

    if (d.kind === "nfet" || d.kind === "pfet") {
      const col = d.kind === "pfet" ? "#f472b6" : "#4ade80";
      const gateX = d.sx - 10 * mx;
      const chX = d.sx - 2 * mx;
      const dsX = d.sx + 16 * mx;
      const drawLine = (x1, y1, x2, y2, w = 1.9) => {
        const l = document.createElementNS(ns, "line");
        l.setAttribute("x1", x1); l.setAttribute("y1", y1);
        l.setAttribute("x2", x2); l.setAttribute("y2", y2);
        l.setAttribute("stroke", col); l.setAttribute("stroke-width", w);
        gD.appendChild(l);
      };
      drawLine(d.sx - 36 * mx, d.sy, d.kind === "pfet" ? gateX - 5 * mx : gateX, d.sy, 1.8);
      if (d.kind === "pfet") {
        const bub = document.createElementNS(ns, "circle");
        bub.setAttribute("cx", gateX - 2.5 * mx);
        bub.setAttribute("cy", d.sy);
        bub.setAttribute("r", 2.8);
        bub.setAttribute("fill", "#090c11");
        bub.setAttribute("stroke", col);
        bub.setAttribute("stroke-width", 1.5);
        gD.appendChild(bub);
      }
      drawLine(gateX, d.sy - 17, gateX, d.sy + 17, 2.2);
      drawLine(chX, d.sy - 19, chX, d.sy + 19, 2.0);
      drawLine(chX, d.sy - 13, dsX, d.sy - 13, 1.8);
      drawLine(dsX, d.sy - 13, dsX, d.sy - 36, 1.8);
      drawLine(chX, d.sy + 13, dsX, d.sy + 13, 1.8);
      drawLine(dsX, d.sy + 13, dsX, d.sy + 36, 1.8);
      const arr = document.createElementNS(ns, "polygon");
      if (d.kind === "pfet") {
        arr.setAttribute("points", `${chX + 3 * mx},${d.sy - 13} ${chX + 9 * mx},${d.sy - 16} ${chX + 9 * mx},${d.sy - 10}`);
      } else {
        arr.setAttribute("points", `${dsX - 3 * mx},${d.sy + 13} ${dsX - 9 * mx},${d.sy + 10} ${dsX - 9 * mx},${d.sy + 16}`);
      }
      arr.setAttribute("fill", col);
      gD.appendChild(arr);
    } else if (d.kind === "mim") {
      const l1 = document.createElementNS(ns, "path");
      if (d.vertical_passive) {
        l1.setAttribute("d", `M ${d.sx} ${d.sy - 34} L ${d.sx} ${d.sy - 5} M ${d.sx - 15} ${d.sy - 5} L ${d.sx + 15} ${d.sy - 5} M ${d.sx - 15} ${d.sy + 5} L ${d.sx + 15} ${d.sy + 5} M ${d.sx} ${d.sy + 5} L ${d.sx} ${d.sy + 34}`);
      } else {
        l1.setAttribute("d", `M ${d.sx - 34} ${d.sy} L ${d.sx - 5} ${d.sy} M ${d.sx - 5} ${d.sy - 15} L ${d.sx - 5} ${d.sy + 15} M ${d.sx + 5} ${d.sy - 15} L ${d.sx + 5} ${d.sy + 15} M ${d.sx + 5} ${d.sy} L ${d.sx + 34} ${d.sy}`);
      }
      l1.setAttribute("stroke", "#facc15");
      l1.setAttribute("stroke-width", 2);
      l1.setAttribute("fill", "none");
      gD.appendChild(l1);
    } else {
      const r = document.createElementNS(ns, "path");
      if (d.vertical_passive) {
        r.setAttribute("d", `M ${d.sx} ${d.sy - 34} L ${d.sx} ${d.sy - 18} L ${d.sx - 9} ${d.sy - 12} L ${d.sx + 9} ${d.sy - 4} L ${d.sx - 9} ${d.sy + 4} L ${d.sx + 9} ${d.sy + 12} L ${d.sx} ${d.sy + 18} L ${d.sx} ${d.sy + 34}`);
      } else {
        r.setAttribute("d", `M ${d.sx - 34} ${d.sy} L ${d.sx - 18} ${d.sy} L ${d.sx - 12} ${d.sy - 9} L ${d.sx - 4} ${d.sy + 9} L ${d.sx + 4} ${d.sy - 9} L ${d.sx + 12} ${d.sy + 9} L ${d.sx + 18} ${d.sy} L ${d.sx + 34} ${d.sy}`);
      }
      r.setAttribute("stroke", "#fb923c");
      r.setAttribute("stroke-width", 2);
      r.setAttribute("fill", "none");
      gD.appendChild(r);
    }

    const lbl = document.createElementNS(ns, "text");
    lbl.setAttribute("x", d.sx);
    lbl.setAttribute("y", d.sy - 26);
    lbl.setAttribute("text-anchor", "middle");
    lbl.setAttribute("fill", "#f8fafc");
    lbl.setAttribute("font-size", "10.5");
    lbl.setAttribute("font-weight", "bold");
    lbl.textContent = d.id;
    gD.appendChild(lbl);

    const spec = document.createElementNS(ns, "text");
    spec.setAttribute("x", d.sx);
    spec.setAttribute("y", d.sy + 33);
    spec.setAttribute("text-anchor", "middle");
    spec.setAttribute("fill", "#94a3b8");
    spec.setAttribute("font-size", "8.8");
    spec.setAttribute("font-family", "monospace");
    spec.textContent = `${d.w}/${d.l} nf=${d.nf} m=${d.m}`;
    gD.appendChild(spec);

    gRoot.appendChild(gD);
  }
}

function renderLeftTables() {
  if (!state.task) return;
  const devs = state.task.devices || [];
  const dc = T("devCols");
  let html = `<table class="data-table"><thead><tr>${dc.map((h) => `<th>${escapeHtml(h)}</th>`).join("")}</tr></thead><tbody>`;
  for (const d of devs) {
    const sel = state.selectedItem && state.selectedItem.units && state.selectedItem.units.some((u) => u === d.name || u.startsWith(`${d.name}[`));
    html += `<tr class="clickable ${sel ? "selected" : ""}" data-dev="${escapeHtml(d.name)}">
      <td><b>${escapeHtml(d.name)}</b></td><td>${escapeHtml(d.kind)}</td><td>${escapeHtml(d.w)}/${escapeHtml(d.l)}</td>
      <td>${escapeHtml(d.nf)}/${escapeHtml(d.m)}</td><td style="font-family:var(--mono)">${escapeHtml(d.nets.join(" "))}</td>
    </tr>`;
  }
  html += `</tbody></table>`;
  $("tab-devices").innerHTML = html;
  $("tab-devices").querySelectorAll("tr[data-dev]").forEach((tr) => {
    tr.onclick = () => selectDeviceByName(tr.dataset.dev);
  });

  const nets = state.schematic ? state.schematic.nets : [];
  const pexCaps = (state.grade && state.grade.pex && state.grade.pex.total_fF) || {};
  const nc = T("netCols");
  let nhtml = `<table class="data-table"><thead><tr>${nc.map((h) => `<th>${escapeHtml(h)}</th>`).join("")}</tr></thead><tbody>`;
  for (const n of nets) {
    const sel = state.selectedNet === n.name;
    const capVal = pexCaps[n.name] != null ? pexCaps[n.name].toFixed(2) : "-";
    nhtml += `<tr class="clickable ${sel ? "selected" : ""}" data-net="${escapeHtml(n.name)}">
      <td><b>${escapeHtml(n.name)}</b></td><td>${n.is_port ? "PORT" : "INT"}${n.is_power ? " · PWR" : ""}</td>
      <td style="font-family:var(--mono)">${escapeHtml(capVal)}</td>
      <td style="font-family:var(--mono)">${escapeHtml(n.connections.map((c) => `${c.device}.${c.terminal}`).join(", "))}</td>
    </tr>`;
  }
  nhtml += `</tbody></table>`;
  $("tab-nets").innerHTML = nhtml;
  $("tab-nets").querySelectorAll("tr[data-net]").forEach((tr) => {
    tr.onclick = () => selectNet(tr.dataset.net);
  });

  $("spiceReadonly").textContent = state.task.netlist || "";
}

function selectDeviceByName(devName) {
  const placed = state.meta && state.meta.placed ? state.meta.placed : [];
  const hit = placed.find((it) => it.units.includes(devName) || it.units.some((u) => u.startsWith(`${devName}[`)));
  if (hit) {
    state.selectedItem = {
      type: "device",
      id: hit.id,
      units: hit.units,
      kind: "device",
      bbox: hit.bbox,
      rotation: hit.rotation || 0,
      mirror: Boolean(hit.mirror),
      flip: Boolean(hit.flip),
    };
  } else {
    state.selectedItem = { type: "device", id: devName, units: [devName], kind: "device", bbox: null, rotation: 0, mirror: false, flip: false };
  }
  state.selectedNet = null;
  updateSelectionHud();
  renderSchematic();
  renderLeftTables();
  drawLayout();
}

function selectNet(netName) {
  state.selectedNet = state.selectedNet === netName ? null : netName;
  updateSelectionHud();
  renderSchematic();
  renderLeftTables();
  drawLayout();
}

function updateSelectionHud() {
  const hud = $("selectionHud");
  const propBar = $("propBar");
  if (state.selectedItem) {
    const it = state.selectedItem;
    const bb = it.bbox ? ` [${it.bbox.map((v) => v.toFixed(2)).join(", ")}]` : "";
    const prefix = state.lang === "en" ? "Selected" : "選択";
    hud.textContent = `${prefix}: ${it.id} (${it.units.join(", ")})${bb}`;
    if (it.kind === "device") {
      propBar.classList.remove("hidden");
      $("propTitle").textContent = it.id;
      $("propRot").value = String(it.rotation || 0);
      $("propMirror").checked = Boolean(it.mirror);
      $("propFlip").checked = Boolean(it.flip);
    } else {
      propBar.classList.add("hidden");
    }
  } else if (state.selectedNet) {
    const prefix = state.lang === "en" ? "Net" : "ネット";
    hud.textContent = `${prefix}: ${state.selectedNet}`;
    propBar.classList.add("hidden");
  } else {
    hud.textContent = T("unselectedHud");
    propBar.classList.add("hidden");
  }
}

// =====================================================================
// LSW & LAYOUT CANVAS RENDERER
// =====================================================================
function renderLsw() {
  const list = $("lswList");
  if (!state.viewer) {
    list.innerHTML = `<div class="muted" style="padding:6px">${escapeHtml(T("gdsNotGen"))}</div>`;
    return;
  }
  if (state.visibleLayers.size === 0) {
    state.viewer.layers.forEach((l) => state.visibleLayers.add(l.key));
  }
  list.innerHTML = "";
  for (const l of state.viewer.layers) {
    const cnt = l.rects.length + l.polys.length;
    const row = document.createElement("div");
    row.className = "lsw-item";
    row.title = state.lang === "en" ? "Double-click to solo layer" : "ダブルクリックでこのレイヤのみ表示";
    const chk = document.createElement("input");
    chk.type = "checkbox";
    chk.checked = state.visibleLayers.has(l.key);
    chk.onchange = () => {
      if (chk.checked) state.visibleLayers.add(l.key);
      else state.visibleLayers.delete(l.key);
      drawLayout();
    };
    const sw = document.createElement("span");
    sw.className = "lsw-swatch";
    sw.style.background = l.color;
    const name = document.createElement("span");
    name.textContent = l.name;
    const c = document.createElement("span");
    c.className = "lsw-cnt";
    c.textContent = cnt > 0 ? cnt : "";
    row.ondblclick = () => {
      state.visibleLayers = new Set([l.key]);
      renderLsw();
      drawLayout();
    };
    row.append(chk, sw, name, c);
    list.appendChild(row);
  }
}

function fitLayoutView() {
  const rect = $("canvasStage").getBoundingClientRect();
  const w = Math.max(100, rect.width);
  const h = Math.max(100, rect.height);
  const bb = state.viewer ? state.viewer.bbox_um : [-2, -2, 12, 12];
  const bw = Math.max(2.0, bb[2] - bb[0]);
  const bh = Math.max(2.0, bb[3] - bb[1]);
  state.cam.cx = (bb[0] + bb[2]) / 2;
  state.cam.cy = (bb[1] + bb[3]) / 2;
  state.cam.pxPerUm = Math.min((w * 0.82) / bw, (h * 0.82) / bh);
  drawLayout();
}

function zoomToBox(bb) {
  const rect = $("canvasStage").getBoundingClientRect();
  const w = Math.max(100, rect.width);
  const h = Math.max(100, rect.height);
  const bw = Math.max(1.5, bb[2] - bb[0]);
  const bh = Math.max(1.5, bb[3] - bb[1]);
  state.cam.cx = (bb[0] + bb[2]) / 2;
  state.cam.cy = (bb[1] + bb[3]) / 2;
  state.cam.pxPerUm = Math.min(180, Math.min((w * 0.5) / bw, (h * 0.5) / bh));
  drawLayout();
}

function worldToScreen(wx, wy, cw, ch) {
  return [
    cw / 2 + (wx - state.cam.cx) * state.cam.pxPerUm,
    ch / 2 - (wy - state.cam.cy) * state.cam.pxPerUm,
  ];
}

function screenToWorld(sx, sy, cw, ch) {
  return [
    state.cam.cx + (sx - cw / 2) / state.cam.pxPerUm,
    state.cam.cy - (sy - ch / 2) / state.cam.pxPerUm,
  ];
}

function snapUm(val) {
  const s = state.snapUm || 0.005;
  return Math.round(val / s) * s;
}

function drawLayout() {
  const stage = $("canvasStage");
  const canvas = $("layoutCanvas");
  const rect = stage.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  const cw = Math.max(10, Math.floor(rect.width));
  const ch = Math.max(10, Math.floor(rect.height));
  if (canvas.width !== Math.floor(cw * dpr) || canvas.height !== Math.floor(ch * dpr)) {
    canvas.width = Math.floor(cw * dpr);
    canvas.height = Math.floor(ch * dpr);
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  ctx.fillStyle = "#07090d";
  ctx.fillRect(0, 0, cw, ch);

  const pxPerUm = state.cam.pxPerUm;
  let step = 0.5;
  if (pxPerUm > 120) step = 0.1;
  else if (pxPerUm < 8) step = 10.0;
  else if (pxPerUm < 18) step = 2.0;
  else if (pxPerUm < 35) step = 1.0;

  const [wx0, wy1] = screenToWorld(0, 0, cw, ch);
  const [wx1, wy0] = screenToWorld(cw, ch, cw, ch);

  ctx.strokeStyle = "#121721";
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (let gx = Math.floor(wx0 / step) * step; gx <= wx1; gx += step) {
    const [sx] = worldToScreen(gx, 0, cw, ch);
    ctx.moveTo(sx, 0); ctx.lineTo(sx, ch);
  }
  for (let gy = Math.floor(wy0 / step) * step; gy <= wy1; gy += step) {
    const [, sy] = worldToScreen(0, gy, cw, ch);
    ctx.moveTo(0, sy); ctx.lineTo(cw, sy);
  }
  ctx.stroke();

  const [ox, oy] = worldToScreen(0, 0, cw, ch);
  ctx.strokeStyle = "#243043";
  ctx.beginPath();
  ctx.moveTo(ox, 0); ctx.lineTo(ox, ch);
  ctx.moveTo(0, oy); ctx.lineTo(cw, oy);
  ctx.stroke();

  if (!state.viewer) {
    ctx.fillStyle = "#64748b";
    ctx.font = "13px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(T("emptyCanvas"), cw / 2, ch / 2);
    $("bboxHud").textContent = "Area: -";
    return;
  }

  $("bboxHud").textContent = `Area: ${state.viewer.area_um2} µm² · AR: ${state.viewer.aspect_ratio}`;

  // Draw GDS layers with stipples + via X-cuts
  for (const l of state.viewer.layers) {
    if (!state.visibleLayers.has(l.key)) continue;
    if (!l.rects.length && !l.polys.length) continue;

    const isVia = VIA_LAYER_KEYS.has(l.key);
    ctx.fillStyle = state.stippleEnabled && !isVia ? getStipplePattern(ctx, l.key, l.color) : l.color;
    ctx.strokeStyle = l.stroke;
    ctx.lineWidth = 1;
    ctx.globalAlpha = state.stippleEnabled && !isVia ? Math.min(0.92, l.alpha + 0.22) : l.alpha;

    for (const r of l.rects) {
      const [sx0, sy1] = worldToScreen(r[0], r[1], cw, ch);
      const [sx1, sy0] = worldToScreen(r[2], r[3], cw, ch);
      const rw = Math.max(1, sx1 - sx0);
      const rh = Math.max(1, sy1 - sy0);
      ctx.fillRect(sx0, sy0, rw, rh);
      if (pxPerUm > 7) ctx.strokeRect(sx0, sy0, rw, rh);
      if (isVia && rw >= 5 && rh >= 5) {
        ctx.beginPath();
        ctx.moveTo(sx0, sy0); ctx.lineTo(sx0 + rw, sy0 + rh);
        ctx.moveTo(sx0 + rw, sy0); ctx.lineTo(sx0, sy0 + rh);
        ctx.stroke();
      }
    }
    const traceRing = (pts) => {
      pts.forEach((pt, idx) => {
        const [sx, sy] = worldToScreen(pt[0], pt[1], cw, ch);
        if (idx === 0) ctx.moveTo(sx, sy);
        else ctx.lineTo(sx, sy);
      });
      ctx.closePath();
    };
    for (const poly of l.polys) {
      ctx.beginPath();
      if (Array.isArray(poly)) {
        traceRing(poly);
        ctx.fill();
      } else if (poly && poly.hull) {
        traceRing(poly.hull);
        for (const hole of poly.holes || []) traceRing(hole);
        ctx.fill("evenodd");
      }
      if (pxPerUm > 7) ctx.stroke();
    }
  }
  ctx.globalAlpha = 1.0;

  // Parasitic Capacitance Heatmap Overlay on Routed Nets
  if (state.showCapHeat && state.meta && state.meta.routed_segments && state.grade && state.grade.pex && state.grade.pex.total_fF) {
    const caps = state.grade.pex.total_fF;
    const vals = Object.values(caps).filter((v) => v > 0);
    const maxC = Math.max(1, ...vals);
    for (const [net, segs] of Object.entries(state.meta.routed_segments)) {
      const cVal = caps[net];
      if (cVal == null) continue;
      const ratio = Math.min(1, cVal / maxC);
      const hue = Math.round(215 - ratio * 215);
      ctx.strokeStyle = `hsl(${hue}, 92%, 56%)`;
      ctx.lineWidth = Math.max(2.5, 0.34 * pxPerUm);
      ctx.globalAlpha = 0.88;
      for (const s of segs) {
        const [sx0, sy0] = worldToScreen(s[1], s[2], cw, ch);
        const [sx1, sy1] = worldToScreen(s[3], s[4], cw, ch);
        ctx.beginPath(); ctx.moveTo(sx0, sy0); ctx.lineTo(sx1, sy1); ctx.stroke();
      }
    }
    ctx.globalAlpha = 1.0;
  }

  // Before / After Visual Diff Overlay
  if (state.showDiff && state.prevMeta && state.meta) {
    const prevById = {};
    for (const p of state.prevMeta.placed || []) {
      for (const u of p.units || [p.id]) prevById[u] = p.bbox;
    }
    for (const cur of state.meta.placed || []) {
      const pbb = prevById[cur.units?.[0] || cur.id];
      if (!pbb) continue;
      const moved = Math.hypot((cur.bbox[0] - pbb[0]), (cur.bbox[1] - pbb[1])) > 0.02;
      if (!moved) continue;
      const [px0, py1] = worldToScreen(pbb[0], pbb[1], cw, ch);
      const [px1, py0] = worldToScreen(pbb[2], pbb[3], cw, ch);
      const [cx0, cy1] = worldToScreen(cur.bbox[0], cur.bbox[1], cw, ch);
      const [cx1, cy0] = worldToScreen(cur.bbox[2], cur.bbox[3], cw, ch);
      ctx.strokeStyle = "rgba(244, 114, 182, 0.85)";
      ctx.fillStyle = "rgba(244, 114, 182, 0.14)";
      ctx.lineWidth = 1.6;
      ctx.setLineDash([4, 3]);
      ctx.fillRect(px0, py0, px1 - px0, py1 - py0);
      ctx.strokeRect(px0, py0, px1 - px0, py1 - py0);
      ctx.setLineDash([]);
      const pMx = (px0 + px1) / 2, pMy = (py0 + py1) / 2;
      const cMx = (cx0 + cx1) / 2, cMy = (cy0 + cy1) / 2;
      ctx.strokeStyle = "#f472b6";
      ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(pMx, pMy); ctx.lineTo(cMx, cMy); ctx.stroke();
      ctx.fillStyle = "#f472b6";
      ctx.beginPath(); ctx.arc(cMx, cMy, 3.5, 0, Math.PI * 2); ctx.fill();
    }
  }

  // Highlight selected net routed segments & terminals
  if (state.selectedNet && state.meta) {
    const segs = (state.meta.routed_segments || {})[state.selectedNet] || [];
    ctx.strokeStyle = "#22d3ee";
    ctx.lineWidth = Math.max(3, 0.35 * pxPerUm);
    ctx.globalAlpha = 0.88;
    for (const s of segs) {
      const [sx0, sy0] = worldToScreen(s[1], s[2], cw, ch);
      const [sx1, sy1] = worldToScreen(s[3], s[4], cw, ch);
      ctx.beginPath(); ctx.moveTo(sx0, sy0); ctx.lineTo(sx1, sy1); ctx.stroke();
    }
    ctx.globalAlpha = 1.0;
    for (const it of state.meta.placed || []) {
      for (const t of it.terminals || []) {
        if (t.net === state.selectedNet) {
          const [tx, ty] = worldToScreen(t.x, t.y, cw, ch);
          ctx.fillStyle = "#22d3ee";
          ctx.beginPath(); ctx.arc(tx, ty, 5, 0, Math.PI * 2); ctx.fill();
        }
      }
    }
  }

  // Instance outlines & terminals
  if (state.showMeta && state.meta) {
    for (const it of state.meta.placed || []) {
      const isSel = state.selectedItem && state.selectedItem.id === it.id;
      const bb = it.bbox;
      const [sx0, sy1] = worldToScreen(bb[0], bb[1], cw, ch);
      const [sx1, sy0] = worldToScreen(bb[2], bb[3], cw, ch);
      ctx.strokeStyle = isSel ? "#ffffff" : "rgba(148, 163, 184, 0.45)";
      ctx.lineWidth = isSel ? 2.2 : 1;
      ctx.setLineDash(isSel ? [] : [4, 3]);
      ctx.strokeRect(sx0, sy0, sx1 - sx0, sy1 - sy0);
      ctx.setLineDash([]);

      ctx.fillStyle = isSel ? "#ffffff" : "#cbd5e1";
      ctx.font = "bold 11px monospace";
      ctx.textAlign = "left";
      ctx.fillText(it.id, sx0 + 3, sy0 + 12);

      if (pxPerUm > 42) {
        ctx.font = "9px monospace";
        for (const t of it.terminals || []) {
          const [tx, ty] = worldToScreen(t.x, t.y, cw, ch);
          ctx.fillStyle = "rgba(34, 211, 238, 0.9)";
          ctx.fillRect(tx - 2, ty - 2, 4, 4);
          ctx.fillStyle = "#e2e8f0";
          ctx.fillText(t.net, tx + 4, ty + 3);
        }
      }
    }

    for (const pin of state.meta.external_pins || []) {
      const isSel = state.selectedItem && state.selectedItem.kind === "pin" && state.selectedItem.id === pin.net;
      const [px, py] = worldToScreen(pin.x, pin.y, cw, ch);
      ctx.strokeStyle = isSel ? "#ffffff" : "#22d3ee";
      ctx.lineWidth = 2;
      ctx.strokeRect(px - 6, py - 6, 12, 12);
    }
  }

  if (state.showMeta && state.viewer.labels) {
    ctx.font = "bold 11px monospace";
    ctx.textAlign = "center";
    for (const lb of state.viewer.labels) {
      const [lx, ly] = worldToScreen(lb.x, lb.y, cw, ch);
      ctx.fillStyle = "rgba(15, 18, 24, 0.85)";
      const w = ctx.measureText(lb.name).width + 8;
      ctx.fillRect(lx - w / 2, ly - 18, w, 14);
      ctx.fillStyle = state.selectedNet === lb.name ? "#22d3ee" : "#fde047";
      ctx.fillText(lb.name, lx, ly - 7);
    }
  }

  // Drag ghost preview
  if (state.drag && state.drag.kind === "move" && state.selectedItem && state.selectedItem.bbox) {
    const bb = state.selectedItem.bbox;
    const dx = state.drag.dxUm || 0;
    const dy = state.drag.dyUm || 0;
    const [sx0, sy1] = worldToScreen(bb[0] + dx, bb[1] + dy, cw, ch);
    const [sx1, sy0] = worldToScreen(bb[2] + dx, bb[3] + dy, cw, ch);
    ctx.strokeStyle = "#38bdf8";
    ctx.lineWidth = 2;
    ctx.setLineDash([5, 4]);
    ctx.strokeRect(sx0, sy0, sx1 - sx0, sy1 - sy0);
    ctx.setLineDash([]);
    ctx.fillStyle = "#38bdf8";
    ctx.font = "bold 11px monospace";
    ctx.textAlign = "left";
    ctx.fillText(`Δ(${dx.toFixed(3)}, ${dy.toFixed(3)}) µm`, sx0, sy0 - 6);
  }

  // DRC Overlays
  if (state.showDrc && state.grade && state.grade.drc_items) {
    for (const item of state.grade.drc_items) {
      for (const b of item.boxes) {
        const [sx0, sy1] = worldToScreen(b[0], b[1], cw, ch);
        const [sx1, sy0] = worldToScreen(b[2], b[3], cw, ch);
        const isHi = state.highlightDrcBox && state.highlightDrcBox.join(",") === b.join(",");
        ctx.fillStyle = isHi ? "rgba(239, 68, 68, 0.42)" : "rgba(239, 68, 68, 0.22)";
        ctx.strokeStyle = isHi ? "#fef08a" : "#ef4444";
        ctx.lineWidth = isHi ? 3 : 1.8;
        ctx.fillRect(sx0, sy0, Math.max(4, sx1 - sx0), Math.max(4, sy1 - sy0));
        ctx.strokeRect(sx0, sy0, Math.max(4, sx1 - sx0), Math.max(4, sy1 - sy0));
        ctx.fillStyle = "#fecaca";
        ctx.font = "bold 10px monospace";
        ctx.textAlign = "left";
        ctx.fillText(item.rule_code, sx0, sy0 - 3);
      }
    }
  }

  // Rulers
  const allRulers = state.rulerDraft ? [...state.rulers, state.rulerDraft] : state.rulers;
  for (const r of allRulers) {
    const [x0, y0] = worldToScreen(r.x0, r.y0, cw, ch);
    const [x1, y1] = worldToScreen(r.x1, r.y1, cw, ch);
    ctx.strokeStyle = "#facc15";
    ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.stroke();
    const dist = Math.hypot(r.x1 - r.x0, r.y1 - r.y0);
    ctx.fillStyle = "#facc15";
    ctx.font = "bold 11px monospace";
    ctx.textAlign = "left";
    ctx.fillText(`${dist.toFixed(3)} µm (dx=${(r.x1 - r.x0).toFixed(2)}, dy=${(r.y1 - r.y0).toFixed(2)})`, (x0 + x1) / 2 + 4, (y0 + y1) / 2 - 4);
  }

  // Adaptive scale bar (top-right)
  const scaleCands = [0.5, 1, 2, 5, 10, 20, 50];
  let scaleUm = 5;
  for (const c of scaleCands) {
    if (c * pxPerUm >= 55 && c * pxPerUm <= 160) { scaleUm = c; break; }
  }
  const barPx = scaleUm * pxPerUm;
  const bx = cw - 16 - barPx;
  const by = 22;
  ctx.strokeStyle = "#94a3b8";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(bx, by - 4); ctx.lineTo(bx, by); ctx.lineTo(bx + barPx, by); ctx.lineTo(bx + barPx, by - 4);
  ctx.stroke();
  ctx.fillStyle = "#cbd5e1";
  ctx.font = "10px monospace";
  ctx.textAlign = "center";
  ctx.fillText(`${scaleUm} µm`, bx + barPx / 2, by - 6);
}

function hitTestLayout(wx, wy) {
  if (!state.meta) return null;
  for (const pin of state.meta.external_pins || []) {
    if (Math.abs(wx - pin.x) <= 0.45 && Math.abs(wy - pin.y) <= 0.45) {
      return {
        type: "pin",
        id: pin.net,
        units: [pin.net],
        kind: "pin",
        bbox: [pin.x - 0.3, pin.y - 0.2, pin.x + 0.3, pin.y + 0.2],
      };
    }
  }
  for (const it of state.meta.placed || []) {
    const [x0, y0, x1, y1] = it.bbox;
    if (wx >= x0 && wx <= x1 && wy >= y0 && wy <= y1) {
      return {
        type: "device",
        id: it.id,
        units: it.units,
        kind: "device",
        bbox: it.bbox,
        rotation: it.rotation || 0,
        mirror: Boolean(it.mirror),
        flip: Boolean(it.flip),
      };
    }
  }
  return null;
}

function hitTestRoutedNet(wx, wy) {
  if (!state.meta || !state.meta.routed_segments) return null;
  const tol = Math.max(0.25, 6 / state.cam.pxPerUm);
  for (const [net, segs] of Object.entries(state.meta.routed_segments)) {
    for (const s of segs) {
      const x0 = Math.min(s[1], s[3]) - tol;
      const x1 = Math.max(s[1], s[3]) + tol;
      const y0 = Math.min(s[2], s[4]) - tol;
      const y1 = Math.max(s[2], s[4]) + tol;
      if (wx >= x0 && wx <= x1 && wy >= y0 && wy <= y1) return net;
    }
  }
  return null;
}

function initCanvasEvents() {
  const canvas = $("layoutCanvas");

  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    const rect = canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    const [wx, wy] = screenToWorld(sx, sy, rect.width, rect.height);
    const factor = e.deltaY < 0 ? 1.18 : 1 / 1.18;
    state.cam.pxPerUm = Math.max(2, Math.min(400, state.cam.pxPerUm * factor));
    state.cam.cx = wx - (sx - rect.width / 2) / state.cam.pxPerUm;
    state.cam.cy = wy + (sy - rect.height / 2) / state.cam.pxPerUm;
    drawLayout();
  }, { passive: false });

  canvas.addEventListener("mousedown", (e) => {
    const rect = canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    const [wx, wy] = screenToWorld(sx, sy, rect.width, rect.height);

    if (e.button === 1 || state.tool === "pan" || e.shiftKey) {
      state.drag = { kind: "pan", startSx: sx, startSy: sy, origCx: state.cam.cx, origCy: state.cam.cy };
      return;
    }
    if (state.tool === "ruler") {
      const rx = snapUm(wx);
      const ry = snapUm(wy);
      if (!state.rulerDraft) state.rulerDraft = { x0: rx, y0: ry, x1: rx, y1: ry };
      else {
        state.rulers.push({ ...state.rulerDraft, x1: rx, y1: ry });
        state.rulerDraft = null;
      }
      drawLayout();
      return;
    }

    const hit = hitTestLayout(wx, wy);
    if (hit) {
      state.selectedItem = hit;
      state.selectedNet = null;
      state.drag = { kind: "move", startWx: wx, startWy: wy, dxUm: 0, dyUm: 0 };
    } else {
      const netHit = hitTestRoutedNet(wx, wy);
      state.selectedItem = null;
      state.selectedNet = netHit || null;
      state.drag = { kind: "pan", startSx: sx, startSy: sy, origCx: state.cam.cx, origCy: state.cam.cy };
    }
    updateSelectionHud();
    renderSchematic();
    renderLeftTables();
    drawLayout();
  });

  window.addEventListener("mousemove", (e) => {
    const rect = canvas.getBoundingClientRect();
    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    const [wx, wy] = screenToWorld(sx, sy, rect.width, rect.height);
    if (sx >= 0 && sx <= rect.width && sy >= 0 && sy <= rect.height) {
      $("coordHud").textContent = `X: ${wx.toFixed(3)} µm  Y: ${wy.toFixed(3)} µm`;
    }
    if (state.tool === "ruler" && state.rulerDraft) {
      state.rulerDraft.x1 = snapUm(wx);
      state.rulerDraft.y1 = snapUm(wy);
      drawLayout();
      return;
    }
    if (!state.drag) return;
    if (state.drag.kind === "pan") {
      state.cam.cx = state.drag.origCx - (sx - state.drag.startSx) / state.cam.pxPerUm;
      state.cam.cy = state.drag.origCy + (sy - state.drag.startSy) / state.cam.pxPerUm;
      drawLayout();
    } else if (state.drag.kind === "move") {
      state.drag.dxUm = snapUm(wx - state.drag.startWx);
      state.drag.dyUm = snapUm(wy - state.drag.startWy);
      drawLayout();
    }
  });

  window.addEventListener("mouseup", async () => {
    if (!state.drag) return;
    const d = state.drag;
    state.drag = null;
    if (d.kind === "move" && (d.dxUm !== 0 || d.dyUm !== 0) && state.selectedItem) {
      await applyMoveEdit(state.selectedItem, d.dxUm, d.dyUm);
    }
  });

  // Schematic SVG pan & cursor-centered zoom
  const svg = $("schemSvg");
  let sDrag = null;
  let lastSchemDragMoved = 0;
  svg.addEventListener("wheel", (e) => {
    e.preventDefault();
    const sc = state.schematic;
    if (!sc) return;
    const rect = svg.getBoundingClientRect();
    const mx = ((e.clientX - rect.left) / rect.width) * sc.width;
    const my = ((e.clientY - rect.top) / rect.height) * sc.height;
    const oldK = state.schemCam.k;
    const newK = Math.max(0.35, Math.min(4.0, oldK * (e.deltaY < 0 ? 1.15 : 1 / 1.15)));
    state.schemCam.x = mx - ((mx - state.schemCam.x) / oldK) * newK;
    state.schemCam.y = my - ((my - state.schemCam.y) / oldK) * newK;
    state.schemCam.k = newK;
    renderSchematic();
  }, { passive: false });
  svg.addEventListener("mousedown", (e) => {
    sDrag = { x: e.clientX, y: e.clientY, ox: state.schemCam.x, oy: state.schemCam.y, moved: 0 };
  });
  window.addEventListener("mousemove", (e) => {
    if (!sDrag) return;
    const dx = e.clientX - sDrag.x;
    const dy = e.clientY - sDrag.y;
    sDrag.moved = Math.max(sDrag.moved, Math.hypot(dx, dy));
    state.schemCam.x = sDrag.ox + dx;
    state.schemCam.y = sDrag.oy + dy;
    renderSchematic();
  });
  window.addEventListener("mouseup", () => {
    if (sDrag) lastSchemDragMoved = sDrag.moved;
    sDrag = null;
  });
  svg.addEventListener("click", () => {
    if (lastSchemDragMoved > 4) return;
    state.selectedNet = null;
    state.selectedItem = null;
    updateSelectionHud();
    renderSchematic();
    renderLeftTables();
    drawLayout();
  });
}

// =====================================================================
// RESIZABLE SPLITTERS & KEYBOARD SHORTCUTS
// =====================================================================
function initSplitters() {
  const ws = $("workspace");
  const left = $("paneLeft");
  const right = $("paneRight");
  const sL = $("splitLeft");
  const sR = $("splitRight");

  const startResize = (splitter, side) => (e) => {
    e.preventDefault();
    splitter.classList.add("active");
    const onMove = (ev) => {
      const wr = ws.getBoundingClientRect();
      if (side === "left") left.style.width = `${Math.max(220, Math.min(wr.width * 0.45, ev.clientX - wr.left))}px`;
      else right.style.width = `${Math.max(240, Math.min(wr.width * 0.45, wr.right - ev.clientX))}px`;
      drawLayout();
    };
    const onUp = () => {
      splitter.classList.remove("active");
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };
  sL.addEventListener("mousedown", startResize(sL, "left"));
  sR.addEventListener("mousedown", startResize(sR, "right"));
}

function initKeyboardShortcuts() {
  window.addEventListener("keydown", (e) => {
    const tag = (e.target && e.target.tagName) || "";
    const inInput = ["TEXTAREA", "INPUT", "SELECT"].includes(tag);

    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
      e.preventDefault();
      runCurrentLayout(false);
      return;
    }
    if (inInput) return;

    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
      e.preventDefault();
      if (e.shiftKey) $("btnRedo").click();
      else $("btnUndo").click();
      return;
    }

    if (state.selectedItem && ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) {
      e.preventDefault();
      const step = state.snapUm || 0.1;
      const dx = e.key === "ArrowLeft" ? -step : e.key === "ArrowRight" ? step : 0;
      const dy = e.key === "ArrowUp" ? step : e.key === "ArrowDown" ? -step : 0;
      applyMoveEdit(state.selectedItem, dx, dy);
      return;
    }

    const k = e.key.toLowerCase();
    if (k === "f") { e.preventDefault(); fitLayoutView(); }
    else if (k === "r") { e.preventDefault(); applyTransformEdit(e.shiftKey ? "rotate_ccw" : "rotate_cw"); }
    else if (k === "m") { e.preventDefault(); applyTransformEdit("toggle_mirror"); }
    else if (k === "x") { e.preventDefault(); applyTransformEdit("toggle_flip"); }
    else if (k === "g") { e.preventDefault(); applyTransformEdit("toggle_guard"); }
    else if (k === "s") selectTool("select");
    else if (k === "h") selectTool("pan");
    else if (k === "k") selectTool("ruler");
    else if (k === "escape") {
      state.selectedItem = null;
      state.selectedNet = null;
      state.rulerDraft = null;
      updateSelectionHud();
      renderSchematic();
      renderLeftTables();
      drawLayout();
    }
  });
}

function selectTool(tool) {
  state.tool = tool;
  state.rulerDraft = null;
  document.querySelectorAll(".tool-btn").forEach((b) => b.classList.toggle("active", b.dataset.tool === tool));
}

// =====================================================================
// EXECUTION, GRADING, AST EDITS & LIVE AUTO-FIX LOOP
// =====================================================================
function applyExecutionResult(res, viewer) {
  if (!res) return;
  if (res.exec) {
    if (state.meta) state.prevMeta = state.meta;
    if (state.viewer) state.prevViewer = state.viewer;
    state.execError = null;
    state.viewer = viewer;
    state.meta = res.meta || null;
    $("execLog").textContent = (res.stdout || "(no stdout)") + `\n[compiled ok in ${res.seconds}s]`;
    renderLsw();
    if (!state.cam.initialized && viewer) {
      state.cam.initialized = true;
      fitLayoutView();
    } else {
      drawLayout();
    }
    if (state.selectedItem && state.meta) {
      const hit = (state.meta.placed || []).find((p) => p.id === state.selectedItem.id);
      if (hit) {
        state.selectedItem.bbox = hit.bbox;
        state.selectedItem.rotation = hit.rotation || 0;
        state.selectedItem.mirror = Boolean(hit.mirror);
        state.selectedItem.flip = Boolean(hit.flip);
      }
      updateSelectionHud();
    }
  } else {
    state.execError = res.error || "Execution failed";
    $("execLog").textContent = state.execError;
    setStatus(state.execError.split("\n")[0], true);
  }
  updateStagePills();
}

async function runCurrentLayout(autoFit = false) {
  if (!state.task) return;
  const code = $("codeEditor").value;
  setCode(code, true);
  setStatus(state.lang === "en" ? "Compiling build(c) to SKY130 GDS..." : "SKY130 GDSをコンパイル中...");
  startActivity("SKY130 Compilation", "Generating PCells & routing GDS inside isolated sandbox...", 3, 25);
  try {
    const data = await apiJson("/api/run", "POST", { task: state.task, code, level: "L1" });
    if (!data.ok) return setStatus(data.error || "Run failed", true);
    if (autoFit) state.cam.initialized = false;
    applyExecutionResult(data.execution, data.viewer);
    if (data.execution.exec) {
      setStatus(`GDS built (${data.execution.seconds}s, ${data.viewer.area_um2} µm²)`);
    }
  } finally {
    stopActivity();
  }
}

async function runGradeCurrent(nested = false) {
  if (!state.task) return null;
  const code = $("codeEditor").value;
  const runPex = $("chkRunPex").checked;
  const nDevs = (state.task.devices || []).length;
  const eta = state.magicAvailable ? Math.max(4, Math.round(4 + nDevs * 0.3 + (runPex && state.task.has_pex ? 8 : 0))) : 2;
  setStatus(state.magicAvailable ? `Verifying DRC + LVS + KLayout${runPex ? " + RC-PEX" : ""}...` : "Running GDS geometry & pin check...");
  if (!nested) {
    startActivity(
      state.magicAvailable ? "Physical & Electrical Verification" : "GDS Geometry Verification",
      state.magicAvailable
        ? `Running Magic DRC → Netgen LVS → KLayout${runPex && state.task.has_pex ? " → ngspice RC-PEX" : ""}...`
        : "Checking SKY130 GDS geometry, area, active density, and port labels...",
      eta,
      20
    );
  }
  $("btnRunGrade").disabled = true;
  try {
    const data = await apiJson("/api/grade", "POST", { task: state.task, code, level: "L1", run_pex: runPex });
    if (data.execution) applyExecutionResult(data.execution, data.viewer);
    if (!data.ok) {
      setStatus(data.error || "Verification failed", true);
      return null;
    }
    state.grade = data.grade;
    renderVerifySummary();
    renderLeftTables();
    renderSchematic();
    updateStagePills();
    drawLayout();
    const g = data.grade;
    if (!nested) switchRightTab("verify");
    if (g.lightweight_mode) {
      setStatus(
        `Geometry checked (${g.elapsed_seconds}s) — Area: ${g.area_um2} µm², ρ=${g.rho}, Ports: ${g.structure?.pass ? "OK" : "MISSING"} (Magic/Netgen N/A in container)`,
        !g.structure?.pass
      );
    } else {
      const pexTxt = g.stages.PEX === null || g.stages.PEX === undefined ? "" : `, RC-PEX: ${g.stages.PEX ? "PASS" : "FAIL"}`;
      setStatus(
        `Verified (${g.elapsed_seconds}s) — DRC: ${g.drc_count}, LVS: ${g.lvs_match ? "MATCH" : "MISMATCH"}${pexTxt}`,
        !(g.drc_count === 0 && g.lvs_match && g.stages.PEX !== false)
      );
    }
    return g;
  } finally {
    $("btnRunGrade").disabled = false;
    if (!nested) stopActivity();
  }
}

function formatEngVal(val, unit = "") {
  if (typeof val !== "number" || !Number.isFinite(val)) return `${val ?? "-"} ${unit}`.trim();
  const abs = Math.abs(val);
  const u = (unit || "").trim();
  if (u === "Hz") {
    if (abs >= 1e9) return `${(val / 1e9).toFixed(2)} GHz`;
    if (abs >= 1e6) return `${(val / 1e6).toFixed(2)} MHz`;
    if (abs >= 1e3) return `${(val / 1e3).toFixed(2)} kHz`;
    return `${val.toFixed(1)} Hz`;
  }
  if (u === "A") {
    if (abs < 1e-6) return `${(val * 1e9).toFixed(2)} nA`;
    if (abs < 1e-3) return `${(val * 1e6).toFixed(1)} µA`;
    if (abs < 1) return `${(val * 1e3).toFixed(2)} mA`;
    return `${val.toFixed(3)} A`;
  }
  if (u === "V") {
    if (abs > 0 && abs < 1e-2) return `${(val * 1e3).toFixed(2)} mV`;
    return `${val.toFixed(3)} V`;
  }
  if (u === "s") {
    if (abs < 1e-9) return `${(val * 1e12).toFixed(1)} ps`;
    if (abs < 1e-6) return `${(val * 1e9).toFixed(2)} ns`;
    if (abs < 1e-3) return `${(val * 1e6).toFixed(2)} µs`;
    return `${val.toFixed(4)} s`;
  }
  const s = abs >= 1e5 || (abs > 0 && abs < 1e-2) ? val.toExponential(2) : val.toFixed(2);
  return u ? `${s} ${u}` : s;
}

function extractPexBounds(it) {
  const lim = (it && typeof it.limits === "object" && it.limits) ? it.limits : {};
  const lo = it.min != null ? it.min : (lim.min != null ? lim.min : null);
  const hi = it.max != null ? it.max : (lim.max != null ? lim.max : null);
  return { lo, hi };
}

function formatPexLimitStr(it) {
  const { lo, hi } = extractPexBounds(it);
  const u = it.unit || "";
  if (lo != null && hi != null) return `${formatEngVal(lo, u)} .. ${formatEngVal(hi, u)}`;
  if (lo != null) return `≥ ${formatEngVal(lo, u)}`;
  if (hi != null) return `≤ ${formatEngVal(hi, u)}`;
  return it.limits ? JSON.stringify(it.limits) : "-";
}

function formatPexChatSummary(grade) {
  const pex = grade && grade.pex_electrical;
  if (!pex || !pex.ran) return "";
  if (pex.items && pex.items.length) {
    const rows = pex.items.map((it) => {
      const icon = it.pass ? "✓" : "✗";
      return `  ${icon} ${it.metric}: ${formatEngVal(it.value, it.unit)}  [${formatPexLimitStr(it)}]`;
    });
    const tip = state.lang === "en"
      ? "→ Click the 🔍 DRC/LVS/PEX tab (or RC-PEX pill above) for full gauges & net capacitances."
      : "→ 詳細ゲージ・ネット寄生容量は右パネル「🔍 DRC/LVS/PEX」タブ（または上部 RC-PEX バッジクリック）で確認できます。";
    return `\n\nRC-PEX ngspice (${pex.passed_count}/${pex.total_count} ${pex.pass ? "PASS" : "FAIL"}):\n${rows.join("\n")}\n${tip}`;
  }
  if (pex.error) return `\n\nRC-PEX error: ${pex.error}`;
  return "";
}

function renderVerifySummary() {
  const g = state.grade;
  if (!g) {
    $("verifySummary").innerHTML = `<p class="muted">${escapeHtml(T("noVerifyYet"))}</p>`;
    return;
  }
  const isLight = Boolean(g.lightweight_mode);
  const drcOk = g.drc_count === 0;
  const lvsOk = g.lvs_match;
  const pex = g.pex_electrical;
  const pexChecked = Boolean($("chkRunPex") && $("chkRunPex").checked);
  const drcValHtml = isLight ? `<div class="val muted">N/A</div>` : `<div class="val ${drcOk ? "ok" : "bad"}">${escapeHtml(g.drc_count)}</div>`;
  const lvsValHtml = isLight ? `<div class="val muted">N/A</div>` : `<div class="val ${lvsOk ? "ok" : "bad"}">${lvsOk ? "MATCH" : "MISMATCH"}</div>`;

  let html = `
    <div class="verify-grid">
      <div class="metric-card"><div class="lbl">DRC Violations</div>${drcValHtml}</div>
      <div class="metric-card"><div class="lbl">Netgen LVS</div>${lvsValHtml}</div>
      <div class="metric-card"><div class="lbl">Area / Bound (µm²)</div><div class="val">${g.area_um2 != null ? Number(g.area_um2).toFixed(1) : "-"} / ${g.area_bound_um2 != null ? Number(g.area_bound_um2).toFixed(0) : "-"}</div></div>
      <div class="metric-card"><div class="lbl">Aspect / Rho / PwrW</div><div class="val">${g.aspect_ratio != null ? Number(g.aspect_ratio).toFixed(2) : "-"} / ${g.rho != null ? Number(g.rho).toFixed(2) : "-"} / ${g.power_wide_ok ? "OK" : "-"}</div></div>
    </div>
  `;

  if (isLight && g.note) {
    html += `<p class="muted" style="margin:8px 0;padding:8px;border:1px solid #263142;border-radius:6px;background:rgba(15,23,42,0.55)">${escapeHtml(g.note)}</p>`;
  }

  if (pex && pex.ran) {
    const pTitle = state.lang === "en" ? "Post-Layout RC-PEX Electrical Specs (ngspice)" : "ポストレイアウト RC-PEX 電気特性 (ngspice)";
    html += `<h4 id="pexSectionHead" style="margin:8px 0 6px">${escapeHtml(pTitle)} (${pex.passed_count}/${pex.total_count})</h4>`;
    if (pex.items && pex.items.length) {
      html += `<div class="pex-gauge-list">`;
      for (const it of pex.items) {
        const valNum = typeof it.value === "number" ? it.value : null;
        const valStr = formatEngVal(valNum, it.unit);
        const limStr = formatPexLimitStr(it);
        const { lo, hi } = extractPexBounds(it);
        let pct = it.pass ? 88 : 28;
        if (valNum != null && lo != null && hi != null && hi > lo) {
          pct = it.pass ? Math.max(25, Math.min(96, ((valNum - lo) / (hi - lo)) * 80 + 10)) : 20;
        } else if (valNum != null && lo != null && lo > 0) {
          pct = Math.max(8, Math.min(100, (valNum / (lo * 1.5)) * 100));
        } else if (valNum != null && hi != null && hi > 0) {
          pct = Math.max(8, Math.min(100, (1 - Math.abs(valNum) / (hi * 1.5)) * 100));
        }
        html += `<div class="pex-gauge">
          <div class="pex-gauge-head">
            <span><b>${escapeHtml(it.metric)}</b> <span class="muted">(${escapeHtml(it.test)})</span></span>
            <span><span class="${it.pass ? "badge-pass" : "badge-fail"}">${escapeHtml(valStr)}</span> <span class="muted">[${escapeHtml(limStr)}]</span></span>
          </div>
          <div class="pex-gauge-track"><div class="pex-gauge-fill ${it.pass ? "pass" : "fail"}" style="width:${pct.toFixed(1)}%"></div></div>
        </div>`;
      }
      html += `</div>`;
    } else if (pex.error) {
      html += `<pre class="lvs-box">${escapeHtml(pex.error)}</pre>`;
    }
  } else if (!isLight && state.task && state.task.has_pex && !pexChecked) {
    html += `<p class="muted" id="pexSectionHead" style="margin:8px 0">${state.lang === "en" ? "RC-PEX skipped (RC-PEX checkbox is OFF in topbar)." : "RC-PEX はスキップされました（上部の RC-PEX チェックが OFF です）。"}</p>`;
  } else if (!isLight && state.task && !state.task.has_pex) {
    html += `<p class="muted" id="pexSectionHead" style="margin:8px 0">${state.lang === "en" ? "This benchmark verifies DRC + LVS + KLayout (no ngspice RC-PEX testbench)." : "このベンチマークは DRC + LVS + KLayout 検証対象です（RC-PEX テストベンチなし）。"}</p>`;
  }

  if (g.pex && g.pex.total_fF) {
    const topCaps = Object.entries(g.pex.total_fF).sort((a, b) => b[1] - a[1]).slice(0, 6);
    if (topCaps.length) {
      const cTitle = state.lang === "en" ? "Extracted Net Capacitance (Top 6)" : "抽出寄生容量（上位6ネット）";
      html += `<h4 style="margin:8px 0 5px">${escapeHtml(cTitle)}</h4><table class="data-table"><thead><tr><th>Net</th><th>Total C (fF)</th></tr></thead><tbody>`;
      for (const [net, cf] of topCaps) {
        html += `<tr class="clickable" data-net-hi="${escapeHtml(net)}"><td><b>${escapeHtml(net)}</b></td><td style="font-family:var(--mono)">${cf.toFixed(2)} fF</td></tr>`;
      }
      html += `</tbody></table>`;
    }
  }

  if (g.drc_items && g.drc_items.length) {
    const dTitle = state.lang === "en" ? "Magic DRC Violations (click to zoom)" : "Magic DRC 違反（クリックで該当箇所へズーム）";
    html += `<h4 style="margin:10px 0 6px">${escapeHtml(dTitle)}</h4>`;
    for (const it of g.drc_items) {
      const firstBox = it.boxes && it.boxes[0] ? JSON.stringify(it.boxes[0]) : "null";
      html += `<div class="drc-item" data-box='${escapeHtml(firstBox)}'>
        <div class="drc-title">[${escapeHtml(it.rule_code)}] ${escapeHtml(it.rule)} (×${escapeHtml(it.count)})</div>
        <div class="drc-boxes">${escapeHtml((it.boxes || []).slice(0, 4).map((b) => `[${b.join(", ")}]`).join("  "))}</div>
      </div>`;
    }
  } else if (!isLight) {
    html += `<p style="color:#34d399;font-weight:600;margin:8px 0">${state.lang === "en" ? "✓ Magic DRC clean (0 violations)." : "✓ Magic DRC 0件です。"}</p>`;
  } else {
    html += `<p style="color:#34d399;font-weight:600;margin:8px 0">${state.lang === "en" ? "✓ GDS geometry & port labels verified." : "✓ GDS幾何形状・ポートラベル検証OK。"}</p>`;
  }

  if (g.via_counts) {
    const vc = Object.entries(g.via_counts).map(([k, v]) => `${k}:${v}`).join("  ");
    html += `<div class="muted" style="font-family:var(--mono);margin:6px 0">Vias: ${escapeHtml(vc)}</div>`;
  }

  if (g.lvs_detail) {
    html += `<h4 style="margin:10px 0 5px">LVS Detail</h4><pre class="lvs-box">${escapeHtml(JSON.stringify(g.lvs_detail, null, 2))}</pre>`;
  } else if (g.lvs_summary && !isLight) {
    html += `<h4 style="margin:10px 0 5px">Netgen LVS Summary</h4><pre class="lvs-box">${escapeHtml(g.lvs_summary)}</pre>`;
  }

  if (g.structure && !g.structure.pass) {
    html += `<h4 style="margin:10px 0 5px">Structure Check</h4><pre class="lvs-box">${escapeHtml(JSON.stringify(g.structure, null, 2))}</pre>`;
  }
  if (g.constraints && !g.constraints.pass) {
    html += `<h4 style="margin:10px 0 5px">Constraint Check</h4><pre class="lvs-box">${escapeHtml(JSON.stringify(g.constraints, null, 2))}</pre>`;
  }

  $("verifySummary").innerHTML = html;
  $("verifySummary").querySelectorAll(".drc-item").forEach((el) => {
    el.onclick = () => {
      const b = JSON.parse(el.dataset.box);
      if (b) { state.highlightDrcBox = b; zoomToBox(b); }
    };
  });
  $("verifySummary").querySelectorAll("tr[data-net-hi]").forEach((tr) => {
    tr.onclick = () => selectNet(tr.dataset.netHi);
  });
}

async function applyMoveEdit(sel, dx, dy) {
  setStatus(`Moving ${sel.id} (${dx.toFixed(3)}, ${dy.toFixed(3)})...`);
  const data = await apiJson("/api/edit/move", "POST", {
    task: state.task,
    code: state.code,
    units: sel.units,
    dx,
    dy,
    kind: sel.kind,
    run: true,
    level: "L1",
  });
  if (!data.ok) {
    setStatus(data.error, true);
    appendChat("error", `${data.error}\n→ Filled LLM feedback box.`);
    $("fbInput").value = `Move ${sel.id} by dx=${dx.toFixed(2)} um, dy=${dy.toFixed(2)} um.`;
    return;
  }
  setCode(data.code, true);
  applyExecutionResult(data.execution, data.viewer);
  if (data.execution?.exec) recordSnapshot("Edit");
  setStatus(`Moved ${sel.id} by (${dx.toFixed(3)}, ${dy.toFixed(3)}) µm`);
}

async function applyTransformEdit(op) {
  if (!state.selectedItem) return setStatus("Select a device on layout first", true);
  const sel = state.selectedItem;
  const data = await apiJson("/api/edit/transform", "POST", {
    task: state.task,
    code: state.code,
    units: sel.units,
    op,
    run: true,
    level: "L1",
  });
  if (!data.ok) return setStatus(data.error, true);
  setCode(data.code, true);
  applyExecutionResult(data.execution, data.viewer);
  if (data.execution?.exec) recordSnapshot(op.replace("toggle_", ""));
  setStatus(`Applied ${op} to ${sel.id}`);
}

async function applyPropBar() {
  if (!state.selectedItem || state.selectedItem.kind !== "device") return;
  const sel = state.selectedItem;
  const props = {
    rotation: parseInt($("propRot").value, 10),
    mirror: $("propMirror").checked,
    flip: $("propFlip").checked,
  };
  const data = await apiJson("/api/edit/props", "POST", {
    task: state.task,
    code: state.code,
    units: sel.units,
    props,
    run: true,
    level: "L1",
  });
  if (!data.ok) return setStatus(data.error, true);
  setCode(data.code, true);
  applyExecutionResult(data.execution, data.viewer);
  if (data.execution?.exec) recordSnapshot("Props");
  setStatus(`Updated properties of ${sel.id}`);
}

async function applyDirective(kind, params) {
  if (!state.task || !state.code.trim()) return setStatus("Generate or enter build(c) first", true);
  const data = await apiJson("/api/edit/directive", "POST", {
    task: state.task,
    code: state.code,
    kind,
    params,
    run: true,
    level: "L1",
  });
  if (!data.ok) return setStatus(data.error, true);
  setCode(data.code, true);
  applyExecutionResult(data.execution, data.viewer);
  if (data.execution?.exec) recordSnapshot(kind);
  setStatus(`Added ${kind} directive`);
}

function setBusy(busy, showStop = false) {
  $("btnBestOf4").disabled = busy;
  $("bestKSelect").disabled = busy;
  $("btnAutoLayout").disabled = busy;
  $("btnAutoRepair").disabled = busy;
  if ($("maxRoundsSelect")) $("maxRoundsSelect").disabled = busy;
  $("btnSendFb").disabled = busy;
  $("btnChatAsk").disabled = busy;
  $("btnStopLoop").classList.toggle("hidden", !showStop);
}

async function runBestOf4() {
  if (!state.task) return;
  const k = Math.max(1, Math.min(8, parseInt($("bestKSelect").value || "4", 10)));
  const runPex = $("chkRunPex").checked;
  const nDevs = (state.task.devices || []).length;
  const initEta = Math.max(6, Math.round(6 + nDevs * 0.5 + (runPex && state.task.has_pex && state.magicAvailable ? 10 : 0)));

  appendChat("user", `Running Parallel Best-of-${k} via ${currentModelLabel()}...`);
  setStatus(`Parallel Best-of-${k}: launching ${k} candidates on ${state.llmCfg.model}...`);
  startActivity(`Best-of-${k} · ${state.llmCfg.model}`, `Dispatching ${k} candidate(s) via ${currentModelLabel()}...`, initEta, 6);
  setBusy(true);
  try {
    const resp = await fetch("/api/llm/best_of_k_stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        task: state.task,
        k,
        run_pex: runPex,
        llm_cfg: state.llmCfg,
        lang: state.lang,
        level: "L1",
      }),
    });
    if (!resp.ok || !resp.body) {
      throw new Error(`HTTP ${resp.status}`);
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buf = "";
    let finalData = null;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() || "";
      for (const ln of lines) {
        if (!ln.trim()) continue;
        const msg = JSON.parse(ln);
        if (msg.event === "progress") {
          updateActivity({ stage: `Best-of-${k} · ${msg.stage}`, detail: msg.detail, etaSec: msg.eta_s, pct: msg.pct });
          setStatus(`[${msg.stage}] ${msg.detail}`);
        } else if (msg.event === "done") {
          finalData = msg;
        }
      }
    }
    if (buf.trim()) {
      const msg = JSON.parse(buf.trim());
      if (msg.event === "done") finalData = msg;
    }

    if (!finalData || !finalData.ok) {
      appendChat("error", (finalData && finalData.error) || `Best-of-${k} failed`, false);
      setStatus(`Best-of-${k} failed`, true);
      return;
    }
    const cands = finalData.candidates || [];
    const bestIdx = finalData.best_idx || 1;
    const bestCand = cands.find((c) => c.idx === bestIdx) || cands[0];
    const summaryLines = [];
    for (const c of cands) {
      const st = (c.grade && c.grade.stages) || {};
      const star = c.idx === bestIdx ? "★ " : "  ";
      summaryLines.push(`${star}C${c.idx} [${c.provider}]: exec=${Boolean(c.execution?.exec)} DRC=${c.grade?.drc_count ?? "-"} LVS=${c.grade?.lvs_match ?? "-"} PEX=${st.PEX ?? "-"} (score=${c.score})`);
      if (c.execution?.exec) {
        state.snapshots.push({
          label: c.idx === bestIdx ? `★C${c.idx}` : `C${c.idx}`,
          code: c.code,
          viewer: c.viewer,
          meta: c.execution.meta,
          grade: c.grade,
        });
      }
    }
    const pexSummary = formatPexChatSummary(bestCand && bestCand.grade);
    appendChat(
      "assistant",
      `Parallel Best-of-${k} complete (${currentModelLabel()}, selected C${bestIdx}, ${finalData.elapsed_s}s):\n` +
        summaryLines.join("\n") +
        pexSummary
    );
    if (bestCand && bestCand.code) {
      setCode(bestCand.code, true);
      state.cam.initialized = false;
      applyExecutionResult(bestCand.execution, bestCand.viewer);
      state.grade = bestCand.grade;
      state.activeSnapshotIdx = state.snapshots.length - 1;
      renderTimeline();
      renderVerifySummary();
      renderLeftTables();
      renderSchematic();
      updateStagePills();
      drawLayout();
      setStatus(`Best-of-${k} done (${finalData.elapsed_s}s) — Winner C${bestIdx} (Area=${bestCand.viewer?.area_um2 ?? "-"} µm²)`);
    }
  } catch (err) {
    appendChat("error", String(err), false);
    setStatus(String(err), true);
  } finally {
    stopActivity();
    setBusy(false);
  }
}

async function callLlm(mode, feedbackText = "") {
  if (!state.task) return;
  if ((mode === "feedback" || mode === "ask") && !feedbackText.trim()) return;
  const histSnapshot = state.chatMessages.slice(-8);
  if (mode === "generate") appendChat("user", state.lang === "en" ? "Generate 1-shot layout from schematic." : "スケマから1発レイアウト生成します。");
  else appendChat("user", mode === "ask" ? `[Discuss] ${feedbackText}` : feedbackText);

  const nDevs = (state.task.devices || []).length;
  const is27b = (state.llmCfg.model || "").includes("27b") || state.llmCfg.provider === "tsumiki_27b";
  const baseTag = is27b ? "Base 27B" : "Base 9B";
  const loraTag = is27b ? "TSUMIKI-27B" : "TSUMIKI-9B";
  const stageTitle = mode === "ask"
    ? `${baseTag} · Discuss`
    : mode === "feedback"
    ? `2-Stage Feedback · ${baseTag} → ${loraTag}`
    : `1-Shot Synthesis · ${state.llmCfg.model}`;
  const detailTxt = mode === "ask"
    ? "Analyzing circuit, code, and DRC/LVS/RC-PEX results..."
    : mode === "feedback"
    ? `Stage 1: ${baseTag} planning edits → Stage 2: ${loraTag} synthesizing build(c) + SKY130 compile...`
    : `Generating build(c) via ${state.llmCfg.model} and compiling GDS...`;
  const eta = mode === "ask" ? 6 : Math.max(8, Math.round(8 + nDevs * 0.5));

  const selectedMaxR = Math.max(1, Math.min(8, parseInt(($("maxRoundsSelect") && $("maxRoundsSelect").value) || "5", 10)));
  const isFeedbackAutoRepair = mode === "feedback" && Boolean($("chkAutoGrade") && $("chkAutoGrade").checked) && selectedMaxR > 1;
  const maxFbRounds = isFeedbackAutoRepair ? selectedMaxR : 1;
  state.stopLoopRequested = false;

  setStatus(`Querying ${currentModelLabel()}...`);
  startActivity(stageTitle, detailTxt, eta, 15);
  setBusy(true, isFeedbackAutoRepair);
  try {
    for (let rno = 1; rno <= maxFbRounds; rno++) {
      if (rno > 1 && state.stopLoopRequested) {
        appendChat("assistant", `Stopped auto-repair before Round ${rno}.`);
        break;
      }
      const isRepairRound = rno > 1;
      const roundFb = isRepairRound
        ? `Fix all DRC/LVS/execution errors while preserving the designer's requested change: ${feedbackText}`
        : feedbackText;
      const roundCfg = isRepairRound
        ? { ...state.llmCfg, temperature: Math.max(0.7, state.llmCfg.temperature ?? 0.6) }
        : state.llmCfg;

      if (isRepairRound) {
        updateActivity({
          stage: `Auto-Fix · Round ${rno}/${maxFbRounds} · ${loraTag}`,
          detail: `Repairing verifier errors while keeping your edit ("${feedbackText.slice(0, 48)}...")`,
          etaSec: Math.max(8, Math.round(8 + nDevs * 0.5)),
          pct: Math.min(88, 25 + rno * 14),
        });
        setStatus(`Auto-Fix R${rno}/${maxFbRounds}: Repairing errors via ${roundCfg.model}...`);
      }

      const data = await apiJson("/api/llm", "POST", {
        task: state.task,
        mode,
        code: $("codeEditor").value,
        feedback: roundFb,
        chat_history: isRepairRound ? state.chatMessages.slice(-8) : histSnapshot,
        selection: state.selectedItem,
        grade: state.grade,
        exec_error: state.execError,
        llm_cfg: roundCfg,
        lang: state.lang,
        auto_run: mode !== "ask",
        level: "L1",
      });
      if (!data.ok) {
        appendChat("error", data.error || "LLM request failed", false);
        setStatus(data.error || "LLM failed", true);
        return;
      }
      appendChat("assistant", (isRepairRound ? `[Auto-Fix R${rno}/${maxFbRounds}] ` : "") + (data.message || "Done."));
      if (!data.code) {
        setStatus("Ready.");
        return;
      }

      setCode(data.code, true);
      if (mode === "generate") state.cam.initialized = false;
      applyExecutionResult(data.execution, data.viewer);
      if (mode === "feedback" && data.execution && data.execution.exec && state.viewer) {
        fitLayoutView();
      }

      if (!data.execution || !data.execution.exec) {
        recordSnapshot(isRepairRound ? `FB-R${rno}` : (mode === "generate" ? "R1" : "FB"));
        if (!isFeedbackAutoRepair || data.fallback) break;
        appendChat("assistant", `Exec failed on R${rno} -> auto-repairing (${rno + 1}/${maxFbRounds})...`);
        continue;
      }

      let g = null;
      if ($("chkAutoGrade").checked) {
        const runPex = $("chkRunPex").checked && Boolean(state.task.has_pex);
        updateActivity({
          stage: `${isRepairRound ? `Auto-Fix R${rno}/${maxFbRounds}` : "Auto-Verify"} · ${state.magicAvailable ? "DRC / LVS" : "Geometry"}`,
          detail: state.magicAvailable
            ? `Running Magic DRC, Netgen LVS, KLayout${runPex ? ", ngspice RC-PEX" : ""}...`
            : "Checking SKY130 GDS geometry, area, and port labels...",
          etaSec: state.magicAvailable ? (runPex ? 14 : 6) : 2,
          pct: Math.min(94, 55 + rno * 8),
        });
        g = await runGradeCurrent(true);
      }
      recordSnapshot(isRepairRound ? `FB-R${rno}` : (mode === "generate" ? "R1" : "FB"));

      if (g) {
        const cleanPass = g.lightweight_mode
          ? Boolean(g.structure?.pass)
          : (g.drc_count === 0 && Boolean(g.lvs_match) && g.stages && g.stages.PEX !== false);
        if (cleanPass) {
          if (g.pex_electrical && g.pex_electrical.ran) {
            appendChat("assistant", formatPexChatSummary(g).trim());
          }
          if (isRepairRound && !g.lightweight_mode) {
            setStatus(`Auto-Fix R${rno}/${maxFbRounds} PASSED — DRC: 0, LVS: MATCH${g.stages.PEX ? ", RC-PEX: PASS" : ""}`);
          }
          break;
        }
        if (!isFeedbackAutoRepair || data.fallback || rno >= maxFbRounds || g.lightweight_mode) {
          if (g.pex_electrical && g.pex_electrical.ran) {
            appendChat("assistant", formatPexChatSummary(g).trim());
          }
          break;
        }
        const why = g.drc_count > 0
          ? `DRC=${g.drc_count}`
          : (!g.lvs_match ? "LVS=MISMATCH" : "RC-PEX=FAIL");
        appendChat("assistant", `${why} detected after edit -> auto-repairing (Round ${rno + 1}/${maxFbRounds}) while preserving your request...`);
      } else {
        break;
      }
    }
  } catch (err) {
    appendChat("error", String(err), false);
    setStatus(String(err), true);
  } finally {
    stopActivity();
    setBusy(false, false);
  }
}

async function runAutoRepairLoop() {
  if (!state.task) return;
  const maxRounds = Math.max(1, Math.min(8, parseInt(($("maxRoundsSelect") && $("maxRoundsSelect").value) || "5", 10)));
  const nDevs = (state.task.devices || []).length;
  const runPex = $("chkRunPex").checked && Boolean(state.task.has_pex);
  state.stopLoopRequested = false;
  appendChat("user", `Starting live Step (${maxRounds}R) loop (up to ${maxRounds} rounds, model=${currentModelLabel()}, RC-PEX=${runPex ? "ON" : "OFF"}).`);
  startActivity(`Step (${maxRounds}R) · Round 1/${maxRounds}`, `Synthesizing Round 1 via ${state.llmCfg.model}...`, Math.round(14 + nDevs * 0.6), 10);
  setBusy(true, true);

  try {
    for (let rno = 1; rno <= maxRounds; rno++) {
      if (state.stopLoopRequested) {
        appendChat("assistant", `Stopped by user before Round ${rno}.`);
        break;
      }
      const mode = rno === 1 && !$("codeEditor").value.trim() ? "generate" : "feedback";
      const roundCfg = { ...state.llmCfg, temperature: rno === 1 ? state.llmCfg.temperature : Math.max(0.7, state.llmCfg.temperature) };
      updateActivity({
        stage: `Step (${maxRounds}R) · Round ${rno}/${maxRounds} · LLM`,
        detail: `${mode === "generate" ? "Generating initial layout" : "Repairing from verifier feedback"} via ${roundCfg.model}...`,
        etaSec: Math.round(10 + nDevs * 0.5),
        pct: Math.round(((rno - 1) / maxRounds) * 100 + 8),
      });
      setStatus(`Step R${rno}/${maxRounds}: Generating via ${roundCfg.model}...`);

      const data = await apiJson("/api/llm", "POST", {
        task: state.task,
        mode,
        code: $("codeEditor").value,
        feedback: "",
        grade: state.grade,
        exec_error: state.execError,
        llm_cfg: roundCfg,
        lang: state.lang,
        auto_run: true,
        level: "L1",
      });
      if (!data.ok) {
        appendChat("error", `R${rno} LLM error: ${data.error}`, false);
        break;
      }
      setCode(data.code, true);
      if (rno === 1) state.cam.initialized = false;
      applyExecutionResult(data.execution, data.viewer);

      if (!data.execution || !data.execution.exec) {
        appendChat("assistant", `R${rno} [${data.provider}]: Exec failed -> feeding error back to model.`);
        recordSnapshot(`R${rno}`);
        if (data.fallback) break;
        continue;
      }

      const curPex = $("chkRunPex").checked && Boolean(state.task.has_pex);
      updateActivity({
        stage: `Step (${maxRounds}R) · Round ${rno}/${maxRounds} · Verify`,
        detail: state.magicAvailable
          ? `Running Magic DRC + Netgen LVS + KLayout${curPex ? " + ngspice RC-PEX" : ""}...`
          : "Running SKY130 GDS geometry & pin check...",
        etaSec: state.magicAvailable ? (curPex ? 14 : 6) : 2,
        pct: Math.round(((rno - 0.35) / maxRounds) * 100),
      });
      setStatus(`Step R${rno}/${maxRounds}: Verifying...`);
      const g = await runGradeCurrent(true);
      recordSnapshot(`R${rno}`);
      if (!g) break;

      const st = g.stages || {};
      if (g.lightweight_mode) {
        appendChat("assistant", `R${rno} [${data.provider}]: Area=${g.area_um2} µm², ρ=${g.rho}, Ports=${g.structure?.pass ? "OK" : "MISSING"} (lightweight container mode).`);
        break;
      }
      appendChat(
        "assistant",
        `R${rno} [${data.provider}]: DRC=${g.drc_count}, LVS=${g.lvs_match ? "MATCH" : "FAIL"}, Constr=${st.constraints ? "OK" : "FAIL"}, PEX=${st.PEX == null ? (curPex ? "N/A" : "OFF") : (st.PEX ? "PASS" : "FAIL")}` +
          formatPexChatSummary(g)
      );
      if (st.full_pass || (st.strict_pass && (st.PEX === true || st.PEX === null))) {
        setStatus(`Step (${maxRounds}R) PASSED on Round ${rno}!`);
        break;
      }
      if (data.fallback) break;
    }
  } catch (err) {
    appendChat("error", String(err), false);
    setStatus(String(err), true);
  } finally {
    stopActivity();
    setBusy(false, false);
  }
}

// =====================================================================
// UI WIRING
// =====================================================================
function wireTabs(containerId) {
  const container = $(containerId);
  container.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.onclick = () => {
      const pane = container.closest(".pane");
      container.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      pane.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      $(`tab-${btn.dataset.tab}`).classList.add("active");
    };
  });
}

function wireEvents() {
  wireTabs("leftTabs");
  wireTabs("rightTabs");

  $("btnLangToggle").onclick = () => {
    state.lang = state.lang === "en" ? "ja" : "en";
    localStorage.setItem("tsumiki_gui_lang_v4", state.lang);
    applyLanguage();
  };

  $("taskSelect").onchange = async (e) => {
    await loadTask(e.target.value);
    if (!(state.hfGpu && state.hfGpu.available) && state.llmCfg.provider === "hf_local") {
      await autoLoadShowcaseLayout();
    }
  };
  $("btnBestOf4").onclick = () => runBestOf4();
  $("btnAutoLayout").onclick = () => callLlm("generate");
  $("btnAutoRepair").onclick = () => runAutoRepairLoop();
  $("btnStopLoop").onclick = () => { state.stopLoopRequested = true; };
  $("btnRunLayout").onclick = () => runCurrentLayout(false);
  $("btnCodeRun").onclick = () => runCurrentLayout(false);
  $("btnRunGrade").onclick = () => runGradeCurrent();
  $("chkAutoGrade").onchange = () => syncCheckChips();
  $("chkRunPex").onchange = () => {
    syncCheckChips();
    renderVerifySummary();
    setStatus($("chkRunPex").checked ? "RC-PEX enabled (ngspice post-layout simulation ON)" : "RC-PEX disabled (DRC + LVS + KLayout only)");
  };

  document.querySelectorAll("#stagePills .pill").forEach((pill) => {
    pill.title = "Click to open 🔍 DRC/LVS/PEX tab";
    pill.onclick = () => {
      switchRightTab("verify");
      if (pill.dataset.stage === "PEX" && $("pexSectionHead")) {
        $("pexSectionHead").scrollIntoView({ behavior: "smooth", block: "start" });
      }
    };
  });

  if ($("modelQuickSelect")) {
    $("modelQuickSelect").onchange = async (e) => {
      const preset = MODEL_PRESETS[e.target.value];
      if (!preset) return;
      state.llmCfg = {
        ...state.llmCfg,
        ...preset,
        fallback_heuristic: state.llmCfg.fallback_heuristic !== false,
      };
      localStorage.setItem("tsumiki_gui_llm_cfg_v4", JSON.stringify(state.llmCfg));
      await probeLlmStatus();
      setStatus(`Switched model → ${currentModelLabel()} (${state.llmReachable ? "online" : "CPU showcase / offline"})`);
    };
  }

  $("btnSendFb").onclick = () => {
    const txt = $("fbInput").value;
    $("fbInput").value = "";
    callLlm("feedback", txt);
  };
  $("btnChatAsk").onclick = () => {
    const txt = $("fbInput").value;
    $("fbInput").value = "";
    callLlm("ask", txt);
  };
  $("btnClearChat").onclick = () => {
    state.chatMessages = [];
    $("chatHistory").innerHTML = "";
  };
  $("fbInput").addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      $("btnSendFb").click();
    }
  });

  $("btnUndo").onclick = async () => {
    if (state.historyIdx > 0) {
      state.historyIdx -= 1;
      setCode(state.history[state.historyIdx], false);
      await runCurrentLayout(false);
    }
  };
  $("btnRedo").onclick = async () => {
    if (state.historyIdx < state.history.length - 1) {
      state.historyIdx += 1;
      setCode(state.history[state.historyIdx], false);
      await runCurrentLayout(false);
    }
  };
  $("btnDownloadGds").onclick = () => {
    if (!state.task) return;
    window.open(`/api/download_gds/${encodeURIComponent(state.task.id)}`, "_blank");
  };

  document.querySelectorAll(".tool-btn").forEach((b) => { b.onclick = () => selectTool(b.dataset.tool); });
  $("btnClearRulers").onclick = () => { state.rulers = []; state.rulerDraft = null; drawLayout(); };
  $("btnFit").onclick = () => fitLayoutView();
  $("btnSchemFit").onclick = () => { state.schemCam = { x: 0, y: 0, k: 1 }; renderSchematic(); };
  $("snapSelect").onchange = (e) => { state.snapUm = parseFloat(e.target.value); };
  $("chkShowDiff").onchange = (e) => { state.showDiff = e.target.checked; drawLayout(); };
  $("chkCapHeat").onchange = (e) => { state.showCapHeat = e.target.checked; drawLayout(); };
  $("chkStipple").onchange = (e) => { state.stippleEnabled = e.target.checked; drawLayout(); };
  $("chkShowDrc").onchange = (e) => { state.showDrc = e.target.checked; drawLayout(); };
  $("chkShowMeta").onchange = (e) => { state.showMeta = e.target.checked; drawLayout(); };

  $("btnRotCW").onclick = () => applyTransformEdit("rotate_cw");
  $("btnRotCCW").onclick = () => applyTransformEdit("rotate_ccw");
  $("btnMirror").onclick = () => applyTransformEdit("toggle_mirror");
  $("btnFlip").onclick = () => applyTransformEdit("toggle_flip");
  $("btnGuard").onclick = () => applyTransformEdit("toggle_guard");
  $("btnPropApply").onclick = () => applyPropBar();

  $("btnAddRing").onclick = () => applyDirective("power_ring", { vdd: "VDD", vss: "VSS", width: 1.2 });
  $("btnShieldNet").onclick = () => {
    if (!state.selectedNet) return setStatus("Select a net in Schematic or Layout first", true);
    applyDirective("shield_net", { net: state.selectedNet, shield: "VSS" });
  };

  $("lswAll").onclick = () => {
    if (!state.viewer) return;
    state.viewer.layers.forEach((l) => state.visibleLayers.add(l.key));
    renderLsw(); drawLayout();
  };
  $("lswFeol").onclick = () => {
    state.visibleLayers = new Set(["nwell", "diff", "tap", "poly", "res_id", "licon", "li"]);
    renderLsw(); drawLayout();
  };
  $("lswMetal").onclick = () => {
    state.visibleLayers = new Set(["li", "mcon", "m1", "via1", "m2", "via2", "m3", "via3", "m4", "via4", "m5", "capm"]);
    renderLsw(); drawLayout();
  };
  $("lswNone").onclick = () => {
    state.visibleLayers = new Set();
    renderLsw(); drawLayout();
  };

  document.querySelectorAll(".modal-close").forEach((b) => {
    b.onclick = () => $(b.dataset.close).classList.add("hidden");
  });
  $("btnCustomSpice").onclick = () => $("spiceModal").classList.remove("hidden");
  $("btnParseSpice").onclick = async () => {
    const spice = $("customSpiceText").value;
    const task_id = $("customTaskId").value || "custom_circuit";
    const data = await apiJson("/api/parse_spice", "POST", { spice, task_id });
    if (!data.ok) return alert(data.error || "SPICE parse error");
    $("spiceModal").classList.add("hidden");
    applyLoadedTask(data.task, data.schematic);
  };

  $("btnLlmConfig").onclick = () => {
    $("cfgProvider").value = state.llmCfg.provider;
    $("cfgBaseUrl").value = state.llmCfg.base_url || "";
    $("cfgModel").value = state.llmCfg.model || "";
    $("cfgApiKey").value = state.llmCfg.api_key || "";
    $("cfgTemp").value = state.llmCfg.temperature ?? 0.6;
    $("cfgFallback").checked = state.llmCfg.fallback_heuristic !== false;
    $("cfgProbeResult").textContent = "";
    $("llmModal").classList.remove("hidden");
  };
  $("cfgProvider").onchange = (e) => {
    const v = e.target.value;
    if (v === "hf_local") {
      $("cfgBaseUrl").value = "";
      $("cfgModel").value = "keio-csg/tsumiki-9b-lora";
      $("cfgTemp").value = "0.6";
    } else if (v === "tsumiki_27b") {
      $("cfgBaseUrl").value = "http://127.0.0.1:8000/v1";
      $("cfgModel").value = "tsumiki-27b";
      $("cfgTemp").value = "0.6";
    } else if (v === "tsumiki_9b") {
      $("cfgBaseUrl").value = "http://127.0.0.1:8000/v1";
      $("cfgModel").value = "tsumiki-9b";
      $("cfgTemp").value = "0.6";
    } else if (v === "heuristic") {
      $("cfgBaseUrl").value = "";
      $("cfgModel").value = "heuristic";
      $("cfgTemp").value = "0.0";
    }
  };
  $("btnProbeLlm").onclick = async () => {
    const probeCfg = {
      provider: $("cfgProvider").value,
      base_url: $("cfgBaseUrl").value.trim(),
      api_key: $("cfgApiKey").value.trim(),
    };
    $("cfgProbeResult").textContent = "Testing connection...";
    const res = await apiJson("/api/llm/status", "POST", probeCfg);
    if (res.reachable) {
      $("cfgProbeResult").style.color = "#34d399";
      const extra = res.gpu_name ? ` (${res.gpu_name})` : "";
      $("cfgProbeResult").textContent = `✓ Connected${extra}! Models: ${(res.models || []).join(", ") || "OK"}`;
    } else {
      $("cfgProbeResult").style.color = "#fbbf24";
      $("cfgProbeResult").textContent = res.mode === "cpu_showcase"
        ? "CPU Demo Mode (no GPU attached — verified showcase + live SKY130 compiler active)"
        : `✗ Unreachable: ${res.error || "offline"}`;
    }
  };
  $("btnSaveLlmCfg").onclick = async () => {
    const prov = $("cfgProvider").value;
    const mod = $("cfgModel").value.trim();
    let baseModel = "";
    if (prov === "hf_local") {
      baseModel = mod.includes("27b") ? "Qwen/Qwen3.8-27B" : "Qwen/Qwen3.5-9B";
    } else if (prov === "tsumiki_27b") {
      baseModel = "Qwen/Qwen3.8-27B";
    } else if (prov === "tsumiki_9b") {
      baseModel = "Qwen/Qwen3.5-9B";
    }
    state.llmCfg = {
      provider: prov,
      base_url: $("cfgBaseUrl").value.trim(),
      model: mod,
      base_model: baseModel,
      api_key: $("cfgApiKey").value.trim(),
      temperature: parseFloat($("cfgTemp").value || "0.6"),
      fallback_heuristic: $("cfgFallback").checked,
    };
    localStorage.setItem("tsumiki_gui_llm_cfg_v4", JSON.stringify(state.llmCfg));
    await probeLlmStatus();
    $("llmModal").classList.add("hidden");
    setStatus(`Saved LLM settings (${currentModelLabel()})`);
  };

  window.addEventListener("resize", () => drawLayout());
}

loadPreferences();
wireEvents();
initCanvasEvents();
initSplitters();
initKeyboardShortcuts();
applyLanguage();
syncCheckChips();
initTasks();
