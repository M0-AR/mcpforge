import { acquireEngine, copyText, formatJson, readState, subscribeState } from "./engine.js";
import { escapeHtml, generateArgs, initShell, setEngineStatus, toast } from "./ui.js";

initShell();

const META_VERSION = "io.modelcontextprotocol/protocolVersion";
const META_CLIENT = "io.modelcontextprotocol/clientInfo";

const PRESETS = {
  discover: {
    method: "server/discover",
    params: {},
    protocol: "2026-07-28",
  },
  list: {
    method: "tools/list",
    params: {},
    protocol: "2026-07-28",
  },
  ping: {
    method: "ping",
    params: {},
    protocol: "2026-07-28",
  },
  list_users: {
    method: "tools/call",
    params: { name: "list_users", arguments: { limit: 2 } },
    protocol: "2026-07-28",
  },
  get_product: {
    method: "tools/call",
    params: { name: "get_product", arguments: { product_id: "prd_0001" } },
    protocol: "2026-07-28",
  },
  create_order: {
    method: "tools/call",
    params: {
      name: "create_order",
      arguments: {
        body: {
          user_id: "usr_0001",
          items: [{ product_id: "prd_0001", quantity: 1 }],
        },
      },
    },
    protocol: "2026-07-28",
  },
  unknown: {
    method: "tools/call",
    params: { name: "definitely_not_a_tool", arguments: {} },
    protocol: "2026-07-28",
  },
  initialize: {
    method: "initialize",
    params: { protocolVersion: "2026-07-28" },
    protocol: "2026-07-28",
  },
  bad_version: {
    method: "server/discover",
    params: {},
    protocol: "2099-01-01",
  },
};

let engine;
let ready = false;
let busy = false;
let nextId = 1;
let catalogTools = [];
let history = [];
let currentEntry = null;
let currentView = "pretty";
let settingComposer = false;

const presetChips = document.getElementById("presetChips");
const methodSelect = document.getElementById("methodSelect");
const toolSelect = document.getElementById("toolSelect");
const useToolBtn = document.getElementById("useToolBtn");
const protocolVersion = document.getElementById("protocolVersion");
const paramsInput = document.getElementById("paramsInput");
const sendBtn = document.getElementById("sendBtn");
const clearHistoryBtn = document.getElementById("clearHistoryBtn");
const consoleError = document.getElementById("consoleError");
const consoleChip = document.getElementById("consoleChip");
const responseSub = document.getElementById("responseSub");
const copyResponse = document.getElementById("copyResponse");
const responseMeta = document.getElementById("responseMeta");
const responseTabs = document.getElementById("responseTabs");
const responsePre = document.getElementById("responsePre");
const historyList = document.getElementById("historyList");
const historyCount = document.getElementById("historyCount");

function setPresetPressed(key) {
  presetChips.querySelectorAll("[data-preset]").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.preset === key));
  });
}

function setComposer({ method, params, protocol, preset = "" }) {
  settingComposer = true;
  methodSelect.value = method;
  protocolVersion.value = protocol || "2026-07-28";
  paramsInput.value = formatJson(params || {});
  settingComposer = false;
  setPresetPressed(preset);
  consoleError.innerHTML = "";
}

function showComposeError(message) {
  consoleError.innerHTML = `<div class="error-box" role="alert" style="margin-top:10px"><strong>Request not sent</strong>${escapeHtml(message)}</div>`;
}

function updateViewButtons() {
  responseTabs.querySelectorAll("[data-view]").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.view === currentView));
  });
}

function renderResponse() {
  if (!currentEntry) return;
  updateViewButtons();
  responsePre.textContent = currentView === "raw" ? currentEntry.raw : currentEntry.pretty;
}

