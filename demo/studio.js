import {
  acquireEngine,
  copyText,
  formatJson,
  publishState,
  readState,
} from "./engine.js";
import {
  engineFailure,
  escapeHtml,
  initShell,
  renderFindings,
  setEngineStatus,
  toast,
  wireTabs,
} from "./ui.js";

initShell();

const editor = document.getElementById("specEditor");
const buildBtn = document.getElementById("buildBtn");
const resetBtn = document.getElementById("resetBtn");
const exportBtn = document.getElementById("exportBtn");
const errorBox = document.getElementById("studioError");
const reportChip = document.getElementById("reportChip");
const resultBody = document.getElementById("resultBody");
const findingsBody = document.getElementById("findingsBody");
const findingsCount = document.getElementById("findingsCount");
const normalizedPre = document.getElementById("normalizedPre");
const copyNormalized = document.getElementById("copyNormalized");
const optionIds = ["optMethods", "optTag", "optMaxTools", "optInclude", "optExclude", "optName"];
const optionKeys = ["methods", "tags", "max_tools", "include", "exclude", "name"];

let engine;
let ready = false;
let busy = false;
let currentResult = null;
let currentOptions = {};
let currentSpecText = "";
let seedSpecText = "";
let widgetsSpecText = "";
const presetButtons = Array.from(document.querySelectorAll("[data-preset]"));

wireTabs(document.getElementById("resultTabs"));

function setPreset(name) {
  presetButtons.forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.preset === name));
  });
}

function readOptions() {
  const options = {};
  optionIds.forEach((id, index) => {
    const value = document.getElementById(id).value.trim();
    if (value) options[optionKeys[index]] = value;
  });
  return options;
}

function writeOptions(options = {}) {
  optionIds.forEach((id, index) => {
    const value = options[optionKeys[index]];
    document.getElementById(id).value = value === undefined || value === null ? "" : String(value);
  });
}

function setSteps(state) {
  ["stepParse", "stepNormalize", "stepBuild", "stepReview"].forEach((id, index) => {
    const node = document.getElementById(id);
    node.classList.remove("done", "active");
    if (state === "done") node.classList.add("done");
    if (state === "active" && index === 0) node.classList.add("active");
  });
}

function showError(message) {
  errorBox.innerHTML = `<div class="error-box" role="alert"><strong>Build failed</strong>${escapeHtml(message)}</div>`;
}

function clearError() {
  errorBox.innerHTML = "";
}

function toolRow(tool) {
  const output = tool.hasOutput ? '<span class="chip chip-read">outputSchema</span>' : "";
  return `<div class="tool-result">
    <span class="chip chip-method chip-${escapeHtml(tool.method.toLowerCase())}">${escapeHtml(tool.method)}</span>
    <span class="tool-name">${escapeHtml(tool.name)}</span>
    ${output}
    <span class="tool-path">${escapeHtml(tool.path)}</span>
  </div>`;
}

function renderResult(result) {
  const catalog = result.catalog;
  const groups = new Set(catalog.tools.map((tool) => tool.group));
  const warnings = (result.counts.WARN || 0);
  const fails = (result.counts.FAIL || 0);
  const outputs = catalog.tools.filter((tool) => tool.hasOutput).length;
  const reviewLabel = `${warnings} warn · ${fails} fail`;
  resultBody.innerHTML = `
    <div class="summary-strip">
      <div class="stat is-pass"><span class="stat-label">Tools generated</span><span class="stat-value">${catalog.toolCount}</span><span class="stat-note">one per operation</span></div>
      <div class="stat"><span class="stat-label">Resource groups</span><span class="stat-value">${groups.size}</span><span class="stat-note">${escapeHtml([...groups].join(", "))}</span></div>
      <div class="stat ${fails ? "is-fail" : warnings ? "is-warn" : "is-pass"}"><span class="stat-label">Review checks</span><span class="stat-value">${warnings + fails}</span><span class="stat-note">${reviewLabel}</span></div>
      <div class="stat"><span class="stat-label">Output schemas</span><span class="stat-value">${outputs}</span><span class="stat-note">of ${catalog.toolCount} tools</span></div>
    </div>
    <div class="note-banner" style="margin-bottom:12px">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 8h.01M11 12h1v5h1"/></svg>
      <span><strong>Published to connected screens.</strong> Base URL <code>${escapeHtml(catalog.base_url || "not declared")}</code>. Open Tool Explorer, Review Doctor, Protocol Console or Audit Trail to see the same catalog.</span>
    </div>
    <div class="tool-result-list" aria-label="Generated tools">
      ${catalog.tools.map(toolRow).join("") || '<div class="empty-state"><strong>No tools selected</strong><p>Loosen the filters or add an operation to the spec.</p></div>'}
    </div>`;
}

