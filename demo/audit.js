import { acquireEngine, readState, subscribeState } from "./engine.js";
import { escapeHtml, initShell, setEngineStatus, toast } from "./ui.js";

initShell();

const verifyBtn = document.getElementById("verifyBtn");
const sampleBtn = document.getElementById("sampleBtn");
const tamperBtn = document.getElementById("tamperBtn");
const restoreBtn = document.getElementById("restoreBtn");
const resetBtn = document.getElementById("resetBtn");
const hmacToggle = document.getElementById("hmacToggle");
const verifyBox = document.getElementById("verifyBox");
const verifyIcon = document.getElementById("verifyIcon");
const verifyTitle = document.getElementById("verifyTitle");
const verifySummary = document.getElementById("verifySummary");
const verifyErrors = document.getElementById("verifyErrors");
const auditMeta = document.getElementById("auditMeta");
const chainList = document.getElementById("chainList");
const auditChip = document.getElementById("auditChip");

let engine;
let ready = false;
let busy = false;
let catalogTools = [];
let lastSnapshot = null;
let tamperedLine = null;

function shortHash(value, length = 14) {
  const text = String(value || "");
  if (text.length <= length) return text;
  return `${text.slice(0, length)}…`;
}

function sampleCandidates() {
  return [
    { name: "health_check", arguments: {} },
    { name: "list_users", arguments: { limit: 2 } },
    { name: "get_product", arguments: { product_id: "prd_0001" } },
    { name: "list_orders", arguments: { limit: 1 } },
  ];
}

function availableSampleCalls() {
  const names = new Set(catalogTools.map((tool) => tool.name));
  return sampleCandidates().filter((call) => names.has(call.name));
}

function setControls() {
  const locked = !ready || busy;
  [verifyBtn, sampleBtn, tamperBtn, restoreBtn, resetBtn, hmacToggle].forEach((node) => {
    node.disabled = locked;
  });
}

async function appendSampleCalls() {
  const calls = availableSampleCalls();
  for (const call of calls) {
    await engine.rpc("tools/call", { name: call.name, arguments: call.arguments });
  }
  return calls.length;
}

function renderVerifyBox(snapshot) {
  const entries = Array.isArray(snapshot.entries) ? snapshot.entries : [];
  const valid = Boolean(snapshot.valid);
  verifyBox.className = `verify-box ${valid ? "level-pass" : "level-fail"}`;
  verifyIcon.textContent = valid ? "✓" : "!";
  if (valid) {
    verifyTitle.textContent = entries.length
      ? `Chain intact — ${entries.length} entr${entries.length === 1 ? "y" : "ies"} verified`
      : "Chain intact — log is empty";
    verifySummary.textContent = entries.length
      ? "Every entry hash matches its contents and every prev link matches the previous hash."
      : "An empty log is trivially valid. Run sample traffic to append audited tool calls, then verify again.";
  } else {
    verifyTitle.textContent = "Tamper evidence detected";
    verifySummary.textContent = "At least one entry no longer matches the hash chain. Inspect the flagged row, then restore the saved baseline or reset the log.";
  }
  const errors = Array.isArray(snapshot.errors) ? snapshot.errors : [];
  verifyErrors.hidden = valid || errors.length === 0;
  verifyErrors.innerHTML = errors.slice(0, 8).map((message) => `<li>${escapeHtml(message)}</li>`).join("");
}

function renderMeta(snapshot) {
  const entries = Array.isArray(snapshot.entries) ? snapshot.entries : [];
  const chips = [
    `<span class="chip">${entries.length} entr${entries.length === 1 ? "y" : "ies"}</span>`,
    `<span class="chip chip-read">${escapeHtml(snapshot.algorithm || "sha256")}</span>`,
    `<span class="chip">${snapshot.hmac_enabled ? "HMAC key active" : "no HMAC key"}</span>`,
    `<span class="chip" title="${escapeHtml(snapshot.last_hash || "")}">last ${escapeHtml(shortHash(snapshot.last_hash, 12))}</span>`,
  ];
  if (snapshot.tampered) chips.unshift('<span class="chip chip-danger">tampered: true</span>');
  auditMeta.innerHTML = chips.join("");
  auditChip.textContent = `${entries.length} entries · ${snapshot.algorithm || "sha256"}`;
}

