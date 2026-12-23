const PYODIDE_VERSION = "314.0.8";
const PYODIDE_INDEX = `https://cdn.jsdelivr.net/pyodide/v${PYODIDE_VERSION}/full/`;
const REPO_ROOT = new URL("../", import.meta.url);
const PACKAGE_FILES = [
  "__init__.py",
  "audit.py",
  "cli.py",
  "doctor.py",
  "errors.py",
  "http_server.py",
  "protocol.py",
  "schema.py",
  "spec.py",
  "stdio_server.py",
  "tools.py",
  "upstream.py",
];

async function fetchText(url) {
  const response = await fetch(url);
  if (!response.ok) {
    throw new Error(`Could not load ${url} (HTTP ${response.status})`);
  }
  return response.text();
}

function parseJson(text, label) {
  try {
    return JSON.parse(text);
  } catch (error) {
    throw new Error(`${label} returned invalid JSON: ${error.message}`);
  }
}

export class DemoEngine {
  constructor() {
    this.ready = null;
    this.pyodide = null;
    this.bridge = null;
    this.meta = null;
    this.defaultSpecText = "";
    this._id = 0;
    this.bootAttempts = 0;
  }

  init() {
    if (!this.ready) {
      this.ready = this.boot().catch((error) => {
        this.ready = null;
        throw error;
      });
    }
    return this.ready;
  }

  async boot() {
    this.bootAttempts += 1;
    const pyodideUrl = `${PYODIDE_INDEX}pyodide.mjs${this.bootAttempts > 1 ? `?attempt=${this.bootAttempts}` : ""}`;
    const [pyodideModule, bridgeSource, specText, seedText, ...sources] = await Promise.all([
      import(pyodideUrl),
      fetchText(new URL("demo/bridge.py", REPO_ROOT)),
      fetchText(new URL("tests/fixtures/seed_api.json", REPO_ROOT)),
      fetchText(new URL("tests/fixtures/seed_data.json", REPO_ROOT)),
      ...PACKAGE_FILES.map((name) => fetchText(new URL(`mcpforge/${name}`, REPO_ROOT))),
    ]);
    const pyodide = await pyodideModule.loadPyodide({ indexURL: PYODIDE_INDEX });
    let yamlAvailable = false;
    try {
      await pyodide.loadPackage("pyyaml");
      yamlAvailable = true;
    } catch (error) {
      console.warn("PyYAML was not available in Pyodide; JSON specs still work.", error);
    }
    pyodide.FS.mkdirTree("/home/pyodide/mcpforge");
    PACKAGE_FILES.forEach((name, index) => {
      pyodide.FS.writeFile(`/home/pyodide/mcpforge/${name}`, sources[index]);
    });
    pyodide.FS.writeFile("/home/pyodide/demo_bridge.py", bridgeSource);
    pyodide.runPython("import sys; sys.path.insert(0, '/home/pyodide')");
    this.pyodide = pyodide;
    this.bridge = pyodide.pyimport("demo_bridge");
    const version = pyodide.runPython("import mcpforge; mcpforge.__version__");
    parseJson(this.bridge.api_set_seed(seedText), "seed bootstrap");
    this.meta = {
      python: pyodide.runPython("import sys; sys.version.split()[0]"),
      pyodide: PYODIDE_VERSION,
      mcpforge: version,
      pyyaml: yamlAvailable,
    };
    this.defaultSpecText = specText;
    return this.meta;
  }

  defaultSpec() {
    return this.defaultSpecText;
  }

  async forge(specText, options = {}) {
    await this.init();
    return parseJson(this.bridge.api_forge(String(specText), JSON.stringify(options || {})), "forge");
  }

  async dispatch(request) {
    await this.init();
    return parseJson(this.bridge.api_dispatch(JSON.stringify(request)), "dispatch");
  }

