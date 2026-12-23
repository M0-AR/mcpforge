/* Small DOM translator for the English/Arabic mcpforge showcase.
   English is the source language kept in the HTML and JS. Arabic is applied
   from per-page dictionaries keyed by normalized English text. */

const AUTO_BLOCKS = "p, li, h1, h2, h3, h4, h5, h6, summary, dt, dd, figcaption, caption, th, td, blockquote";
const SKIP_TAGS = new Set(["SCRIPT", "STYLE", "PRE", "CODE", "TEXTAREA", "NOSCRIPT", "SVG"]);
const ATTRS = ["alt", "aria-label", "title", "placeholder"];

let dictionary = { texts: {}, htmls: {}, attrs: {} };
let lang = "en";
let applying = false;
let observer = null;
let scheduled = false;
let channel = null;
const missing = new Set();
const blockStore = new WeakMap();
const htmlElStore = new WeakMap();
const textStore = new WeakMap();
const attrStore = new WeakMap();

function norm(value) {
  return String(value ?? "").replace(/\s+/g, " ").trim();
}

function hasLatin(value) {
  return /[A-Za-z]/.test(value);
}

function skipped(element) {
  if (!element) return true;
  return Boolean(element.closest("[data-i18n-skip]")) || SKIP_TAGS.has(element.tagName);
}

function attrSkipped(element) {
  if (!element) return true;
  if (Boolean(element.closest("[data-i18n-skip]"))) return true;
  return element.tagName === "SCRIPT" || element.tagName === "STYLE" || element.tagName === "NOSCRIPT";
}

function inTranslatedBlock(element) {
  return Boolean(element?.closest(".i18n-block"));
}

function lookupText(key) {
  return dictionary.texts[key] ?? dictionary.blocks?.[key];
}

function lookupPattern(key) {
  if (!key || !dictionary.patterns) return undefined;
  for (const [source, target] of dictionary.patterns) {
    try {
      const pattern = new RegExp(source);
      if (pattern.test(key)) return key.replace(pattern, target);
    } catch (error) { /* ignore malformed optional pattern */ }
  }
  return undefined;
}

function lookupHtml(key) {
  return dictionary.htmls?.[key] ?? dictionary.blocks?.[key] ?? dictionary.texts?.[key];
}

function translateAttrValue(value) {
  const key = norm(value);
  if (!key) return value;
  const target = dictionary.attrs?.[key] ?? dictionary.texts?.[key] ?? lookupPattern(key);
  if (target === undefined) {
    if (lang === "ar" && hasLatin(key)) missing.add(`attr: ${key}`);
    return value;
  }
  return String(value).replace(String(value).trim(), target);
}

function applyAttrs(element) {
  if (!element || attrSkipped(element)) return;
  let stored = attrStore.get(element);
  const source = stored?.en ?? {};
  const applied = stored?.ar ?? {};
  for (const attr of ATTRS) {
    if (!element.hasAttribute(attr)) continue;
    if (lang === "ar") {
      if (source[attr] === undefined) source[attr] = element.getAttribute(attr);
      const key = norm(source[attr]);
      const target = dictionary.attrs?.[key] ?? dictionary.texts?.[key] ?? lookupPattern(key);
      if (target !== undefined) {
        const next = source[attr].replace(source[attr].trim(), target);
        applied[attr] = next;
        if (element.getAttribute(attr) !== next) element.setAttribute(attr, next);
      } else if (hasLatin(key)) {
        missing.add(`attr: ${key}`);
      }
    } else if (source[attr] !== undefined) {
      if (element.getAttribute(attr) !== source[attr]) element.setAttribute(attr, source[attr]);
    }
  }
  if (lang === "ar") attrStore.set(element, { en: source, ar: applied });
}

