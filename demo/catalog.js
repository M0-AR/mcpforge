import { acquireEngine, formatJson, readState, subscribeState } from "./engine.js";
import { escapeHtml, initShell, setEngineStatus } from "./ui.js";

initShell();

const METHOD_ORDER = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"];
let catalog = null;
let query = "";
let methodFilter = "";
let groupFilter = "";
let selectedName = null;

const searchInput = document.getElementById("toolSearch");
const methodChips = document.getElementById("methodChips");
const clearFilters = document.getElementById("clearFilters");
const listCaption = document.getElementById("listCaption");
const catalogList = document.getElementById("catalogList");
const toolDetail = document.getElementById("toolDetail");
const groupChart = document.getElementById("groupChart");
const chartHint = document.getElementById("chartHint");
const kpiRow = document.getElementById("kpiRow");
const titleChip = document.getElementById("catalogTitleChip");

function navigateTo(page) {
  if (window.parent && window.parent !== window) {
    try {
      const navigate = window.parent.McpForgeDemo && window.parent.McpForgeDemo.navigate;
      if (typeof navigate === "function") {
        navigate(page);
        return;
      }
    } catch (error) {
      // Fall through to a normal navigation.
    }
  }
  window.location.href = `${page}.html`;
}

function tools() {
  return catalog && Array.isArray(catalog.tools) ? catalog.tools : [];
}

function groupsOf(items) {
  return [...new Set(items.map((tool) => tool.group || "root"))].sort((a, b) => a.localeCompare(b));
}

function filteredTools() {
  const needle = query.trim().toLowerCase();
  return tools().filter((tool) => {
    if (methodFilter && tool.method !== methodFilter) return false;
    if (groupFilter && (tool.group || "root") !== groupFilter) return false;
    if (!needle) return true;
    return [tool.name, tool.title, tool.path, tool.description]
      .filter(Boolean)
      .some((value) => String(value).toLowerCase().includes(needle));
  });
}

function renderKpis() {
  const items = tools();
  const groups = groupsOf(items);
  const readOnly = items.filter((tool) => tool.annotations?.readOnlyHint).length;
  const destructive = items.filter((tool) => tool.annotations?.destructiveHint).length;
  titleChip.textContent = catalog ? `${catalog.title} · v${catalog.version}` : "Loading catalog…";
  kpiRow.innerHTML = `
    <div class="kpi" style="--kpi-glow:#dff5ef"><span class="kpi-label">Generated tools</span><span class="kpi-value">${items.length}</span><span class="kpi-note">one per API operation</span></div>
    <div class="kpi" style="--kpi-glow:#e8effc"><span class="kpi-label">Resource groups</span><span class="kpi-value">${groups.length}</span><span class="kpi-note">${escapeHtml(groups.join(" · ") || "none")}</span></div>
    <div class="kpi" style="--kpi-glow:#efeafb"><span class="kpi-label">Read-only tools</span><span class="kpi-value">${readOnly}</span><span class="kpi-note">safe discovery calls</span></div>
    <div class="kpi" style="--kpi-glow:#fdf1dd"><span class="kpi-label">State-changing</span><span class="kpi-value">${destructive}</span><span class="kpi-note">POST, PATCH, PUT, DELETE</span></div>`;
}

function renderChart() {
  const items = tools();
  const counts = new Map();
  items.forEach((tool) => {
    const group = tool.group || "root";
    counts.set(group, (counts.get(group) || 0) + 1);
  });
  const entries = [...counts.entries()].sort((a, b) => a[0].localeCompare(b[0]));
  const max = Math.max(1, ...entries.map(([, count]) => count));
  groupChart.innerHTML = entries
    .map(([group, count]) => {
      const height = Math.max(10, Math.round((count / max) * 58));
      const active = groupFilter === group;
      return `<button class="bar-col" type="button" data-group="${escapeHtml(group)}" aria-pressed="${active}" aria-label="${count} ${escapeHtml(group)} tools; filter by ${escapeHtml(group)}">
        <span class="bar-value">${count}</span>
        <span class="bar" style="height:${height}px"></span>
        <span class="bar-label">${escapeHtml(group)}</span>
      </button>`;
    })
    .join("") || '<p class="card-sub">No tools to chart yet.</p>';
  groupChart.style.minWidth = `${Math.max(480, entries.length * 82)}px`;
  chartHint.textContent = groupFilter ? `Group: ${groupFilter}` : "All groups";
}

