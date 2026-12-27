const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];

const ui = {
  character: $("#character"),
  dialogue: $("#dialogue"),
  input: $("#messageInput"),
  inputCloseButton: $("#inputCloseButton"),
  form: $("#inputForm"),
  send: $("#sendButton"),
  statusDot: $("#statusDot"),
  modeBadge: $("#modeBadge"),
  stateLabel: $("#stateLabel"),
  moodLabel: $("#moodLabel"),
  memoryButton: $("#memoryButton"),
  ttsButton: $("#ttsButton"),
  ttsToggle: $("#ttsToggle"),
  apiKeyStatus: $("#apiKeyStatus"),
  apiKeyInput: $("#apiKeyInput"),
  apiKeySave: $("#apiKeySave"),
  apiKeyClear: $("#apiKeyClear"),
  ttsPreviewButton: $("#ttsPreviewButton"),
  quietButton: $("#quietButton"),
  drawer: $("#memoryDrawer"),
  closeMemory: $("#closeMemoryButton"),
  scrim: $("#scrim"),
  memorySummary: $("#memorySummary"),
  memoryList: $("#memoryList"),
  proactiveSelect: $("#proactiveSelect"),
  userNameSetting: $("#userNameSetting"),
  perceptionToggle: $("#perceptionToggle"),
  perceptionTitleToggle: $("#perceptionTitleToggle"),
  perceptionStatus: $("#perceptionStatus"),
  contentLifeToggle: $("#contentLifeToggle"),
  profileSnapshot: $("#profileSnapshot"),
  profileVersion: $("#profileVersion"),
  consolidateButton: $("#consolidateButton"),
  maintenanceButton: $("#maintenanceButton"),
  memoryModal: $("#memoryModal"),
  memoryModalTitle: $("#memoryModalTitle"),
  memoryModalBody: $("#memoryModalBody"),
  memoryEditText: $("#memoryEditText"),
  memoryModalClose: $("#memoryModalClose"),
  memoryModalCancel: $("#memoryModalCancel"),
  memoryModalSave: $("#memoryModalSave"),
  onboarding: $("#onboarding"),
  onboardingForm: $("#onboardingForm"),
  userName: $("#userName"),
  perceptionConsent: $("#perceptionConsent"),
  toast: $("#toast"),
  creatureButton: $("#creatureButton"),
};

const app = {
  boot: null,
  busy: false,
  streamingBubble: null,
  streamingText: "",
  lastInteraction: Date.now(),
  idleState: "idle",
  toastTimer: null,
  previousProactive: "balanced",
  eventSource: null,
  speechAudio: null,
  speechAudioUrl: "",
  speechToken: 0,
  speechMouthFrame: 0,
  audioContext: null,
  speechAnalyser: null,
  eventsStarted: false,
  memoryModalMode: null,
  memoryModalId: null,
  memories: [],
  lastPetMessage: null,
  ttsEnabled: false,
  speechVoice: null,
  speechActive: false,
  proactiveIdleTimer: null,
  widgetMode: false,
  suppressCreatureClick: false,
  creatureClickTimer: null,
};

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const payload = await response.json().catch(() => ({ ok: false, error: "invalid response" }));
  if (!response.ok || payload.ok === false) {
    throw new Error(payload.error || `HTTP ${response.status}`);
  }
  return payload;
}

function showToast(message, duration = 2200) {
  ui.toast.textContent = message;
  ui.toast.classList.add("show");
  clearTimeout(app.toastTimer);
  app.toastTimer = setTimeout(() => ui.toast.classList.remove("show"), duration);
}

function applyTtsEnabled(enabled) {
  app.ttsEnabled = Boolean(enabled);
  ui.ttsButton.classList.toggle("active", app.ttsEnabled);
  ui.ttsToggle.checked = app.ttsEnabled;
  if (!app.ttsEnabled) cancelSpeech();
}

function finishSpeech() {
  app.speechActive = false;
  if (app.speechMouthFrame) cancelAnimationFrame(app.speechMouthFrame);
  app.speechMouthFrame = 0;
  app.speechAnalyser = null;
  window.MnemosAvatar?.setAudioLevel(0);
  if (app.speechAudio) {
    const audio = app.speechAudio;
    app.speechAudio = null;
    try { audio.pause(); } catch (_) {}
    try { audio.removeAttribute("src"); audio.load(); } catch (_) {}
  }
  if (app.speechAudioUrl) {
    URL.revokeObjectURL(app.speechAudioUrl);
    app.speechAudioUrl = "";
  }
  if (!app.busy) setPresence("idle");
}

function chooseSpeechVoice() {
  if (!("speechSynthesis" in window)) return null;
  const voices = window.speechSynthesis.getVoices();
  app.speechVoice =
    voices.find((voice) => /^zh/i.test(voice.lang) && /Xiaoxiao|Huihui|Yaoyao|Tingting|Chinese/i.test(voice.name)) ||
    voices.find((voice) => /^zh/i.test(voice.lang)) ||
    null;
  return app.speechVoice;
}

function cancelSpeech() {
  app.speechToken += 1;
  finishSpeech();
  if ("speechSynthesis" in window) {
    try { window.speechSynthesis.cancel(); } catch (_) {}
  }
}

function startMouthAnalysis(audio) {
  try {
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextClass) return;
    if (!app.audioContext) app.audioContext = new AudioContextClass();
    void app.audioContext.resume();
    const source = app.audioContext.createMediaElementSource(audio);
    const analyser = app.audioContext.createAnalyser();
    analyser.fftSize = 512;
    analyser.smoothingTimeConstant = 0.35;
    source.connect(analyser);
    analyser.connect(app.audioContext.destination);
    app.speechAnalyser = analyser;
    const samples = new Uint8Array(analyser.fftSize);
    const tick = () => {
      if (!app.speechAnalyser || !app.speechActive) return;
      analyser.getByteTimeDomainData(samples);
      let sum = 0;
      for (const value of samples) {
        const normalized = (value - 128) / 128;
        sum += normalized * normalized;
      }
      const rms = Math.sqrt(sum / samples.length);
      const level = Math.max(0, Math.min(1, (rms - 0.008) * 5.5));
      window.MnemosAvatar?.setAudioLevel(level);
      app.speechMouthFrame = requestAnimationFrame(tick);
    };
    tick();
  } catch (error) {
    console.warn("Audio mouth sync unavailable", error);
  }
}