function renderEntries(snapshot) {
  const entries = Array.isArray(snapshot.entries) ? snapshot.entries : [];
  const badLines = new Set();
  (snapshot.errors || []).forEach((message) => {
    const match = /^line\s+(\d+):/i.exec(String(message));
    if (match) badLines.add(Number(match[1]));
  });
  if (tamperedLine) badLines.add(tamperedLine);
  if (!entries.length) {
    chainList.innerHTML = '<div class="empty-state"><strong>No audited calls yet</strong><p>Run sample traffic to append <code>tools/call</code> entries. The current catalog has no known demo-seed tools to call.</p></div>';
    return;
  }
  chainList.innerHTML = entries
    .map((entry) => {
      const bad = badLines.has(entry._line);
      const seqLabel = typeof entry.seq === "number" ? `#${entry.seq + 1}` : `#${entry._line}`;
      const ok = entry.ok === true;
      const statusChip = entry.parse_error
        ? '<span class="chip chip-danger">parse error</span>'
        : `<span class="chip ${ok ? "chip-read" : "chip-danger"}">${ok ? "ok" : "error"}</span>`;
      const toolName = entry.tool || (entry.parse_error ? "unparseable entry" : "unknown tool");
      const errorRow = entry.error
        ? `<div class="hash-row"><span class="label">error</span><span class="hash" title="${escapeHtml(entry.error)}">${escapeHtml(entry.error)}</span></div>`
        : "";
      const parseRow = entry.parse_error
        ? `<div class="hash-row"><span class="label">raw</span><span class="hash" title="${escapeHtml(entry.parse_error)}">${escapeHtml(entry.parse_error)}</span></div>`
        : "";
      const duration = typeof entry.duration_ms === "number" ? `${entry.duration_ms} ms` : "–";
      return `<div class="chain-entry ${bad ? "is-bad" : ""}" data-line="${entry._line}">
        <div class="chain-node" aria-label="Entry ${escapeHtml(seqLabel)}">${escapeHtml(seqLabel)}</div>
        <div class="chain-card">
          <div class="chain-top">
            ${statusChip}
            <strong>${escapeHtml(toolName)}</strong>
            <span class="chip">${escapeHtml(entry.event || "tools/call")}</span>
            <span class="chip">${escapeHtml(duration)}</span>
            <span class="time">${escapeHtml(entry.ts || `line ${entry._line}`)}</span>
          </div>
          <div class="chain-body">
            <div class="hash-row"><span class="label">seq</span><span class="hash">${escapeHtml(entry.seq ?? "–")} · line ${escapeHtml(entry._line)}${bad ? " · flagged by verifier" : ""}</span></div>
            <div class="hash-row"><span class="label">args</span><span class="hash" title="${escapeHtml(entry.arguments_sha256 || "")}">sha256:${escapeHtml(entry.arguments_sha256 || "–")}</span></div>
            <div class="hash-row"><span class="label">prev</span><span class="hash" title="${escapeHtml(entry.prev || "")}">${escapeHtml(entry.prev || "–")}</span></div>
            <div class="hash-row"><span class="label">hash</span><span class="hash" title="${escapeHtml(entry.hash || "")}">${escapeHtml(entry.hash || "–")}</span></div>
            ${errorRow}${parseRow}
          </div>
        </div>
      </div>`;
    })
    .join("");
}

function renderSnapshot(snapshot, hint = {}) {
  lastSnapshot = snapshot;
  if (typeof hint.tamperedLine === "number") tamperedLine = hint.tamperedLine;
  if (typeof snapshot.hmac_enabled === "boolean") hmacToggle.checked = snapshot.hmac_enabled;
  if (typeof snapshot.tampered === "boolean" && !snapshot.tampered && hint.keepTamperLine !== true) {
    if (!(snapshot.errors || []).some((message) => /^line\s+\d+:/i.test(String(message)))) tamperedLine = null;
  }
  renderVerifyBox(snapshot);
  renderMeta(snapshot);
  renderEntries(snapshot);
}

async function withBusy(action) {
  if (busy || !ready) return;
  busy = true;
  setControls();
  try {
    await action();
  } catch (error) {
    toast(error.message || String(error));
  } finally {
    busy = false;
    setControls();
  }
}