function renderHistory() {
  historyCount.textContent = `${history.length} sent`;
  if (!history.length) {
    historyList.innerHTML = '<p class="card-sub" style="margin:0">No requests yet. Try <strong>server/discover</strong> first.</p>';
    return;
  }
  historyList.innerHTML = history
    .map((entry, index) => {
      return `<button class="history-item" type="button" data-index="${index}">
        <span class="method">${escapeHtml(entry.request.method)}</span>
        <span>${escapeHtml(entry.label)}</span>
        <span class="${entry.ok ? "ok" : "bad"}">${entry.ok ? "ok" : escapeHtml(entry.statusShort)}</span>
        <span class="time">id ${escapeHtml(entry.request.id)} · ${entry.elapsed} ms</span>
      </button>`;
    })
    .join("");
}

function presentEntry(entry) {
  currentEntry = entry;
  currentView = "pretty";
  const chips = [
    '<span class="chip chip-read">JSON-RPC 2.0</span>',
    `<span class="chip ${entry.ok ? "chip-read" : "chip-danger"}">${entry.ok ? "success" : "error"}</span>`,
  ];
  if (entry.versionError) chips.push('<span class="chip chip-warn">versionError: true</span>');
  if (entry.toolError) chips.push('<span class="chip chip-warn">isError: true</span>');
  if (entry.errorCode !== null && entry.errorCode !== undefined) {
    chips.push(`<span class="chip chip-danger">code ${escapeHtml(entry.errorCode)}</span>`);
  }
  chips.push(`<span class="chip">${entry.elapsed} ms</span>`);
  chips.push(`<span class="chip">id ${escapeHtml(entry.request.id)}</span>`);
  chips.push(`<span class="chip">${escapeHtml(entry.label)}</span>`);
  responseMeta.innerHTML = chips.join("");
  responseSub.textContent = `${entry.request.method}${entry.label !== entry.request.method ? ` → ${entry.label}` : ""} · Python dispatch + real protocol checks`;
  copyResponse.disabled = false;
  renderResponse();
}

function buildEntry(request, result, elapsed) {
  const reply = result.reply ?? null;
  const versionError = Boolean(result.versionError);
  const rpcError = reply && typeof reply === "object" ? reply.error : null;
  const toolError = Boolean(reply && reply.result && reply.result.isError === true);
  const ok = !versionError && !rpcError && !toolError;
  const errorCode = rpcError ? rpcError.code : versionError ? -32022 : null;
  const toolName = request.method === "tools/call" && typeof request.params.name === "string" ? request.params.name : request.method;
  let statusShort = "ok";
  if (versionError) statusShort = "version";
  else if (rpcError) statusShort = String(rpcError.code);
  else if (toolError) statusShort = "isError";
  return {
    request,
    reply,
    versionError,
    toolError,
    ok,
    errorCode,
    statusShort,
    label: toolName,
    elapsed,
    pretty: formatJson(reply),
    raw: formatJson({ request, response: reply }),
  };
}