function applyHtmlElement(element) {
  const htmlKey = element.getAttribute("data-i18n-html");
  const textKey = element.getAttribute("data-i18n");
  if (!htmlKey && !textKey) return;
  if (skipped(element)) return;
  let store = htmlElStore.get(element);
  if (lang === "ar") {
    if (!store) {
      store = { en: element.innerHTML };
      htmlElStore.set(element, store);
    }
    const sourceKey = htmlKey || textKey;
    const target = htmlKey ? lookupHtml(sourceKey) : (lookupText(sourceKey) ?? dictionary.htmls?.[sourceKey]);
    if (target === undefined) {
      missing.add(`html: ${sourceKey}`);
      return;
    }
    if (element.innerHTML !== target) element.innerHTML = target;
    store.ar = target;
  } else if (store) {
    if (element.innerHTML !== store.en) element.innerHTML = store.en;
  }
}

function applyBlock(element) {
  if (element.hasAttribute("data-i18n") || element.hasAttribute("data-i18n-html")) return;
  if (skipped(element)) return;
  if (element.querySelector(AUTO_BLOCKS)) return;
  if (element.closest(".i18n-block")) return;
  let store = blockStore.get(element);
  if (lang === "ar") {
    if (!store) {
      store = { enHtml: element.innerHTML, text: element.textContent };
      blockStore.set(element, store);
    } else if (element.innerHTML !== store.arHtml && norm(element.textContent) !== norm(store.text)) {
      store.enHtml = element.innerHTML;
      store.text = element.textContent;
    }
    const key = norm(store.text);
    if (!key) return;
    const target = dictionary.blocks?.[key];
    if (target === undefined) return;
    if (element.innerHTML !== target) element.innerHTML = target;
    element.classList.add("i18n-block");
    store.arHtml = target;
  } else if (store) {
    if (element.innerHTML !== store.enHtml) element.innerHTML = store.enHtml;
    element.classList.remove("i18n-block");
  }
}

function applyTextNode(node) {
  const parent = node.parentElement;
  if (!parent || skipped(parent) || inTranslatedBlock(parent)) return;
  const raw = node.nodeValue;
  if (!raw || !raw.trim()) return;
  const store = textStore.get(node);
  if (lang === "ar") {
    if (store && raw === store.ar) return;
    let source = store?.en;
    if (source === undefined || (raw !== store?.ar && raw !== source)) source = raw;
    const key = norm(source);
    const target = lookupText(key) ?? lookupPattern(key);
    if (target === undefined) {
      if (hasLatin(key) && !/^[\s\d.,:;!?%+×→←·/()\-–—]+$/.test(key)) missing.add(`text: ${key}`);
      textStore.set(node, { en: source, ar: raw });
      return;
    }
    const next = source.replace(source.trim(), target);
    if (raw !== next) node.nodeValue = next;
    textStore.set(node, { en: source, ar: next });
  } else if (store) {
    if (node.nodeValue !== store.en) node.nodeValue = store.en;
  }
}

function walk(root) {
  if (!root) return;
  if (root.nodeType === Node.TEXT_NODE) {
    applyTextNode(root);
    return;
  }
  if (root.nodeType !== Node.ELEMENT_NODE && root.nodeType !== Node.DOCUMENT_NODE) return;
  if (root.nodeType === Node.ELEMENT_NODE && skipped(root)) return;
  const rootEl = root.nodeType === Node.ELEMENT_NODE ? root : null;
  if (rootEl) {
    applyAttrs(rootEl);
    applyHtmlElement(rootEl);
    applyBlock(rootEl);
  }
  const blocks = root.querySelectorAll ? Array.from(root.querySelectorAll(AUTO_BLOCKS)) : [];
  for (const el of blocks) {
    applyAttrs(el);
    applyHtmlElement(el);
    applyBlock(el);
  }
  const htmlEls = root.querySelectorAll ? root.querySelectorAll("[data-i18n], [data-i18n-html]") : [];
  for (const el of htmlEls) {
    applyAttrs(el);
    applyHtmlElement(el);
  }
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let node = walker.nextNode();
  const nodes = [];
  while (node) { nodes.push(node); node = walker.nextNode(); }
  for (const textNode of nodes) applyTextNode(textNode);
  const all = root.querySelectorAll ? root.querySelectorAll("*") : [];
  for (const el of all) applyAttrs(el);
}