function speakSystemText(clean, token) {
  if (token !== app.speechToken) return;
  if (!("speechSynthesis" in window) || !("SpeechSynthesisUtterance" in window)) {
    showToast("当前窗口不支持语音朗读");
    finishSpeech();
    return;
  }
  const utterance = new SpeechSynthesisUtterance(clean);
  utterance.lang = "zh-CN";
  utterance.rate = 0.9;
  utterance.pitch = 1.02;
  utterance.volume = 0.9;
  const voice = chooseSpeechVoice();
  if (voice) utterance.voice = voice;
  window.MnemosAvatar?.setAudioLevel(null);
  app.speechActive = true;
  utterance.onstart = () => setPresence("speaking");
  utterance.onend = () => {
    if (token === app.speechToken) finishSpeech();
  };
  utterance.onerror = () => {
    if (token === app.speechToken) finishSpeech();
  };
  window.speechSynthesis.speak(utterance);
}

async function speakNeuralText(clean, token) {
  setPresence("thinking");
  try {
    const response = await fetch("/api/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text: clean,
        voice: "zh-CN-XiaoyiNeural",
        rate: "-5%",
      }),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const blob = await response.blob();
    if (token !== app.speechToken) return;
    app.speechAudioUrl = URL.createObjectURL(blob);
    const audio = new Audio(app.speechAudioUrl);
    app.speechAudio = audio;
    audio.onplay = () => {
      if (token !== app.speechToken) return;
      app.speechActive = true;
      setPresence("speaking");
      startMouthAnalysis(audio);
    };
    audio.onended = () => {
      if (token === app.speechToken) finishSpeech();
    };
    audio.onerror = () => {
      if (token === app.speechToken) speakSystemText(clean, token);
    };
    await audio.play();
  } catch (error) {
    if (token === app.speechToken) {
      console.warn("Neural TTS unavailable; falling back to system voice", error);
      speakSystemText(clean, token);
    }
  }
}

function speakText(text) {
  if (!app.ttsEnabled || !text) return false;
  const clean = sanitizeAssistantText(text).trim();
  if (!clean) return false;
  cancelSpeech();
  const token = app.speechToken;
  app.speechActive = true;
  void speakNeuralText(clean, token);
  return true;
}

async function toggleTts() {
  const next = !app.ttsEnabled;
  applyTtsEnabled(next);
  try {
    await saveSetting({ tts_enabled: next });
  } catch (error) {
    applyTtsEnabled(!next);
    showToast(`语音设置失败：${error.message}`);
  }
}


function updateApiKeyStatus(status = {}) {
  const configured = Boolean(status.configured);
  ui.apiKeyStatus.textContent = configured ? "已配置" : "未配置";
  ui.apiKeyStatus.dataset.configured = configured ? "true" : "false";
  if (app.boot) {
    app.boot.is_mock = status.mode === "mock";
    app.boot.llm_configured = configured;
    ui.modeBadge.textContent = app.boot.is_mock ? "MOCK" : "LIVE";
    ui.modeBadge.title = app.boot.is_mock
      ? "当前使用本地 Mock 对话"
      : `DeepSeek 在线模式 · ${status.model || "deepseek-chat"}`;
  }
}

async function saveApiKey() {
  const apiKey = ui.apiKeyInput.value.trim();
  if (!apiKey) {
    showToast("请先输入 DeepSeek API Key");
    ui.apiKeyInput.focus();
    return;
  }
  ui.apiKeySave.disabled = true;
  try {
    const status = await api("/api/settings/api-key", {
      method: "POST",
      body: JSON.stringify({ api_key: apiKey }),
    });
    ui.apiKeyInput.value = "";
    updateApiKeyStatus(status);
    showToast(status.mode === "deepseek" ? "API Key 已保存，DeepSeek 已启用" : "API Key 已保存");
  } catch (error) {
    showToast(`API Key 保存失败：${error.message}`);
  } finally {
    ui.apiKeySave.disabled = false;
  }
}

async function clearApiKey() {
  ui.apiKeyClear.disabled = true;
  try {
    const status = await api("/api/settings/api-key", {
      method: "POST",
      body: JSON.stringify({ api_key: "" }),
    });
    ui.apiKeyInput.value = "";
    updateApiKeyStatus(status);
    showToast("API Key 已清除，当前回到本地模式");
  } catch (error) {
    showToast(`API Key 清除失败：${error.message}`);
  } finally {
    ui.apiKeyClear.disabled = false;
  }
}


async function togglePerception() {
  const next = !Boolean(app.boot?.settings.perception_enabled);
  ui.perceptionToggle.checked = next;
  try {
    await saveSetting({ perception_enabled: next });
    showToast(next ? "已开启桌面应用感知" : "已关闭桌面应用感知");
  } catch (error) {
    ui.perceptionToggle.checked = !next;
    showToast(`桌面感知设置失败：${error.message}`);
  }
}

function nativeApi() {
  return window.pywebview?.api || null;
}

function initializeWidgetMode() {
  app.widgetMode = new URLSearchParams(window.location.search).get("widget") === "1";
  if (app.widgetMode) document.body.classList.add("widget-mode");
}

function updateHitRegions() {
  const api = nativeApi();
  if (!api?.set_hit_regions) return;
  const dpr = window.devicePixelRatio || 1;
  const width = window.innerWidth;
  const height = window.innerHeight;
  const overlaysOpen =
    ui.onboarding.classList.contains("open") ||
    ui.drawer.classList.contains("open") ||
    ui.memoryModal.classList.contains("open");
  let regions = [];
  if (overlaysOpen) {
    regions = [{ left: 0, top: 0, right: width, bottom: height }];
  } else {
    const addRect = (element, padding = 0, options = {}) => {
      if (!element) return;
      const rect = element.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      regions.push({
        left: rect.left - padding,
        top: rect.top - padding,
        right: rect.right + padding,
        bottom: rect.bottom + padding,
        drag: Boolean(options.drag),
      });
    };
    addRect(ui.creatureButton, 6, { drag: true });
    if (ui.dialogue.scrollHeight > ui.dialogue.clientHeight + 2) addRect(ui.dialogue, 3);
    if (document.body.classList.contains("input-open")) addRect($(".composer"), 4);
    document.querySelectorAll(".message-why").forEach((element) => addRect(element, 5));
  }
  try {
    const result = api.set_hit_regions(regions, dpr, width, height);
    if (result?.catch) result.catch(() => {});
  } catch (_) {}
}

function openInput() {
  if (!app.widgetMode) return;
  document.body.classList.add("input-open");
  resetIdle();
  updateHitRegions();
  setTimeout(() => ui.input.focus(), 40);
}