async function sendRequest() {
  if (!ready || busy) return;
  consoleError.innerHTML = "";
  let rawParams;
  try {
    const source = paramsInput.value.trim();
    rawParams = JSON.parse(source || "{}");
  } catch (error) {
    showComposeError(`Params is not valid JSON: ${error.message}`);
    return;
  }
  if (rawParams === null || Array.isArray(rawParams) || typeof rawParams !== "object") {
    showComposeError("Params must be a JSON object, for example {\"name\": \"list_users\", \"arguments\": {\"limit\": 2}}.");
    return;
  }
  const params = JSON.parse(JSON.stringify(rawParams));
  const existingMeta = params._meta && typeof params._meta === "object" && !Array.isArray(params._meta) ? params._meta : {};
  const meta = { ...existingMeta };
  const version = protocolVersion.value.trim();
  if (version) meta[META_VERSION] = version;
  meta[META_CLIENT] = { name: "mcpforge-preview", version: "1.0.0" };
  params._meta = meta;
  const request = {
    jsonrpc: "2.0",
    id: nextId++,
    method: methodSelect.value,
    params,
  };
  busy = true;
  sendBtn.disabled = true;
  sendBtn.setAttribute("aria-busy", "true");
  sendBtn.textContent = "Sending…";
  responseMeta.innerHTML = '<span class="chip">Sending…</span>';
  responseSub.textContent = "Waiting for Python dispatch…";
  responsePre.textContent = "…";
  try {
    await new Promise((resolve) => window.setTimeout(resolve, 30));
    const start = performance.now();
    const result = await engine.dispatch(request);
    const elapsed = Math.max(1, Math.round(performance.now() - start));
    if (!result.ok) {
      const message = result.error || "Dispatch failed";
      showComposeError(message);
      responseMeta.innerHTML = '<span class="chip chip-danger">dispatch error</span>';
      responseSub.textContent = "The engine could not handle this request.";
      responsePre.textContent = message;
      return;
    }
    const entry = buildEntry(request, result, elapsed);
    history.unshift(entry);
    history = history.slice(0, 20);
    renderHistory();
    presentEntry(entry);
    consoleChip.textContent = `${request.method}${entry.label !== request.method ? ` → ${entry.label}` : ""} · ${entry.ok ? "ok" : "error"}`;
  } catch (error) {
    showComposeError(error.message || String(error));
    responseMeta.innerHTML = '<span class="chip chip-danger">dispatch error</span>';
    responsePre.textContent = error.stack || error.message || String(error);
  } finally {
    busy = false;
    sendBtn.disabled = !ready;
    sendBtn.removeAttribute("aria-busy");
    sendBtn.textContent = "Send request";
  }
}

function populateTools(items) {
  catalogTools = Array.isArray(items) ? items : [];
  toolSelect.innerHTML = catalogTools.length
    ? catalogTools.map((tool) => `<option value="${escapeHtml(tool.name)}">${escapeHtml(tool.name)} · ${escapeHtml(tool.method)}</option>`).join("")
    : '<option value="">No tools in catalog</option>';
  useToolBtn.disabled = catalogTools.length === 0;
}

function loadToolCall(tool, announce = false) {
  if (!tool) return;
  const args = generateArgs(tool);
  const protocol = protocolVersion.value.trim() || "2026-07-28";
  setComposer({
    method: "tools/call",
    params: { name: tool.name, arguments: args },
    protocol,
  });
  toolSelect.value = tool.name;
  consoleChip.textContent = `Loaded ${tool.name} — edit and send`;
  if (announce) toast(`Loaded ${tool.name} from Tool Explorer — edit the arguments, then send.`, 3200);
  sendBtn.focus();
}

presetChips.addEventListener("click", (event) => {
  const button = event.target.closest("[data-preset]");
  if (!button) return;
  const preset = PRESETS[button.dataset.preset];
  if (!preset) return;
  setComposer({ ...preset, preset: button.dataset.preset });
  const requestedName = preset.method === "tools/call" && preset.params.name ? preset.params.name : "";
  if (requestedName && catalogTools.some((tool) => tool.name === requestedName)) toolSelect.value = requestedName;
  sendBtn.focus();
});

["methodSelect", "protocolVersion", "paramsInput"].forEach((id) => {
  document.getElementById(id).addEventListener("input", () => {
    if (!settingComposer) setPresetPressed("");
  });
});