verifyBtn.addEventListener("click", () => {
  withBusy(async () => {
    const snapshot = await engine.auditSnapshot(true);
    renderSnapshot(snapshot);
    toast(snapshot.valid ? "Chain verified — every link and hash matches." : "Tampering detected — chain verification failed.");
  });
});

sampleBtn.addEventListener("click", () => {
  withBusy(async () => {
    if (lastSnapshot && lastSnapshot.tampered) {
      await engine.auditRestore();
      tamperedLine = null;
    }
    const count = await appendSampleCalls();
    const snapshot = await engine.auditSnapshot(true);
    renderSnapshot(snapshot);
    if (!count) {
      toast("The current catalog has no demo-seed tools. Rebuild from the Seed Supply spec to add sample calls.");
    } else {
      toast(`Appended ${count} tools/call entr${count === 1 ? "y" : "ies"} to the chain.`);
    }
  });
});

tamperBtn.addEventListener("click", () => {
  withBusy(async () => {
    const snapshot = await engine.auditTamper();
    if (!snapshot.ok) {
      toast(snapshot.error || "Nothing to tamper with yet.");
      return;
    }
    renderSnapshot(snapshot, { tamperedLine: snapshot.tampered_line });
    toast("Middle entry altered — the verifier now flags the broken chain.");
  });
});

restoreBtn.addEventListener("click", () => {
  withBusy(async () => {
    const snapshot = await engine.auditRestore();
    tamperedLine = null;
    renderSnapshot(snapshot);
    toast("Original chain restored — verification passes again.");
  });
});

resetBtn.addEventListener("click", () => {
  withBusy(async () => {
    const snapshot = await engine.auditReset(hmacToggle.checked);
    tamperedLine = null;
    renderSnapshot(snapshot);
    toast("Audit log reset — the chain is empty.");
  });
});

hmacToggle.addEventListener("change", () => {
  withBusy(async () => {
    await engine.auditReset(hmacToggle.checked);
    tamperedLine = null;
    const count = await appendSampleCalls();
    const snapshot = await engine.auditSnapshot(true);
    renderSnapshot(snapshot);
    toast(
      hmacToggle.checked
        ? `HMAC-SHA256 log enabled with the demo key. Re-ran ${count} sample calls.`
        : `Plain SHA-256 log restored. Re-ran ${count} sample calls.`,
    );
  });
});

async function boot() {
  setEngineStatus("loading", "Starting Python engine…");
  try {
    const saved = readState();
    engine = await acquireEngine();
    const meta = await engine.init();
    setEngineStatus("ready", `Engine ready · Python ${meta.python}`);
    const spec = saved && saved.specText ? saved.specText : engine.defaultSpec();
    const result = await engine.forge(spec, (saved && saved.options) || {});
    if (!result.ok) throw new Error(result.error || "Could not build the demo catalog");
    catalogTools = result.catalog.tools;
    ready = true;
    setControls();
    let snapshot = await engine.auditSnapshot(true);
    if (snapshot.entries.length === 0) {
      const count = await appendSampleCalls();
      if (count) snapshot = await engine.auditSnapshot(true);
    }
    renderSnapshot(snapshot);
  } catch (error) {
    setEngineStatus("error", "Engine unavailable");
    auditChip.textContent = "Engine offline";
    verifyBox.className = "verify-box level-fail";
    verifyIcon.textContent = "!";
    verifyTitle.textContent = "Could not start the audit demo";
    verifySummary.textContent = error.message || String(error);
    verifyErrors.hidden = true;
    chainList.innerHTML = '<div class="empty-state"><strong>Engine offline</strong><p>Reload with network access to cdn.jsdelivr.net so Pyodide can start.</p></div>';
  }
}

subscribeState((payload) => {
  if (!payload || typeof payload.specText !== "string" || !ready) return;
  withBusy(async () => {
    const result = await engine.forge(payload.specText, payload.options || {});
    if (result.ok) {
      catalogTools = result.catalog.tools;
      const snapshot = await engine.auditSnapshot(true);
      renderSnapshot(snapshot);
      toast("Catalog updated — existing audit entries were preserved.");
    }
  });
});

boot();