function renderMethodChips() {
  const counts = new Map();
  tools().forEach((tool) => counts.set(tool.method, (counts.get(tool.method) || 0) + 1));
  const methods = METHOD_ORDER.filter((method) => counts.has(method));
  methodChips.innerHTML = [
    `<button class="filter-chip" type="button" data-method="" aria-pressed="${methodFilter === ""}">All methods ${tools().length}</button>`,
    ...methods.map(
      (method) =>
        `<button class="filter-chip" type="button" data-method="${method}" aria-pressed="${methodFilter === method}">${method} ${counts.get(method)}</button>`,
    ),
  ].join("");
}

function renderList() {
  const items = tools();
  const visible = filteredTools();
  if (!visible.some((tool) => tool.name === selectedName)) {
    selectedName = visible.length ? visible[0].name : null;
  }
  const parts = [`<span>${visible.length} of ${items.length} tools</span>`];
  if (groupFilter) parts.push(`<span>group “${escapeHtml(groupFilter)}”</span>`);
  if (methodFilter) parts.push(`<span>${escapeHtml(methodFilter)}</span>`);
  if (query.trim()) parts.push(`<span>search “${escapeHtml(query.trim())}”</span>`);
  listCaption.innerHTML = parts.join(" · ");
  clearFilters.hidden = !(groupFilter || methodFilter || query.trim());
  catalogList.innerHTML = visible
    .map((tool) => {
      const readOnly = tool.annotations?.readOnlyHint;
      return `<button class="tool-row" type="button" data-tool="${escapeHtml(tool.name)}" aria-pressed="${tool.name === selectedName}">
        <span class="chip chip-method chip-${escapeHtml(tool.method.toLowerCase())}">${escapeHtml(tool.method)}</span>
        <span style="min-width:0"><span class="name">${escapeHtml(tool.name)}</span><span class="path">${escapeHtml(tool.path)}</span></span>
        <span class="chip ${readOnly ? "chip-read" : "chip-warn"}">${readOnly ? "read" : "mutate"}</span>
      </button>`;
    })
    .join("") || `<div class="empty-state"><strong>No tools match these filters</strong><p>Try a different search, method or group — or clear the filters.</p></div>`;
  renderDetail();
}

function annotationCell(label, value) {
  const enabled = value === true;
  return `<div class="annotation"><span>${escapeHtml(label)}</span><span class="${enabled ? "on" : "off"}">${enabled ? "true" : "false"}</span></div>`;
}

function renderDetail() {
  const tool = tools().find((item) => item.name === selectedName);
  if (!tool) {
    toolDetail.innerHTML = `<div class="empty-state"><strong>Select a tool</strong><p>Choose a tool from the catalog to inspect its contract.</p></div>`;
    return;
  }
  const annotations = tool.annotations || {};
  const params = Array.isArray(tool.params) ? tool.params : [];
  const paramRows = params
    .map((param) => {
      const type = param.schema && typeof param.schema === "object" ? param.schema.type || "schema" : "schema";
      return `<div class="tool-result">
        <span class="chip chip-method">${escapeHtml(param.location)}</span>
        <span class="tool-name">${escapeHtml(param.arg)}${param.arg !== param.name ? ` <span class="finding-target">(${escapeHtml(param.name)})</span>` : ""}</span>
        <span class="chip">${escapeHtml(type)}${param.required ? ' · <span>required</span>' : ""}</span>
        <span class="tool-path">${escapeHtml(param.style)}</span>
      </div>`;
    })
    .join("");
  const bodyRow = tool.body_arg
    ? `<div class="tool-result"><span class="chip chip-method">${escapeHtml(tool.body_kind || "body")}</span><span class="tool-name">${escapeHtml(tool.body_arg)}</span><span class="chip">${tool.body_required ? "required" : "optional"}</span></div>`
    : "";
  toolDetail.innerHTML = `
    <div class="detail-head">
      <div style="min-width:0">
        <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center">
          <span class="chip chip-method chip-${escapeHtml(tool.method.toLowerCase())}">${escapeHtml(tool.method)}</span>
          <span class="chip">${escapeHtml(tool.group || "root")}</span>
          ${tool.hasOutput ? '<span class="chip chip-read">outputSchema</span>' : ""}
        </div>
        <h3>${escapeHtml(tool.name)}</h3>
        <p class="card-sub" style="margin:0">${escapeHtml(tool.title)} · <code>${escapeHtml(tool.path)}</code></p>
      </div>
      <button class="btn btn-sm btn-dark" type="button" data-try-tool="${escapeHtml(tool.name)}">Send in Console →</button>
    </div>
    <p class="detail-desc">${escapeHtml(tool.description)}</p>
    <div class="annotation-grid">
      ${annotationCell("readOnlyHint", annotations.readOnlyHint)}
      ${annotationCell("destructiveHint", annotations.destructiveHint)}
      ${annotationCell("idempotentHint", annotations.idempotentHint)}
      ${annotationCell("openWorldHint", annotations.openWorldHint)}
    </div>
    <p class="card-sub" style="margin:0 0 9px">Base URL <code>${escapeHtml(tool.base_url || catalog.base_url || "not declared")}</code></p>
    ${params.length || bodyRow ? `<div class="tool-result-list" style="max-height:none;margin-bottom:11px" aria-label="Parameters">${paramRows}${bodyRow}</div>` : '<p class="card-sub" style="margin:0 0 11px">This tool takes no parameters or request body.</p>'}
    <details class="schema-block">
      <summary class="schema-toggle"><span>Input schema</span><span>JSON Schema · additionalProperties: false</span></summary>
      <pre class="code-block light" style="margin-top:7px;max-height:260px">${escapeHtml(formatJson(tool.inputSchema))}</pre>
    </details>
    <details class="schema-block">
      <summary class="schema-toggle"><span>Output schema</span><span>${tool.outputSchema && Object.keys(tool.outputSchema).length ? "validated structured output" : tool.hasOutput ? "declared (empty schema)" : "text content only"}</span></summary>
      ${tool.hasOutput ? `<pre class="code-block light" style="margin-top:7px;max-height:230px">${escapeHtml(formatJson(tool.outputSchema))}</pre>` : '<p class="card-sub" style="margin-top:7px">No JSON success schema was declared for this operation, so the response is returned as text content.</p>'}
    </details>`;
}