useToolBtn.addEventListener("click", () => {
  const tool = catalogTools.find((item) => item.name === toolSelect.value);
  if (tool) loadToolCall(tool);
});
sendBtn.addEventListener("click", sendRequest);
paramsInput.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
    event.preventDefault();
    sendRequest();
  }
});
responseTabs.addEventListener("click", (event) => {
  const button = event.target.closest("[data-view]");
  if (!button) return;
  currentView = button.dataset.view;
  renderResponse();
});
copyResponse.addEventListener("click", () => {
  if (currentEntry) copyText(responsePre.textContent, copyResponse);
});
clearHistoryBtn.addEventListener("click", () => {
  history = [];
  renderHistory();
  toast("Request history cleared");
});
historyList.addEventListener("click", (event) => {
  const button = event.target.closest("[data-index]");
  if (!button) return;
  const entry = history[Number(button.dataset.index)];
  if (!entry) return;
  const params = JSON.parse(JSON.stringify(entry.request.params || {}));
  const meta = params._meta && typeof params._meta === "object" ? params._meta : {};
  const protocol = typeof meta[META_VERSION] === "string" ? meta[META_VERSION] : "2026-07-28";
  delete params._meta;
  setComposer({ method: entry.request.method, params, protocol });
  if (entry.request.method === "tools/call" && typeof params.name === "string" && catalogTools.some((tool) => tool.name === params.name)) {
    toolSelect.value = params.name;
  }
  presentEntry(entry);
  sendBtn.focus();
});

async function refreshFromState(payload, announce = false) {
  if (!ready || busy) return;
  const result = await engine.forge(payload.specText, payload.options || {});
  if (!result.ok) return;
  populateTools(result.catalog.tools);
  consoleChip.textContent = `${result.catalog.toolCount} tools · ${result.catalog.name}`;
  history = [];
  currentEntry = null;
  renderHistory();
  copyResponse.disabled = true;
  responseMeta.innerHTML = '<span class="chip">Catalog updated</span>';
  responseSub.textContent = "A fresh catalog is loaded in the Python engine. Send a request.";
  responsePre.textContent = "The spec changed in Spec Studio, so the server catalog and request history were reset.\nSend server/discover or tools/list to inspect the new surface.";
  if (announce) toast("Catalog updated in Protocol Console");
}

async function boot() {
  const saved = readState();
  if (saved && saved.catalog && Array.isArray(saved.catalog.tools)) populateTools(saved.catalog.tools);
  setEngineStatus("loading", "Starting Python engine…");
  try {
    engine = await acquireEngine();
    const meta = await engine.init();
    ready = true;
    sendBtn.disabled = false;
    setEngineStatus("ready", `Engine ready · Python ${meta.python}`);
    const spec = saved && saved.specText ? saved.specText : engine.defaultSpec();
    const result = await engine.forge(spec, (saved && saved.options) || {});
    if (!result.ok) throw new Error(result.error || "Could not build the demo catalog");
    populateTools(result.catalog.tools);
    consoleChip.textContent = `${result.catalog.toolCount} tools · ${result.catalog.name}`;
    let requested = null;
    try {
      requested = localStorage.getItem("mcpforge.console.tool");
      if (requested) localStorage.removeItem("mcpforge.console.tool");
    } catch (error) {
      requested = null;
    }
    if (requested && catalogTools.some((tool) => tool.name === requested)) {
      loadToolCall(catalogTools.find((tool) => tool.name === requested), true);
    }
  } catch (error) {
    setEngineStatus("error", "Engine unavailable");
    consoleChip.textContent = "Engine offline";
    showComposeError(error.message || String(error));
    responsePre.textContent = "The in-browser Python engine could not start. Reload with network access to cdn.jsdelivr.net.";
  }
}

try {
  const toolChannel = new BroadcastChannel("mcpforge-console-tool");
  toolChannel.addEventListener("message", (event) => {
    const name = event.data && event.data.name;
    if (!name) return;
    const tool = catalogTools.find((item) => item.name === name);
    if (tool) loadToolCall(tool, true);
  });
  window.addEventListener("beforeunload", () => toolChannel.close());
} catch (error) {
  // BroadcastChannel is optional; the storage fallback still works on load.
}

subscribeState((payload) => {
  if (!payload || typeof payload.specText !== "string") return;
  refreshFromState(payload, true).catch((error) => console.warn("Could not refresh the console catalog", error));
});

boot();