export function applyI18n(root = document) {
  if (!root) return;
  applying = true;
  try {
    walk(root);
  } finally {
    applying = false;
  }
}

function scheduleApply() {
  if (scheduled || applying || lang !== "ar") return;
  scheduled = true;
  window.requestAnimationFrame(() => {
    scheduled = false;
    applyI18n(document);
  });
}

export function t(text, vars) {
  let out = lang === "ar" ? (lookupText(norm(text)) ?? text) : text;
  if (vars) {
    for (const [key, value] of Object.entries(vars)) out = out.replaceAll(`{${key}}`, String(value));
  }
  return out;
}

export function tHtml(html, vars) {
  let out = lang === "ar" ? (lookupHtml(norm(html.replace(/<[^>]*>/g, ""))) ?? html) : html;
  if (vars) {
    for (const [key, value] of Object.entries(vars)) out = out.replaceAll(`{${key}}`, String(value));
  }
  return out;
}

export function getLang() { return lang; }
export function isRtl() { return lang === "ar"; }
export function getMissingTranslations() { return Array.from(missing).sort(); }
export function clearMissingTranslations() { missing.clear(); }

export function setLang(next, { persist = true, broadcast = true, silent = false } = {}) {
  const target = next === "ar" ? "ar" : "en";
  lang = target;
  const root = document.documentElement;
  root.lang = target;
  root.dir = target === "ar" ? "rtl" : "ltr";
  if (persist) {
    try { localStorage.setItem("mcpforge.lang", target); } catch (error) { /* storage may be blocked */ }
  }
  if (!silent) applyI18n(document);
  if (broadcast) {
    try { channel?.postMessage({ lang: target }); } catch (error) { /* closed */ }
  }
  document.dispatchEvent(new CustomEvent("mcpforge:langchange", { detail: { lang: target } }));
}

export function initI18n(nextDictionary, options = {}) {
  dictionary = {
    texts: nextDictionary.texts ?? {},
    htmls: nextDictionary.htmls ?? {},
    blocks: nextDictionary.blocks ?? {},
    attrs: nextDictionary.attrs ?? {},
    patterns: nextDictionary.patterns ?? [],
  };
  const params = new URLSearchParams(window.location.search);
  const fromQuery = params.get("lang");
  let stored = null;
  try { stored = localStorage.getItem("mcpforge.lang"); } catch (error) { stored = null; }
  const initial = fromQuery || stored || options.defaultLang || "en";
  setLang(initial, { persist: Boolean(fromQuery) || Boolean(stored), broadcast: false, silent: true });
  applyI18n(document);
  if (window.BroadcastChannel) {
    try {
      channel = new BroadcastChannel("mcpforge-lang");
      channel.addEventListener("message", (event) => {
        if (event.data?.lang && event.data.lang !== lang) setLang(event.data.lang, { persist: true, broadcast: false });
      });
    } catch (error) { channel = null; }
  }
  window.addEventListener("storage", (event) => {
    if (event.key === "mcpforge.lang" && event.newValue && event.newValue !== lang) {
      setLang(event.newValue, { persist: false, broadcast: false });
    }
  });
  if (!observer && document.body) {
    observer = new MutationObserver(() => scheduleApply());
    observer.observe(document.body, { childList: true, subtree: true, characterData: true });
  }
  window.McpForgeI18n = {
    apply: applyI18n,
    setLang,
    getLang,
    t,
    getMissing: getMissingTranslations,
    clearMissing: clearMissingTranslations,
  };
  return window.McpForgeI18n;
}

export function normalizeKey(value) { return norm(value); }