function renderAll() {
  if (!catalog) return;
  const items = tools();
  if (groupFilter && !groupsOf(items).includes(groupFilter)) groupFilter = "";
  if (methodFilter && !items.some((tool) => tool.method === methodFilter)) methodFilter = "";
  renderKpis();
  renderChart();
  renderMethodChips();
  renderList();
}

searchInput.addEventListener("input", () => {
  query = searchInput.value;
  renderList();
});
methodChips.addEventListener("click", (event) => {
  const button = event.target.closest("[data-method]");
  if (!button) return;
  methodFilter = button.dataset.method;
  renderMethodChips();
  renderList();
});
groupChart.addEventListener("click", (event) => {
  const button = event.target.closest("[data-group]");
  if (!button) return;
  const group = button.dataset.group;
  groupFilter = groupFilter === group ? "" : group;
  renderChart();
  renderList();
});
clearFilters.addEventListener("click", () => {
  query = "";
  methodFilter = "";
  groupFilter = "";
  searchInput.value = "";
  renderChart();
  renderMethodChips();
  renderList();
});
catalogList.addEventListener("click", (event) => {
  const button = event.target.closest("[data-tool]");
  if (!button) return;
  selectedName = button.dataset.tool;
  renderList();
});
toolDetail.addEventListener("click", (event) => {
  const button = event.target.closest("[data-try-tool]");
  if (!button) return;
  try {
    const channel = new BroadcastChannel("mcpforge-console-tool");
    channel.postMessage({ name: button.dataset.tryTool });
    channel.close();
  } catch (error) {
    // The console also reads the selected tool from storage.
  }
  try {
    localStorage.setItem("mcpforge.console.tool", button.dataset.tryTool);
  } catch (error) {
    // Ignore storage restrictions.
  }
  navigateTo("console");
});
document.getElementById("openConsole").addEventListener("click", () => navigateTo("console"));

async function boot() {
  const saved = readState();
  if (saved && saved.catalog && Array.isArray(saved.catalog.tools)) {
    catalog = saved.catalog;
    renderAll();
  }
  setEngineStatus("loading", "Starting Python engine…");
  try {
    const engine = await acquireEngine();
    const meta = await engine.init();
    setEngineStatus("ready", `Engine ready · Python ${meta.python}`);
    if (!catalog) {
      let spec = saved && saved.specText;
      if (!spec) spec = engine.defaultSpec();
      const result = await engine.forge(spec, (saved && saved.options) || {});
      if (!result.ok) throw new Error(result.error || "Could not build the demo catalog");
      catalog = result.catalog;
      renderAll();
    }
  } catch (error) {
    setEngineStatus("error", "Engine unavailable");
    if (!catalog) {
      catalogList.innerHTML = `<div class="empty-state"><strong>Catalog unavailable</strong><p>${escapeHtml(error.message || String(error))}</p></div>`;
      toolDetail.innerHTML = '<div class="empty-state"><strong>Engine offline</strong><p>Open Spec Studio first or reload with network access to cdn.jsdelivr.net.</p></div>';
    }
  }
}

subscribeState((payload) => {
  if (!payload || !payload.catalog || !Array.isArray(payload.catalog.tools)) return;
  catalog = payload.catalog;
  renderAll();
});

boot();