function closeInput() {
  document.body.classList.remove("input-open");
  ui.input.blur();
  updateHitRegions();
}

function reactCreature() {
  const variants = [
    ["curious", "tilt", "嗯？"],
    ["happy", "wave", "我在。"],
    ["embarrassed", "look_away", "……别一直戳我。"],
  ];
  const pick = variants[Math.floor(Math.random() * variants.length)];
  applyMeta({ emotion: pick[0], motion: pick[1], intensity: 0.45, gaze: "user" });
  playMotion(pick[1]);
  addMessage("pet", pick[2], { meta: true });
}

function bindCreatureInteraction() {
  let pointerDown = false;
  let dragging = false;
  let startX = 0;
  let startY = 0;

  ui.creatureButton.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    pointerDown = true;
    dragging = false;
    startX = event.clientX;
    startY = event.clientY;
    ui.creatureButton.setPointerCapture?.(event.pointerId);
  });

  ui.creatureButton.addEventListener("pointermove", (event) => {
    if (!pointerDown || !app.widgetMode) return;
    if (!dragging && Math.hypot(event.clientX - startX, event.clientY - startY) > 5) {
      dragging = true;
      app.suppressCreatureClick = true;
      setTimeout(() => {
        app.suppressCreatureClick = false;
      }, 500);
    }
  });

  const endPointer = () => {
    if (!pointerDown) return;
    pointerDown = false;
    dragging = false;
    if (app.widgetMode && nativeApi()) updateHitRegions();
  };
  ui.creatureButton.addEventListener("pointerup", endPointer);
  ui.creatureButton.addEventListener("pointercancel", endPointer);
  window.addEventListener("pointerup", endPointer);

  ui.creatureButton.addEventListener("click", () => {
    if (app.suppressCreatureClick) {
      app.suppressCreatureClick = false;
      return;
    }

    if (app.widgetMode && nativeApi()) {
      if (app.creatureClickTimer) return;
      app.creatureClickTimer = setTimeout(() => {
        app.creatureClickTimer = null;
        reactCreature();
      }, 230);
    } else {
      reactCreature();
    }
  });

  ui.creatureButton.addEventListener("dblclick", (event) => {
    event.preventDefault();
    if (!app.widgetMode || !nativeApi()) return;
    clearTimeout(app.creatureClickTimer);
    app.creatureClickTimer = null;
    openInput();
  });

  ui.creatureButton.addEventListener("contextmenu", (event) => {
    if (!app.widgetMode) return;
    event.preventDefault();
    openInput();
  });
}
function setBusy(busy) {
  app.busy = busy;
  ui.send.disabled = busy;
  ui.statusDot.classList.toggle("busy", busy);
}

function setPresence(state) {
  app.idleState = state;
  ui.character.dataset.state = state;
  window.MnemosAvatar?.setPresence(state);
  const labels = {
    idle: "安静待着",
    thinking: "在想",
    speaking: "说话中",
    sleepy: "有点困",
    sleeping: "打盹",
  };
  ui.stateLabel.textContent = labels[state] || "安静待着";
}

function applyMeta(meta = {}) {
  if (!meta) return;
  ui.character.dataset.emotion = meta.emotion || "neutral";
  ui.character.dataset.motion = meta.motion || "idle";
  const intensity = Number(meta.intensity || 0.4);
  ui.character.style.setProperty("--motion-intensity", Math.max(0, Math.min(1, intensity)));
  if (meta.gaze === "away") ui.character.dataset.motion = "look_away";
  window.MnemosAvatar?.setMeta(meta);
}

function playMotion(motion) {
  if (!motion) return;
  const className = `motion-${motion}`;
  ui.character.classList.remove(
    "motion-nod",
    "motion-wave",
    "motion-shrink",
    "motion-tilt"
  );
  void ui.character.offsetWidth;
  ui.character.classList.add(className);
  setTimeout(() => ui.character.classList.remove(className), 760);
  window.MnemosAvatar?.playMotion(motion);
}

function resetIdle() {
  app.lastInteraction = Date.now();
  if (app.idleState === "sleepy" || app.idleState === "sleeping") {
    setPresence("idle");
  }
}