  async rpc(method, params = {}, options = {}) {
    const id = options.id ?? ++this._id;
    const message = {
      jsonrpc: "2.0",
      id,
      method,
      params: { ...params },
    };
    if (options.meta !== false) {
      message.params._meta = {
        "io.modelcontextprotocol/protocolVersion": options.protocolVersion || "2026-07-28",
        "io.modelcontextprotocol/clientInfo": { name: "mcpforge-preview", version: "1.0.0" },
      };
    }
    return this.dispatch(message);
  }

  async resetSeed() {
    await this.init();
    return parseJson(this.bridge.api_reset_seed(), "resetSeed");
  }

  async auditSnapshot(useKey = true) {
    await this.init();
    return parseJson(this.bridge.api_audit_snapshot(JSON.stringify(Boolean(useKey))), "auditSnapshot");
  }

  async auditTamper() {
    await this.init();
    return parseJson(this.bridge.api_audit_tamper(), "auditTamper");
  }

  async auditRestore() {
    await this.init();
    return parseJson(this.bridge.api_audit_restore(), "auditRestore");
  }

  async auditReset(useHmac = false) {
    await this.init();
    return parseJson(this.bridge.api_audit_reset(JSON.stringify(Boolean(useHmac))), "auditReset");
  }
}

let singleton = null;

export function getEngine() {
  if (!singleton) {
    singleton = new DemoEngine();
  }
  return singleton;
}

export async function acquireEngine() {
  if (window.parent && window.parent !== window) {
    try {
      const shared = window.parent.McpForgeDemo;
      if (shared && typeof shared.getEngine === "function") {
        return await shared.getEngine();
      }
    } catch (error) {
      console.warn("Shared preview engine unavailable; booting page-local engine.", error);
    }
  }
  if (!window.McpForgeDemo) {
    window.McpForgeDemo = { getEngine, version: "1.0.0" };
  }
  return getEngine();
}

export async function copyText(text, button) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (error) {
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
  if (button) {
    const previous = button.dataset.label || button.textContent;
    button.dataset.label = previous;
    button.textContent = "Copied";
    window.setTimeout(() => {
      button.textContent = previous;
    }, 1300);
  }
}

export function el(tag, attributes = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes)) {
    if (key === "class") {
      node.className = value;
    } else if (key === "text") {
      node.textContent = value;
    } else if (key === "html") {
      node.innerHTML = value;
    } else if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (value === true) {
      node.setAttribute(key, "");
    } else if (value !== false && value !== null && value !== undefined) {
      node.setAttribute(key, String(value));
    }
  }
  for (const child of Array.isArray(children) ? children : [children]) {
    if (child === null || child === undefined) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function formatJson(value) {
  return JSON.stringify(value, null, 2);
}

export function levelClass(level) {
  const normalized = String(level || "").toLowerCase();
  if (normalized === "pass") return "pass";
  if (normalized === "warn") return "warn";
  if (normalized === "fail") return "fail";
  if (normalized === "skip") return "skip";
  return "info";
}

export const STATE_KEY = "mcpforge.live.catalog.v1";
export const CHANNEL_NAME = "mcpforge-live-state";

export function publishState(payload) {
  try {
    localStorage.setItem(STATE_KEY, JSON.stringify(payload));
  } catch (error) {
    console.warn("Could not persist demo state", error);
  }
  try {
    if ("BroadcastChannel" in window) {
      const channel = new BroadcastChannel(CHANNEL_NAME);
      channel.postMessage(payload);
      channel.close();
    }
  } catch (error) {
    console.warn("Could not broadcast demo state", error);
  }
}

export function readState() {
  try {
    const raw = localStorage.getItem(STATE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch (error) {
    return null;
  }
}

export function subscribeState(handler) {
  if (!("BroadcastChannel" in window)) return () => {};
  const channel = new BroadcastChannel(CHANNEL_NAME);
  channel.addEventListener("message", (event) => handler(event.data));
  window.addEventListener("beforeunload", () => channel.close());
  return () => channel.close();
}