async function build({ publish = true } = {}) {
  if (!ready || busy) return;
  busy = true;
  buildBtn.disabled = true;
  buildBtn.setAttribute("aria-busy", "true");
  clearError();
  setSteps("active");
  reportChip.textContent = "Building…";
  currentOptions = readOptions();
  currentSpecText = editor.value;
  try {
    await new Promise((resolve) => window.setTimeout(resolve, 40));
    const result = await engine.forge(currentSpecText, currentOptions);
    if (!result.ok) {
      currentResult = null;
      exportBtn.disabled = true;
      setSteps("error");
      showError(result.error || "Unknown build error");
      reportChip.textContent = "Build failed";
      reportChip.className = "chip chip-danger";
      normalizedPre.textContent = "Build failed — fix the spec, then build again.";
      findingsCount.textContent = "0";
      findingsBody.innerHTML = `<div class="empty-state"><strong>Nothing to inspect</strong><p>Fix the error shown in the editor panel.</p></div>`;
      resultBody.innerHTML = `<div class="empty-state"><strong>Build failed</strong><p>The Python normalizer rejected this document. Read the message below the editor and try again.</p></div>`;
      return;
    }
    currentResult = result;
    const failed = result.counts.FAIL || 0;
    const warned = result.counts.WARN || 0;
    const total = result.findings.length;
    setSteps("done");
    renderResult(result);
    findingsBody.innerHTML = renderFindings(result.findings);
    findingsCount.textContent = String(total);
    normalizedPre.textContent = formatJson(result.normalized);
    reportChip.textContent = `${result.catalog.toolCount} tools · ${failed ? `${failed} fail` : warned ? `${warned} warn` : "clean"}`;
    reportChip.className = `chip ${failed ? "chip-danger" : warned ? "chip-warn" : "chip-read"}`;
    exportBtn.disabled = false;
    if (publish) {
      publishState({
        specText: currentSpecText,
        options: currentOptions,
        builtAt: new Date().toISOString(),
        catalog: result.catalog,
        findings: result.findings,
        counts: result.counts,
      });
    }
  } catch (error) {
    showError(error.message || String(error));
    setSteps("error");
    reportChip.textContent = "Build failed";
    reportChip.className = "chip chip-danger";
  } finally {
    busy = false;
    buildBtn.disabled = false;
    buildBtn.removeAttribute("aria-busy");
  }
}

async function boot() {
  setEngineStatus("loading", "Starting Python engine…");
  const [seedResponse, widgetsResponse] = await Promise.all([
    fetch(new URL("../tests/fixtures/seed_api.json", import.meta.url)),
    fetch(new URL("../examples/widgets.json", import.meta.url)),
  ]);
  seedSpecText = await seedResponse.text();
  widgetsSpecText = await widgetsResponse.text();
  const saved = readState();
  if (saved && typeof saved.specText === "string" && saved.specText.trim()) {
    editor.value = saved.specText;
    writeOptions(saved.options || {});
    if (saved.specText === seedSpecText) setPreset("seed");
    else if (saved.specText === widgetsSpecText) setPreset("widgets");
    else setPreset("");
  } else {
    editor.value = seedSpecText;
    setPreset("seed");
  }
  try {
    engine = await acquireEngine();
    const meta = await engine.init();
    ready = true;
    setEngineStatus("ready", `Engine ready · Python ${meta.python}`);
    const hadState = Boolean(saved && saved.specText);
    await build({ publish: !hadState });
  } catch (error) {
    setEngineStatus("error", "Engine unavailable");
    engineFailure(errorBox, escapeHtml(error.message || String(error)));
    resultBody.innerHTML = '<div class="empty-state"><strong>Engine offline</strong><p>The live build cannot run without Pyodide and network access.</p></div>';
  }
}

buildBtn.addEventListener("click", () => build({ publish: true }));
resetBtn.addEventListener("click", () => {
  editor.value = seedSpecText;
  writeOptions({});
  setPreset("seed");
  build({ publish: true });
});
presetButtons.forEach((button) => {
  button.addEventListener("click", () => {
    const preset = button.dataset.preset;
    editor.value = preset === "widgets" ? widgetsSpecText : seedSpecText;
    setPreset(preset);
    build({ publish: true });
  });
});
editor.addEventListener("input", () => setPreset(""));
editor.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
    event.preventDefault();
    build({ publish: true });
  }
});
exportBtn.addEventListener("click", () => {
  if (!currentResult) return;
  const blob = new Blob([formatJson(currentResult.catalog.tools)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "mcpforge-tools.json";
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
  toast("Exported the generated tools JSON");
});
copyNormalized.addEventListener("click", () => copyText(normalizedPre.textContent, copyNormalized));

boot();