function sanitizeAssistantText(text) {
  return String(text).replace(/\[\[[\s\S]*?\]\]/g, "").replace(/\[\[[\s\S]*$/g, "");
}

function isDialogueAtBottom() {
  return ui.dialogue.scrollHeight - ui.dialogue.scrollTop - ui.dialogue.clientHeight < 28;
}

function addMessage(role, text, options = {}) {
  const stickToBottom = Boolean(options.forceScroll) || isDialogueAtBottom();
  const item = document.createElement("article");
  item.className = `message ${role}`;
  if (options.meta) {
    const meta = document.createElement("div");
    meta.className = "message-meta";
    meta.textContent = role === "pet" ? "MNEMOS" : "YOU";
    item.appendChild(meta);
  }
  const body = document.createElement("div");
  body.className = "message-text";
  body.textContent = text;
  if (options.caret) body.classList.add("typing-caret");
  item.appendChild(body);
  ui.dialogue.appendChild(item);
  if (role === "pet" || role === "user") document.body.classList.add("has-dialogue");
  trimDialogue();
  scrollDialogue(stickToBottom);
  updateHitRegions();
  if (options.why) attachWhyButton(item, options.why);
  return body;
}

function attachWhyButton(item, whyText) {
  if (!item || !whyText || item.querySelector(".message-why")) return;
  const button = document.createElement("button");
  button.className = "message-why";
  button.type = "button";
  button.textContent = "为什么这么说";
  button.addEventListener("click", () => {
    openMemoryModal({
      title: "为什么这么说",
      body: whyText,
      mode: "why",
    });
  });
  item.appendChild(button);
  updateHitRegions();
}

function buildWhyText(event) {
  const lines = [];
  const used = event.used_memories || [];
  const cold = event.used_cold_evidence || [];
  if (used.length) {
    lines.push("本次提供给模型的长期记忆：");
    used.forEach((item) => lines.push(`· [${item.perspective}] ${item.summary}`));
  }
  if (cold.length) {
    lines.push("本次提供给模型的原始对话片段：");
    cold.forEach((item) => lines.push(`· [${item.role}] ${item.excerpt}`));
  }
  return lines.join("\n");
}

function trimDialogue() {
  const messages = [...ui.dialogue.children];
  if (messages.length > 24) {
    messages.slice(0, messages.length - 24).forEach((node) => node.remove());
  }
}

function scrollDialogue(force = false) {
  if (!force && !isDialogueAtBottom()) return;
  requestAnimationFrame(() => {
    ui.dialogue.scrollTop = ui.dialogue.scrollHeight;
  });
}

ui.dialogue.addEventListener("wheel", (event) => {
  event.stopPropagation();
}, { passive: true });

function beginPetStream() {
  app.streamingText = "";
  const body = addMessage("pet", "", { meta: true, caret: true });
  app.streamingBubble = body;
  app.lastPetMessage = body.closest(".message");
  return body;
}

function appendPetStream(text) {
  if (!app.streamingBubble) beginPetStream();
  const stickToBottom = isDialogueAtBottom();
  app.streamingText = sanitizeAssistantText(app.streamingText + text);
  app.streamingBubble.textContent = app.streamingText;
  scrollDialogue(stickToBottom);
}

function finishPetStream() {
  if (!app.streamingBubble) return;
  app.streamingBubble.classList.remove("typing-caret");
  app.streamingBubble = null;
  app.streamingText = "";
}

const PERCEPTION_CATEGORY_LABELS = {
  code: "开发工具",
  writing: "写作工具",
  reading: "阅读工具",
  meeting: "会议应用",
  media: "影音应用",
  browser: "浏览器",
  terminal: "终端",
  social: "社交应用",
  short_video: "短视频",
  gaming: "游戏平台",
  files: "文件管理器",
  unknown: "未知应用",
};

function updatePerceptionStatus(world = {}) {
  if (!ui.perceptionStatus) return;
  const enabled = Boolean(app.boot?.settings.perception_enabled);
  if (!enabled) {
    ui.perceptionStatus.textContent = "桌面感知已关闭";
    ui.perceptionStatus.classList.remove("active");
    return;
  }
  if (world.sensitive) {
    ui.perceptionStatus.textContent = "当前应用涉及隐私，已自动隐藏";
    ui.perceptionStatus.classList.remove("active");
    return;
  }
  const category = PERCEPTION_CATEGORY_LABELS[world.category] || "未知应用";
  const label = String(world.app_label || "").trim();
  if (!label && !world.category) {
    ui.perceptionStatus.textContent = "正在等待前台应用……";
    ui.perceptionStatus.classList.remove("active");
    return;
  }
  const parts = [label || category];
  if (label && world.category && world.category !== "unknown") parts.push(category);
  if (app.boot?.settings.perception_read_title && world.title) parts.push(world.title);
  if (world.fullscreen) parts.push("全屏");
  ui.perceptionStatus.textContent = `当前感知：${parts.join(" · ")}`;
  ui.perceptionStatus.classList.add("active");
}

function updateStateLabels(state = {}) {
  if (state.mood_label) ui.moodLabel.textContent = state.mood_label;
  if (state.energy_label && !app.busy) {
    ui.stateLabel.textContent = state.energy_label === "困" ? "有点困" : "安静待着";
  }
}

function connectEvents() {
  if (app.eventsStarted || !window.EventSource) return;
  app.eventsStarted = true;
  app.eventSource = new EventSource("/api/events");
  app.eventSource.onmessage = (message) => {
    try {
      handlePresenceEvent(JSON.parse(message.data));
    } catch (error) {
      console.debug("presence event ignored", error);
    }
  };
  app.eventSource.onerror = () => {
    // EventSource reconnects automatically. Avoid noisy UI errors here.
  };
}

function handlePresenceEvent(event) {
  if (!event || typeof event !== "object") return;
  if (event.type === "state") {
    updateStateLabels(event.state || {});
    if (event.world) {
      if (app.boot) app.boot.world = event.world;
      updatePerceptionStatus(event.world);
    }
    if (!app.busy) {
      const activity = event.state?.activity;
      if (activity === "sleeping") setPresence("sleeping");
      else if (activity === "sleepy") setPresence("sleepy");
      else setPresence("idle");
    }
    return;
  }
  if (event.type === "world") {
    const world = event.world || {};
    if (app.boot) app.boot.world = world;
    updatePerceptionStatus(world);
    return;
  }
  if (event.type === "micro") {
    if (!app.busy) {
      applyMeta(event);
      playMotion(event.motion);
    }
    return;
  }
  if (event.type === "proactive") {
    if (app.busy || ui.onboarding.classList.contains("open")) return;
    cancelSpeech();
    applyMeta(event.meta || {});
    const reasonLabels = {
      open_loop: "一个具体细节还在她心里，她选择自然提一下。",
      contextual: "她只是此刻想主动说一句。",
      life: "她自己在待着的时候，留下了这点小事。",
      return: "你离开了一段时间后回来了。",
    };
    addMessage("pet", event.text || "", {
      meta: true,
      why: `触发原因：${reasonLabels[event.reason] || event.reason || "主动行为规则"}\n事件 ID：${event.event_id || "local"}`,
    });
    setPresence("speaking");
    playMotion(event.meta?.motion || "tilt");
    if (!speakText(event.text || "")) {
      clearTimeout(app.proactiveIdleTimer);
      app.proactiveIdleTimer = setTimeout(() => {
        if (!app.busy) setPresence("idle");
      }, Math.max(1800, Math.min(6000, (event.text || "").length * 90)));
    }
    return;
  }
  if (event.type === "settings") {
    if (event.proactive_level && app.boot) {
      app.boot.settings.proactive_level = event.proactive_level;
      ui.proactiveSelect.value = event.proactive_level;
      ui.quietButton.classList.toggle("active", event.proactive_level === "quiet");
    }
  }
}

async function bootstrap() {
  connectEvents();
  try {
    const data = await api("/api/bootstrap");
    app.boot = data;
    if (window.MnemosAvatar?.init) {
      window.MnemosAvatar.init(data.avatar).catch((error) => {
        console.warn("Live2D adapter unavailable; keeping SVG avatar", error);
      });
    }
    app.previousProactive = data.settings.proactive_level || "balanced";
    updateApiKeyStatus({
      configured: data.llm_configured,
      mode: data.llm_mode,
      model: data.llm_model,
    });
    ui.proactiveSelect.value = data.settings.proactive_level || "balanced";
    ui.userNameSetting.value = data.settings.user_name || "";
    ui.quietButton.classList.toggle("active", ui.proactiveSelect.value === "quiet");
    ui.perceptionToggle.checked = Boolean(data.settings.perception_enabled);
    ui.perceptionTitleToggle.checked = Boolean(data.settings.perception_read_title);
    ui.contentLifeToggle.checked = Boolean(data.settings.content_life_enabled);
    updatePerceptionStatus(data.world || {});
    applyTtsEnabled(Boolean(data.settings.tts_enabled));
    updateStateLabels(data.state);

    if (data.needs_onboarding) {
      ui.onboarding.classList.add("open");
      ui.onboarding.setAttribute("aria-hidden", "false");
      updateHitRegions();
      ui.userName.focus();
      return;
    }

    if (data.opening) {
      setTimeout(() => {
        applyMeta(data.opening.meta);
        addMessage("pet", data.opening.text, { meta: true });
        if (!speakText(data.opening.text)) setPresence("idle");
      }, 550);
    } else {
      addMessage("system", "她在这里。", {});
    }
  } catch (error) {
    ui.modeBadge.textContent = "OFFLINE";
    addMessage("system", `连接失败：${error.message}`, {});
  }
}

function bindChoices() {
  $$(".choice-row").forEach((row) => {
    row.addEventListener("click", (event) => {
      const button = event.target.closest(".choice");
      if (!button) return;
      row.querySelectorAll(".choice").forEach((item) => item.removeAttribute("data-selected"));
      button.dataset.selected = "true";
    });
  });
}

function choiceValue(name) {
  const row = document.querySelector(`.choice-row[data-choice="${name}"]`);
  return row?.querySelector('.choice[data-selected="true"]')?.dataset.value || "";
}

async function completeOnboarding(event) {
  event.preventDefault();
  const name = ui.userName.value.trim();
  if (!name) return;
  const submit = ui.onboardingForm.querySelector("button[type=submit]");
  submit.disabled = true;
  try {
    const result = await api("/api/onboarding", {
      method: "POST",
      body: JSON.stringify({
        name,
        tone: choiceValue("tone") || "balanced",
        proactive_level: choiceValue("proactive_level") || "balanced",
        perception_enabled: ui.perceptionConsent.checked,
      }),
    });
    ui.onboarding.classList.remove("open");
    ui.onboarding.setAttribute("aria-hidden", "true");
    updateHitRegions();
    applyMeta(result.meta);
    addMessage("pet", result.message, { meta: true });
    playMotion("nod");
    setPresence("idle");
    app.boot.settings.user_name = name;
    app.boot.settings.proactive_level = choiceValue("proactive_level") || "balanced";
    app.previousProactive = app.boot.settings.proactive_level;
    ui.proactiveSelect.value = app.previousProactive;
    showToast("她记住你的称呼了");
  } catch (error) {
    showToast(`设置失败：${error.message}`);
  } finally {
    submit.disabled = false;
  }
}

async function sendMessage(event) {
  event?.preventDefault();
  if (app.busy) return;
  const text = ui.input.value.trim();
  if (!text) return;

  resetIdle();
  cancelSpeech();
  setBusy(true);
  ui.toast.classList.remove("show");
  ui.input.value = "";
  resizeInput();
  addMessage("user", text, { meta: true, forceScroll: true });
  setPresence("thinking");
  finishPetStream();
  const requestStartedAt = performance.now();
  const minimumThinkingMs = 700 + Math.random() * 350;
  let responseStarted = false;

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
    if (!response.ok || !response.body) {
      throw new Error(`HTTP ${response.status}`);
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let done = false;

    while (!done) {
      const read = await reader.read();
      done = read.done;
      buffer += decoder.decode(read.value || new Uint8Array(), { stream: !done });
      let newline = buffer.indexOf("\n");
      while (newline >= 0) {
        const line = buffer.slice(0, newline).trim();
        buffer = buffer.slice(newline + 1);
        if (line) {
          const event = JSON.parse(line);
          if (!responseStarted && ["meta", "chunk", "done"].includes(event.type)) {
            const remaining = Math.max(0, minimumThinkingMs - (performance.now() - requestStartedAt));
            if (remaining > 0) await new Promise((resolve) => setTimeout(resolve, remaining));
            responseStarted = true;
          }
          handleChatEvent(event);
          if (event.type === "chunk") {
            await new Promise((resolve) => setTimeout(resolve, 20));
          }
        }
        newline = buffer.indexOf("\n");
      }
    }
    if (buffer.trim()) handleChatEvent(JSON.parse(buffer));
  } catch (error) {
    addMessage("system", `这次没接上：${error.message}`, {});
    setPresence("idle");
  } finally {
    finishPetStream();
    setBusy(false);
    if (!app.speechActive) setPresence("idle");
    resetIdle();
    ui.input.focus();
  }
}

function handleChatEvent(event) {
  if (event.type === "status") {
    setPresence(event.status === "thinking" ? "thinking" : "idle");
    return;
  }
  if (event.type === "tool") {
    showToast(event.summary || (event.ok ? "动作已执行" : "这个动作没有执行"));
    if (!event.ok) setPresence("thinking");
    return;
  }
  if (event.type === "meta") {
    applyMeta(event);
    setPresence("speaking");
    playMotion(event.motion);
    if (!app.streamingBubble) beginPetStream();
    return;
  }
  if (event.type === "chunk") {
    if (!app.streamingBubble) setPresence("speaking");
    appendPetStream(event.text || "");
    return;
  }
  if (event.type === "done") {
    const speechText = app.streamingText;
    finishPetStream();
    const whyText = buildWhyText(event);
    if (whyText) attachWhyButton(app.lastPetMessage, whyText);
    if (!speakText(speechText)) setPresence("idle");
    updateStateLabels(event.state || {});
    if (event.settings?.proactive_level) {
      if (app.boot) app.boot.settings.proactive_level = event.settings.proactive_level;
      ui.proactiveSelect.value = event.settings.proactive_level;
      ui.quietButton.classList.toggle("active", event.settings.proactive_level === "quiet");
    }
    if (Array.isArray(event.memory_writes) && event.memory_writes.length) {
      const onlySetting = event.memory_writes.every((item) => item.kind === "setting");
      showToast(onlySetting ? event.memory_writes[0].summary : `她记下了 ${event.memory_writes.length} 条新记忆`);
    }
    return;
  }
  if (event.type === "error") {
    console.warn("Mnemos runtime:", event.message);
  }
}

function resizeInput() {
  ui.input.style.height = "auto";
  ui.input.style.height = `${Math.min(ui.input.scrollHeight, 96)}px`;
}

async function openMemory() {
  ui.drawer.classList.add("open");
  ui.drawer.setAttribute("aria-hidden", "false");
  ui.scrim.classList.add("open");
  resetIdle();
  updateHitRegions();
  await loadMemories();
}

function closeMemory() {
  ui.drawer.classList.remove("open");
  ui.drawer.setAttribute("aria-hidden", "true");
  ui.scrim.classList.remove("open");
  updateHitRegions();
}

async function loadMemories() {
  ui.memoryList.innerHTML = '<div class="empty-state">正在读取记忆……</div>';
  try {
    const [memoryData, loopData, llmStatus] = await Promise.all([
      api("/api/memories"),
      api("/api/open-loops"),
      api("/api/settings/llm"),
    ]);
    updateApiKeyStatus(llmStatus);
    const memories = memoryData.memories || [];
    const loops = loopData.open_loops || [];
    app.memories = memories;
    renderProfile(memoryData.profile_snapshot);
    if (app.boot) {
      ui.proactiveSelect.value = app.boot.settings.proactive_level || "balanced";
      ui.userNameSetting.value = app.boot.settings.user_name || "";
      ui.perceptionToggle.checked = Boolean(app.boot.settings.perception_enabled);
      ui.perceptionTitleToggle.checked = Boolean(app.boot.settings.perception_read_title);
      ui.ttsToggle.checked = app.ttsEnabled;
    }
    renderMemorySummary(memories, loops);
    renderMemories(memories, loops);
  } catch (error) {
    ui.memoryList.innerHTML = `<div class="empty-state">读取失败：${escapeHtml(error.message)}</div>`;
  }
}

function renderProfile(snapshot) {
  if (!snapshot) {
    ui.profileSnapshot.textContent = "还没有形成 Profile Snapshot。你可以点击“整理记忆”。";
    ui.profileVersion.textContent = "v0";
    return;
  }
  ui.profileSnapshot.textContent = snapshot.content || "还没有形成 Profile Snapshot。";
  ui.profileVersion.textContent = `v${snapshot.version || 0}`;
}

function renderMemorySummary(memories, loops) {
  const counts = {
    character: memories.filter((item) => item.perspective === "character_experienced").length,
    user: memories.filter((item) => item.perspective === "user_reported").length,
    shared: memories.filter((item) => item.perspective === "shared_experienced").length,
  };
  ui.memorySummary.innerHTML = `
    <span class="summary-pill">她自己的画面 ${counts.character}</span>
    <span class="summary-pill">你告诉她的 ${counts.user}</span>
    <span class="summary-pill">共同经历 ${counts.shared}</span>
    <span class="summary-pill">未完成 ${loops.length}</span>
  `;
}

function renderMemories(memories, loops) {
  const fragments = [];
  if (loops.length) {
    fragments.push('<div class="memory-card"><div class="memory-card-head"><div class="memory-tags"><span class="tag perspective">未完成话题</span></div></div>');
    loops.forEach((loop) => {
      fragments.push(`
        <p>${escapeHtml(loop.content)}</p>
        <div class="memory-card-head" style="margin-top:7px;margin-bottom:0">
          <span class="memory-sub">可以接着聊</span>
          <button class="memory-delete" data-resolve-loop="${escapeHtml(loop.id)}" title="标记已解决">✓</button>
        </div>
      `);
    });
    fragments.push("</div>");
  }

  if (!memories.length) {
    fragments.push('<div class="empty-state">她还什么都没记住。<br>你可以告诉她一件想让她记住的事。</div>');
  } else {
    memories.forEach((memory) => {
      const frame = memory.subjective_frame
        ? `<div class="memory-sub">她的画面：${escapeHtml(JSON.stringify(memory.subjective_frame))}</div>`
        : "";
      fragments.push(`
        <article class="memory-card">
          <div class="memory-card-head">
            <div class="memory-tags">
              <span class="tag">${escapeHtml(memory.kind_label || memory.kind)}</span>
              <span class="tag perspective">${escapeHtml(memory.perspective_label || memory.perspective)}</span>
              ${memory.status === "archived" ? '<span class="tag status">已归档</span>' : ""}
            </div>
            <button class="memory-delete" data-delete-memory="${escapeHtml(memory.id)}" title="忘掉这条">×</button>
          </div>
          <p>${escapeHtml(memory.content)}</p>
          <div class="memory-sub">${escapeHtml(memory.mention_policy_label || memory.mention_policy)} · 确信度 ${Math.round((memory.confidence || 0) * 100)}%</div>
          ${frame}
          <div class="memory-actions">
            <button class="memory-action" data-edit-memory="${escapeHtml(memory.id)}">改正</button>
            <button class="memory-action" data-why-memory="${escapeHtml(memory.id)}">为什么</button>
            <button class="memory-action" data-delete-inline="${escapeHtml(memory.id)}">忘掉</button>
          </div>
        </article>
      `);
    });
  }
  ui.memoryList.innerHTML = fragments.join("");
  ui.memoryList.querySelectorAll("[data-delete-memory], [data-delete-inline]").forEach((button) => {
    button.addEventListener("click", () => deleteMemory(button.dataset.deleteMemory || button.dataset.deleteInline));
  });
  ui.memoryList.querySelectorAll("[data-edit-memory]").forEach((button) => {
    button.addEventListener("click", () => editMemory(button.dataset.editMemory));
  });
  ui.memoryList.querySelectorAll("[data-why-memory]").forEach((button) => {
    button.addEventListener("click", () => whyMemory(button.dataset.whyMemory));
  });
  ui.memoryList.querySelectorAll("[data-resolve-loop]").forEach((button) => {
    button.addEventListener("click", () => resolveLoop(button.dataset.resolveLoop));
  });
}

function openMemoryModal({ title, body, mode, memoryId = null, content = "" }) {
  app.memoryModalMode = mode;
  app.memoryModalId = memoryId;
  ui.memoryModalTitle.textContent = title;
  ui.memoryModalBody.textContent = body || "";
  ui.memoryEditText.value = content;
  ui.memoryEditText.classList.toggle("visible", mode === "edit");
  ui.memoryModalSave.style.display = mode === "edit" ? "" : "none";
  ui.memoryModal.classList.add("open");
  ui.memoryModal.setAttribute("aria-hidden", "false");
  updateHitRegions();
  if (mode === "edit") {
    setTimeout(() => ui.memoryEditText.focus(), 50);
  }
}

function closeMemoryModal() {
  ui.memoryModal.classList.remove("open");
  ui.memoryModal.setAttribute("aria-hidden", "true");
  app.memoryModalMode = null;
  app.memoryModalId = null;
  updateHitRegions();
}

function editMemory(id) {
  const memory = app.memories.find((item) => item.id === id);
  if (!memory) return;
  openMemoryModal({
    title: "改正这条记忆",
    body: `原内容：${memory.content}\n\n保存后会保留旧版本作为历史，不会覆盖。`,
    mode: "edit",
    memoryId: id,
    content: memory.content,
  });
}

async function saveMemoryEdit() {
  if (app.memoryModalMode !== "edit" || !app.memoryModalId) return;
  const content = ui.memoryEditText.value.trim();
  if (!content) {
    showToast("改正后的内容不能为空");
    return;
  }
  ui.memoryModalSave.disabled = true;
  try {
    await api("/api/memories/correct", {
      method: "POST",
      body: JSON.stringify({ id: app.memoryModalId, content }),
    });
    closeMemoryModal();
    showToast("这条记忆已经改正");
    await loadMemories();
  } catch (error) {
    showToast(`改正失败：${error.message}`);
  } finally {
    ui.memoryModalSave.disabled = false;
  }
}

async function whyMemory(id) {
  try {
    const why = await api(`/api/memories/why?id=${encodeURIComponent(id)}`);
    const memory = why.memory;
    const usages = why.usages || [];
    const usageText = usages.length
      ? usages.map((item) => `· ${new Date(item.ts * 1000).toLocaleString()} / ${item.purpose}`).join("\n")
      : "· 还没有被对话使用过";
    openMemoryModal({
      title: "她为什么记得",
      body: [
        `内容：${memory.content}`,
        `视角：${memory.perspective_label || memory.perspective}`,
        `披露：${memory.mention_policy_label || memory.mention_policy}`,
        `来源：${memory.source}`,
        `证据：${memory.evidence || "无"}`,
        "",
        `最近使用：\n${usageText}`,
      ].join("\n"),
      mode: "why",
    });
  } catch (error) {
    showToast(`读取失败：${error.message}`);
  }
}

async function maintainMemories() {
  ui.maintenanceButton.disabled = true;
  const original = ui.maintenanceButton.textContent;
  ui.maintenanceButton.textContent = "维护中…";
  try {
    const data = await api("/api/maintenance", { method: "POST", body: "{}" });
    const result = data.result || {};
    showToast(`维护完成：更新 ${result.changed || 0} 条，归档 ${result.archived || 0} 条`);
    await loadMemories();
  } catch (error) {
    showToast(`维护失败：${error.message}`);
  } finally {
    ui.maintenanceButton.disabled = false;
    ui.maintenanceButton.textContent = original;
  }
}

async function consolidateMemories() {
  ui.consolidateButton.disabled = true;
  const original = ui.consolidateButton.textContent;
  ui.consolidateButton.textContent = "整理中…";
  try {
    const data = await api("/api/consolidate", { method: "POST", body: "{}" });
    const result = data.result || {};
    if (result.ok === false) {
      showToast(`整理失败：${result.error || "未知错误"}`);
    } else if (result.skipped) {
      showToast("暂时没有需要整理的内容");
    } else {
      showToast(`整理完成：新增 ${result.updated || 0} 条，合并 ${result.merged || 0} 条`);
    }
    await loadMemories();
  } catch (error) {
    showToast(`整理失败：${error.message}`);
  } finally {
    ui.consolidateButton.disabled = false;
    ui.consolidateButton.textContent = original;
  }
}

async function deleteMemory(id) {
  if (!confirm("确定要让她忘掉这条记忆吗？")) return;
  try {
    await api("/api/memories/delete", { method: "POST", body: JSON.stringify({ id }) });
    showToast("已经忘掉了");
    await loadMemories();
  } catch (error) {
    showToast(`删除失败：${error.message}`);
  }
}

async function resolveLoop(id) {
  try {
    await api("/api/open-loops/resolve", { method: "POST", body: JSON.stringify({ id }) });
    showToast("这个未完成话题收好了");
    await loadMemories();
  } catch (error) {
    showToast(`更新失败：${error.message}`);
  }
}

async function saveSetting(payload) {
  try {
    await api("/api/settings", { method: "POST", body: JSON.stringify(payload) });
    if (app.boot) Object.assign(app.boot.settings, payload);
    if (Object.hasOwn(payload, "perception_enabled") || Object.hasOwn(payload, "perception_read_title")) {
      updatePerceptionStatus(app.boot?.world || {});
    }
    if (payload.proactive_level) {
      ui.quietButton.classList.toggle("active", payload.proactive_level === "quiet");
    }
    showToast("设置已保存");
  } catch (error) {
    showToast(`保存失败：${error.message}`);
  }
}

async function toggleQuiet() {
  const current = app.boot?.settings.proactive_level || "balanced";
  const next = current === "quiet" ? app.previousProactive || "balanced" : "quiet";
  app.previousProactive = current;
  await saveSetting({ proactive_level: next });
  ui.proactiveSelect.value = next;
  ui.quietButton.classList.toggle("active", next === "quiet");
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function startIdleLoop() {
  setInterval(() => {
    if (app.busy) return;
    const elapsed = Date.now() - app.lastInteraction;
    if (elapsed > 150000 && app.idleState !== "sleeping") {
      setPresence("sleeping");
    } else if (elapsed > 65000 && app.idleState === "idle") {
      setPresence("sleepy");
    }
  }, 3000);
}


function bindElectronNativeDrag() {
  const api = nativeApi();
  if (!window.MNEMOS_ELECTRON || typeof api?.on_drag !== "function") return;

  let startFrame = null;
  api.on_drag((event) => {
    const frame = document.querySelector(".frame");
    if (!frame || !event) return;

    if (event.type === "start") {
      const rect = frame.getBoundingClientRect();
      const pet = ui.creatureButton.getBoundingClientRect();
      startFrame = {
        left: rect.left,
        top: rect.top,
        width: rect.width,
        height: rect.height,
        petLeft: pet.left - rect.left,
        petTop: pet.top - rect.top,
        petWidth: pet.width,
        petHeight: pet.height,
      };
      return;
    }

    if (event.type === "move" && startFrame) {
      const edgeOverhang = 44;
      const minX = -startFrame.petLeft - edgeOverhang;
      const maxX = window.innerWidth - startFrame.petLeft - startFrame.petWidth + edgeOverhang;
      const minY = -startFrame.petTop - edgeOverhang;
      const maxY = window.innerHeight - startFrame.petTop - startFrame.petHeight + edgeOverhang;
      const nextX = Math.max(minX, Math.min(maxX, startFrame.left + Number(event.dx || 0)));
      const nextY = Math.max(minY, Math.min(maxY, startFrame.top + Number(event.dy || 0)));
      frame.style.left = `${nextX}px`;
      frame.style.top = `${nextY}px`;
      frame.style.right = "auto";
      frame.style.bottom = "auto";
      updateHitRegions();
      return;
    }

    if (event.type === "end") {
      if (startFrame && event.moved) {
        const snap = 18;
        let left = Number.parseFloat(frame.style.left || startFrame.left);
        let top = Number.parseFloat(frame.style.top || startFrame.top);
        const petLeft = left + startFrame.petLeft;
        const petTop = top + startFrame.petTop;
        const edgeOverhang = 44;
        if (petLeft <= snap) left = -startFrame.petLeft - edgeOverhang;
        if (petLeft + startFrame.petWidth >= window.innerWidth - snap) {
          left = window.innerWidth - startFrame.petLeft - startFrame.petWidth + edgeOverhang;
        }
        if (petTop <= snap) top = -startFrame.petTop - edgeOverhang;
        if (petTop + startFrame.petHeight >= window.innerHeight - snap) {
          top = window.innerHeight - startFrame.petTop - startFrame.petHeight + edgeOverhang;
        }
        frame.style.left = `${left}px`;
        frame.style.top = `${top}px`;
        frame.style.right = "auto";
        frame.style.bottom = "auto";
      }
      startFrame = null;
      if (event.moved) {
        app.suppressCreatureClick = true;
        setTimeout(() => {
          app.suppressCreatureClick = false;
        }, 500);
      }
      updateHitRegions();
    }
  });
}

function bindNativeDrag() {
  const nativeBridge = () => window.pywebview?.api;
  window.addEventListener("pywebviewready", () => {
    document.body.dataset.native = "true";
    if (app.widgetMode && nativeApi()) {


      nativeApi().set_widget_mode(true);
      updateHitRegions();
      setTimeout(() => {
        try {
          const result = nativeApi().refresh_transparency();
          if (result?.catch) result.catch(() => {});
        } catch (_) {}
      }, 120);
    }
  });

  let dragging = false;
  let lastX = 0;
  let lastY = 0;

  document.querySelector(".topbar").addEventListener("pointerdown", (event) => {
    if (!nativeBridge() || event.target.closest("button")) return;
    dragging = true;
    lastX = event.clientX;
    lastY = event.clientY;
    event.currentTarget.setPointerCapture?.(event.pointerId);
  });

  document.querySelector(".topbar").addEventListener("pointermove", (event) => {
    if (!dragging || !nativeBridge()) return;
    const dx = event.clientX - lastX;
    const dy = event.clientY - lastY;
    if (Math.abs(dx) < 2 && Math.abs(dy) < 2) return;
    lastX = event.clientX;
    lastY = event.clientY;
    const result = nativeBridge().move_by(dx, dy);
    if (result?.catch) result.catch(() => {});
  });

  const endDrag = (event) => {
    dragging = false;
    event.currentTarget?.releasePointerCapture?.(event.pointerId);
  };
  document.querySelector(".topbar").addEventListener("pointerup", endDrag);
  document.querySelector(".topbar").addEventListener("pointercancel", endDrag);
}

window.addEventListener("beforeunload", () => {
  app.eventSource?.close();
});

function bindEvents() {
  ui.form.addEventListener("submit", sendMessage);
  ui.input.addEventListener("input", resizeInput);
  ui.input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      sendMessage();
    }
  });
  ui.input.addEventListener("focus", resetIdle);
  ui.memoryButton.addEventListener("click", openMemory);
  ui.closeMemory.addEventListener("click", closeMemory);
  ui.scrim.addEventListener("click", closeMemory);
  ui.maintenanceButton.addEventListener("click", maintainMemories);
  ui.ttsButton.addEventListener("click", toggleTts);
  ui.ttsToggle.addEventListener("change", toggleTts);
  ui.apiKeySave.addEventListener("click", saveApiKey);
  ui.apiKeyClear.addEventListener("click", clearApiKey);
  ui.apiKeyInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      saveApiKey();
    }
  });
  ui.ttsPreviewButton.addEventListener("click", () => {
    if (!app.ttsEnabled) applyTtsEnabled(true);
    if (!speakText("你好，我是 Mnemos。这样说话自然一点吗？")) {
      showToast("语音朗读暂不可用");
    }
  });
  ui.inputCloseButton.addEventListener("click", closeInput);
  ui.consolidateButton.addEventListener("click", consolidateMemories);
  ui.memoryModalClose.addEventListener("click", closeMemoryModal);
  ui.memoryModalCancel.addEventListener("click", closeMemoryModal);
  ui.memoryModalSave.addEventListener("click", saveMemoryEdit);
  ui.memoryModal.addEventListener("click", (event) => {
    if (event.target === ui.memoryModal) closeMemoryModal();
  });
  ui.onboardingForm.addEventListener("submit", completeOnboarding);
  ui.proactiveSelect.addEventListener("change", () => saveSetting({ proactive_level: ui.proactiveSelect.value }));
  ui.userNameSetting.addEventListener("change", async () => {
    const name = ui.userNameSetting.value.trim();
    ui.userNameSetting.value = name;
    try {
      await saveSetting({ user_name: name });
      showToast(name ? `她以后叫你「${name}」` : "已取消称呼");
    } catch (error) {
      showToast(`称呼保存失败：${error.message}`);
    }
  });
  ui.userNameSetting.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      ui.userNameSetting.blur();
    }
  });
  ui.perceptionToggle.addEventListener("change", () => saveSetting({ perception_enabled: ui.perceptionToggle.checked }));
  ui.perceptionTitleToggle.addEventListener("change", () => saveSetting({ perception_read_title: ui.perceptionTitleToggle.checked }));
  ui.contentLifeToggle.addEventListener("change", () => saveSetting({ content_life_enabled: ui.contentLifeToggle.checked }));
  ui.quietButton.addEventListener("click", toggleQuiet);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      if (ui.memoryModal.classList.contains("open")) closeMemoryModal();
      else if (ui.drawer.classList.contains("open")) closeMemory();
      else if (document.body.classList.contains("input-open")) closeInput();
    }
    resetIdle();
  });
  document.addEventListener("pointerdown", resetIdle);
}

window.MnemosUI = {
  openMemory,
  closeMemory,
  openInput,
  closeInput,
  toggleTts,
  togglePerception,
  speakText,
};

initializeWidgetMode();
bindChoices();
bindNativeDrag();
bindElectronNativeDrag();
bindCreatureInteraction();
bindEvents();
startIdleLoop();
window.addEventListener("resize", updateHitRegions);
setInterval(updateHitRegions, 600);
setTimeout(() => {
  if (app.widgetMode && nativeApi()) {
    nativeApi().set_widget_mode(true);
    updateHitRegions();
  }
}, 500);
bootstrap();