import { initI18n, setLang, getLang } from "../assets/js/i18n.js";
import { DEMO_AR } from "../assets/i18n/ar-demo.js";

let demoI18nReady = false;

export function initDemoI18n(container) {
  if (!demoI18nReady) {
    initI18n(DEMO_AR, { defaultLang: "en" });
    demoI18nReady = true;
    document.addEventListener("mcpforge:langchange", syncDemoLangButtons);
  }
  const host = container || document.querySelector(".topbar-actions") || document.querySelector(".pages-hero > div");
  if (!host || host.querySelector(".demo-lang-toggle")) return;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "btn btn-sm demo-lang-toggle";
  button.dataset.i18nSkip = "";
  host.prepend(button);
  button.addEventListener("click", () => setLang(getLang() === "ar" ? "en" : "ar"));
  syncDemoLangButtons();
}

function syncDemoLangButtons() {
  document.querySelectorAll(".demo-lang-toggle").forEach((button) => {
    const arabic = getLang() === "ar";
    button.textContent = arabic ? "English" : "العربية";
    button.setAttribute("aria-label", arabic ? "التبديل إلى الإنجليزية" : "Switch to Arabic");
  });
}

export function setEngineStatus(state, text) {
  const pill = document.getElementById("engineStatus");
  if (!pill) return;
  pill.classList.remove("is-loading", "is-ready", "is-error");
  if (state) pill.classList.add(`is-${state}`);
  const label = pill.querySelector("[data-engine-label]");
  if (label) label.textContent = text;
  else pill.textContent = text;
}

export function toast(message, timeout = 2600) {
  document.querySelectorAll(".toast").forEach((node) => node.remove());
  const node = document.createElement("div");
  node.className = "toast";
  node.setAttribute("role", "status");
  node.textContent = message;
  document.body.appendChild(node);
  window.setTimeout(() => node.remove(), timeout);
}

export function initShell() {
  initDemoI18n();
  const shell = document.getElementById("appShell");
  const toggle = document.getElementById("menuToggle");
  const sidebar = document.getElementById("appSidebar");
  if (!shell) return;
  const close = () => shell.classList.remove("nav-open");
  const open = () => shell.classList.add("nav-open");
  if (toggle) {
    toggle.addEventListener("click", () => {
      if (shell.classList.contains("nav-open")) close();
      else open();
      toggle.setAttribute("aria-expanded", String(shell.classList.contains("nav-open")));
    });
  }
  document.querySelectorAll("[data-nav-close]").forEach((node) => node.addEventListener("click", close));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      close();
      if (toggle) toggle.setAttribute("aria-expanded", "false");
    }
  });
  document.querySelectorAll(".side-link[data-page]").forEach((link) => {
    link.addEventListener("click", (event) => {
      if (window.parent && window.parent !== window) {
        try {
          const navigate = window.parent.McpForgeDemo && window.parent.McpForgeDemo.navigate;
          if (typeof navigate === "function") {
            event.preventDefault();
            close();
            navigate(link.dataset.page);
            return;
          }
        } catch (error) {
          // Cross-origin or unavailable parent: use the normal link.
        }
      }
    });
  });
}

export function wireTabs(container, onChange) {
  if (!container) return { select: () => {} };
  const tabs = Array.from(container.querySelectorAll('[role="tab"]'));
  const panels = tabs.map((tab) => document.getElementById(tab.getAttribute("aria-controls")));
  const select = (value, focus = false) => {
    let selectedIndex = tabs.findIndex((tab) => tab.dataset.tab === value);
    if (selectedIndex < 0) selectedIndex = 0;
    tabs.forEach((tab, index) => {
      const active = index === selectedIndex;
      tab.setAttribute("aria-selected", String(active));
      tab.tabIndex = active ? 0 : -1;
      const panel = panels[index];
      if (panel) panel.hidden = !active;
    });
    if (focus) tabs[selectedIndex].focus();
    if (onChange) onChange(tabs[selectedIndex].dataset.tab);
  };
  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => select(tab.dataset.tab));
    tab.addEventListener("keydown", (event) => {
      let next = null;
      if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
      if (event.key === "ArrowLeft") next = (index - 1 + tabs.length) % tabs.length;
      if (event.key === "Home") next = 0;
      if (event.key === "End") next = tabs.length - 1;
      if (next !== null) {
        event.preventDefault();
        select(tabs[next].dataset.tab, true);
      }
    });
  });
  return { select };
}

export function engineFailure(target, message) {
  if (!target) return;
  target.innerHTML = `
    <div class="empty-state">
      <div class="scenario-icon" aria-hidden="true">!</div>
      <strong>Could not start the in-browser engine</strong>
      <p>${message}</p>
      <p>Open this page over HTTP(S) with network access to cdn.jsdelivr.net, then reload. The full Python CLI remains available locally.</p>
    </div>`;
}

export function renderFindings(findings) {
  if (!findings || findings.length === 0) {
    return '<div class="empty-state"><strong>No findings</strong><p>Run the checker to inspect this catalog.</p></div>';
  }
  return findings
    .map((finding) => {
      const level = String(finding.level || "INFO").toUpperCase();
      const cls = `level-${level.toLowerCase()}`;
      return `<div class="finding ${cls}">
        <span class="level-badge">${level}</span>
        <div class="finding-body">
          <div class="finding-code">${escapeHtml(finding.code)}${finding.target ? `<span class="finding-target">${escapeHtml(finding.target)}</span>` : ""}</div>
          <p>${escapeHtml(finding.message)}</p>
        </div>
      </div>`;
    })
    .join("");
}

export function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function sampleFromSchema(schema, root = schema, depth = 0) {
  if (!schema || typeof schema !== "object" || depth > 8) return null;
  if (schema.$ref) {
    const path = schema.$ref.replace(/^#\//, "").split("/");
    let node = root;
    for (const part of path) node = node && node[part];
    return sampleFromSchema(node, root, depth + 1);
  }
  if ("default" in schema) return schema.default;
  if (Array.isArray(schema.enum) && schema.enum.length) return schema.enum[0];
  if (schema.type === "object") {
    const out = {};
    const required = Array.isArray(schema.required) ? schema.required : [];
    for (const key of required) {
      out[key] = sampleFromSchema(schema.properties?.[key], root, depth + 1);
    }
    return out;
  }
  if (schema.type === "array") {
    return [sampleFromSchema(schema.items, root, depth + 1)];
  }
  if (schema.type === "integer" || schema.type === "number") {
    return typeof schema.minimum === "number" ? schema.minimum : 1;
  }
  if (schema.type === "boolean") return true;
  if (schema.format === "email") return "demo@example.test";
  const pattern = String(schema.pattern || "");
  if (pattern.includes("usr_")) return "usr_0001";
  if (pattern.includes("prd_")) return "prd_0001";
  if (pattern.includes("ord_")) return "ord_0001";
  if (pattern.includes("@")) return "demo@example.test";
  return "sample";
}

export function generateArgs(tool) {
  const schema = tool.inputSchema || {};
  const out = {};
  const required = Array.isArray(schema.required) ? schema.required : [];
  for (const key of required) {
    out[key] = sampleFromSchema(schema.properties?.[key], schema);
  }
  return out;
}
