import { copyText, getEngine } from "../../demo/engine.js";
import { initI18n, applyI18n, setLang, getLang, t, isRtl } from "./i18n.js";
import { SHOWCASE_AR } from "../i18n/ar-showcase.js";
import { GAME_RULES, GAME_MISSIONS } from "./game-data.js";
import { QUIZ_LEVELS, QUIZ_QUESTIONS } from "./quiz-data.js";

initI18n(SHOWCASE_AR, { defaultLang: "en" });

const reducedMotionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
const prefersReducedMotion = () => reducedMotionQuery.matches;
const lang = () => getLang();
const pick = (value) => (value && typeof value === "object" && !Array.isArray(value) ? value[lang()] ?? value.en : value);

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function safeStorageGet(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch (error) {
    return fallback;
  }
}

function safeStorageSet(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch (error) {
    /* storage can be unavailable in private modes; the session still works */
  }
}

let threeModulePromise = null;
function loadThreeScenes() {
  if (!threeModulePromise) {
    threeModulePromise = import("./three-scenes.js").catch((error) => {
      threeModulePromise = null;
      throw error;
    });
  }
  return threeModulePromise;
}

/* --------------------------------------------------------------------------
   Header, language switch, hero pause, copy buttons, footer
-------------------------------------------------------------------------- */
const siteHeader = document.querySelector(".site-header");
function updateHeaderOnScroll() {
  siteHeader?.classList.toggle("is-scrolled", window.scrollY > 8);
}
window.addEventListener("scroll", updateHeaderOnScroll, { passive: true });
updateHeaderOnScroll();

const langButtons = [document.getElementById("langEn"), document.getElementById("langAr")];
function syncLangButtons() {
  const current = lang();
  langButtons.forEach((button) => {
    if (!button) return;
    button.setAttribute("aria-pressed", String(button.dataset.lang === current));
  });
}
langButtons.forEach((button) => {
  button?.addEventListener("click", () => {
    if (button.dataset.lang === getLang()) return;
    setLang(button.dataset.lang);
  });
});
syncLangButtons();

const heroVisual = document.getElementById("heroVisual");
const heroPause = document.getElementById("heroPause");
let heroPlaying = !prefersReducedMotion();
function renderHeroPause() {
  if (!heroVisual || !heroPause) return;
  heroVisual.classList.toggle("is-paused", !heroPlaying);
  heroPause.setAttribute("aria-pressed", String(heroPlaying));
  heroPause.textContent = heroPlaying
    ? (lang() === "ar" ? "إيقاف الحركة" : "Pause animation")
    : (lang() === "ar" ? "تشغيل الحركة" : "Play animation");
}
heroPause?.addEventListener("click", () => {
  heroPlaying = !heroPlaying;
  renderHeroPause();
});
renderHeroPause();

const heroTools = Array.from(document.querySelectorAll("#heroVisual .mini-tool:not(.mini-tool-more)"));
let featuredHeroTool = 0;
function featureHeroTool(index) {
  if (!heroTools.length) return;
  featuredHeroTool = ((index % heroTools.length) + heroTools.length) % heroTools.length;
  heroTools.forEach((tool, i) => tool.classList.toggle("is-featured", i === featuredHeroTool));
}
function cycleHeroTool() {
  featureHeroTool(featuredHeroTool + 1);
}
if (heroVisual) {
  heroVisual.addEventListener("pointermove", (event) => {
    if (prefersReducedMotion() || !heroPlaying || event.pointerType === "touch") return;
    const rect = heroVisual.getBoundingClientRect();
    const px = (event.clientX - rect.left) / rect.width - 0.5;
    const py = (event.clientY - rect.top) / rect.height - 0.5;
    heroVisual.classList.add("is-tilting");
    heroVisual.style.setProperty("--hero-rx", `${(-py * 7).toFixed(2)}deg`);
    heroVisual.style.setProperty("--hero-ry", `${(px * 9).toFixed(2)}deg`);
  });
  heroVisual.addEventListener("pointerleave", () => {
    heroVisual.classList.remove("is-tilting");
    heroVisual.style.removeProperty("--hero-rx");
    heroVisual.style.removeProperty("--hero-ry");
  });
  heroVisual.querySelectorAll(".mini-tool:not(.mini-tool-more)").forEach((tool, index) => {
    tool.addEventListener("click", () => featureHeroTool(index));
  });
  heroVisual.addEventListener("click", (event) => {
    if (event.target.closest(".mini-tool") || event.target.closest("button")) return;
    cycleHeroTool();
  });
  heroVisual.addEventListener("keydown", (event) => {
    if (event.target !== heroVisual) return;
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      cycleHeroTool();
    } else if (event.key === "ArrowRight" || event.key === "ArrowDown") {
      event.preventDefault();
      cycleHeroTool();
    } else if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
      event.preventDefault();
      featureHeroTool(featuredHeroTool - 1);
    }
  });
  featureHeroTool(0);
}

document.querySelectorAll("[data-copy-target]").forEach((button) => {
  button.addEventListener("click", async () => {
    const target = document.getElementById(button.dataset.copyTarget);
    if (!target) return;
    const original = button.textContent;
    await copyText(target.textContent.trim(), button);
    button.classList.add("is-copied");
    window.setTimeout(() => {
      button.classList.remove("is-copied");
      button.textContent = original;
    }, 1500);
  });
});

const footerYear = document.getElementById("footerYear");
if (footerYear) footerYear.textContent = `© ${new Date().getFullYear()} mcpforge contributors`;

/* --------------------------------------------------------------------------
   Data-driven key numbers
-------------------------------------------------------------------------- */
const statsGrid = document.getElementById("statsGrid");
let statsPayload = null;
function renderStats() {
  if (!statsGrid || !statsPayload) return;
  statsGrid.innerHTML = statsPayload.stats
    .map((stat) => `<div class="stat-card"><strong>${escapeHtml(stat.value)}</strong><span>${escapeHtml(pick(stat.label))}</span></div>`)
    .join("");
}
async function loadStats() {
  if (!statsGrid) return;
  try {
    const response = await fetch("assets/data/site-stats.json", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    statsPayload = await response.json();
    renderStats();
  } catch (error) {
    console.warn("Could not load data-driven stats.", error);
    statsGrid.innerHTML = `<p class="section-lead">${escapeHtml(lang() === "ar" ? "الأرقام الموثقة غير متاحة مؤقتًا." : "Verified numbers are temporarily unavailable.")}</p>`;
  }
}
loadStats();

/* --------------------------------------------------------------------------
   Live tour: exactly one iframe, active tab only
-------------------------------------------------------------------------- */
const TOUR_TIMEOUT = 120000;
const TOUR_PAGES = {
  studio: {
    title: { en: "Spec Studio", ar: "استوديو المواصفات" },
    poster: "assets/demo/posters/studio.png",
    alt: {
      en: "Screenshot of the mcpforge Spec Studio screen: an OpenAPI spec next to its generated MCP tools.",
      ar: "لقطة لشاشة استوديو المواصفات في mcpforge: مواصفة OpenAPI إلى جانب أدوات MCP المولّدة منها.",
    },
    caption: {
      en: "<strong>Spec Studio:</strong> edit the OpenAPI source or adjust filters, then watch real <code>normalize_spec</code> and <code>build_catalog</code> code produce the tool catalog and review report.",
      ar: "<strong>استوديو المواصفات:</strong> حرّر مصدر OpenAPI أو عدّل المرشحات، ثم شاهد شيفرة <code>normalize_spec</code> و<code>build_catalog</code> الحقيقية تنتج كتالوج الأدوات وتقرير المراجعة.",
    },
  },
  catalog: {
    title: { en: "Tool Explorer", ar: "مستكشف الأدوات" },
    poster: "assets/demo/posters/catalog.png",
    alt: {
      en: "Screenshot of the mcpforge Tool Explorer screen: searchable tool list with annotations and JSON schemas.",
      ar: "لقطة لشاشة مستكشف الأدوات في mcpforge: قائمة أدوات قابلة للبحث مع التعليقات ومخططات JSON.",
    },
    caption: {
      en: "<strong>Tool Explorer:</strong> search, filter and group the live catalog, then inspect any tool's annotations, input schema and output schema.",
      ar: "<strong>مستكشف الأدوات:</strong> ابحث وصفِّ ومجّمّع الكتالوج الحي، ثم افحص تعليقات أي أداة ومخطط الإدخال ومخطط الإخراج.",
    },
  },
  doctor: {
    title: { en: "Review Doctor", ar: "طبيب المراجعة" },
    poster: "assets/demo/posters/doctor.png",
    alt: {
      en: "Screenshot of the mcpforge Review Doctor screen: static review score, checks and findings.",
      ar: "لقطة لشاشة طبيب المراجعة في mcpforge: نتيجة المراجعة الساكنة والفحوصات والملاحظات.",
    },
    caption: {
      en: "<strong>Review Doctor:</strong> run the real static review on the shared catalog and switch presets to see schema, injection and base-URL findings.",
      ar: "<strong>طبيب المراجعة:</strong> شغّل المراجعة الساكنة الحقيقية على الكتالوج المشترك وبدّل الإعدادات لرؤية ملاحظات المخططات والحقن وعنوان الأساس.",
    },
  },
  console: {
    title: { en: "Protocol Console", ar: "وحدة تحكم البروتوكول" },
    poster: "assets/demo/posters/console.png",
    alt: {
      en: "Screenshot of the mcpforge Protocol Console screen: JSON-RPC requests and real responses.",
      ar: "لقطة لشاشة وحدة تحكم البروتوكول في mcpforge: طلبات JSON-RPC واستجابات حقيقية.",
    },
    caption: {
      en: "<strong>Protocol Console:</strong> send real JSON-RPC requests through <code>McpServerCore.dispatch</code>, inspect raw replies and replay calls from history.",
      ar: "<strong>وحدة تحكم البروتوكول:</strong> أرسل طلبات JSON-RPC حقيقية عبر <code>McpServerCore.dispatch</code> وافحص الردود الخام وأعد تشغيل الاستدعاءات من السجل.",
    },
  },
  audit: {
    title: { en: "Audit Trail", ar: "أثر التدقيق" },
    poster: "assets/demo/posters/audit.png",
    alt: {
      en: "Screenshot of the mcpforge Audit Trail screen: hash-chained audit entries, verification status and tamper controls.",
      ar: "لقطة لشاشة أثر التدقيق في mcpforge: مدخلات تدقيق بسلسلة تجزئة وحالة التحقق وأدوات العبث.",
    },
    caption: {
      en: "<strong>Audit Trail:</strong> verify the real hash chain, tamper with an entry to see detection, then restore it — or switch on HMAC signing.",
      ar: "<strong>أثر التدقيق:</strong> تحقّق من سلسلة التجزئة الحقيقية، وعبث بمدخل لترى الكشف، ثم استعده — أو فعّل توقيع HMAC.",
    },
  },
};
const TOUR_ORDER = Object.keys(TOUR_PAGES);
const tourTabs = Array.from(document.querySelectorAll(".tour-tab"));
const tourTabsList = document.querySelector(".tour-tabs");
const tourPanel = document.getElementById("tour-panel");
const tourPoster = document.getElementById("tourPoster");
const tourPosterImg = document.getElementById("tourPosterImg");
const tourLaunch = document.getElementById("tourLaunch");
const tourLoading = document.getElementById("tourLoading");
const tourFallback = document.getElementById("tourFallback");
const tourRetry = document.getElementById("tourRetry");
const tourFrames = document.getElementById("tourFrames");
const tourCaption = document.getElementById("tourCaption");
const tourSlug = document.getElementById("tourSlug");
const tourFullLink = document.getElementById("tourFullLink");
const tourBadge = document.getElementById("tourEngineBadge");

const tourState = {
  page: tourTabs.find((tab) => tab.getAttribute("aria-selected") === "true")?.dataset.page || "studio",
  frame: null,
};

function tourTabFor(page) {
  return tourTabs.find((tab) => tab.dataset.page === page);
}

function setTourBadge(state) {
  if (!tourBadge) return;
  tourBadge.dataset.state = state;
  const labels = {
    asleep: { en: "demo asleep", ar: "العرض خامل" },
    loading: { en: "waking Python…", ar: "تشغيل Python…" },
    ready: { en: "Python engine live", ar: "محرّك Python يعمل" },
    error: { en: "demo unavailable", ar: "العرض غير متاح" },
  };
  tourBadge.textContent = pick(labels[state] || labels.error);
}

function updateTourPoster() {
  const info = TOUR_PAGES[tourState.page];
  if (!info) return;
  if (tourPosterImg) {
    tourPosterImg.src = info.poster;
    tourPosterImg.alt = pick(info.alt);
  }
  if (tourCaption) tourCaption.innerHTML = pick(info.caption);
  if (tourSlug) tourSlug.textContent = tourState.page;
  if (tourFullLink) tourFullLink.href = `demo/${tourState.page}.html`;
}

function stopFramePolling(record) {
  if (record?.timer) {
    window.clearInterval(record.timer);
    record.timer = null;
  }
}

function destroyTourFrame() {
  const record = tourState.frame;
  if (!record) return;
  stopFramePolling(record);
  record.iframe.remove();
  tourState.frame = null;
}

function resolveTourFrame(record, status, message = "") {
  if (!record || record.status !== "loading") return;
  stopFramePolling(record);
  record.status = status;
  record.error = message;
  applyTourView();
}

function pollTourFrame(record) {
  record.timer = window.setInterval(() => {
    if (tourState.frame !== record) {
      stopFramePolling(record);
      return;
    }
    let statusEl = null;
    try {
      statusEl = record.iframe.contentDocument?.getElementById("engineStatus") || null;
    } catch (error) {
      resolveTourFrame(record, "error", lang() === "ar" ? "تعذّر فحص شاشة العرض من هذه الصفحة." : "The demo screen could not be inspected from this page.");
      return;
    }
    if (statusEl?.classList.contains("is-ready")) {
      resolveTourFrame(record, "ready");
    } else if (statusEl?.classList.contains("is-error")) {
      resolveTourFrame(record, "error", lang() === "ar" ? "أبلغ محرّك Python عن خطأ أثناء البدء." : "The Python engine reported an error while starting.");
    } else if (Date.now() - record.startedAt > TOUR_TIMEOUT) {
      resolveTourFrame(record, "error", lang() === "ar" ? "استغرق محرّك Python وقتًا طويلًا للبدء." : "The Python engine took too long to start.");
    }
  }, 250);
}

function createTourFrame() {
  destroyTourFrame();
  const page = tourState.page;
  const info = TOUR_PAGES[page];
  const iframe = document.createElement("iframe");
  iframe.className = "tour-frame";
  iframe.title = `${pick(info.title)} — ${lang() === "ar" ? "عرض حي" : "live demo"}`;
  iframe.setAttribute("allow", "clipboard-write");
  iframe.src = `demo/${page}.html${lang() === "ar" ? "?lang=ar" : ""}`;
  const record = { iframe, status: "loading", timer: null, startedAt: Date.now(), error: "" };
  tourState.frame = record;
  iframe.addEventListener("load", () => {
    if (tourState.frame !== record || record.status !== "loading") return;
    window.setTimeout(() => {
      if (record.status !== "loading") return;
      try {
        const doc = iframe.contentDocument;
        if (!doc || !doc.getElementById("engineStatus")) {
          resolveTourFrame(record, "error", lang() === "ar" ? "أعادت شاشة العرض صفحة غير متوقعة." : "The demo screen returned an unexpected page.");
        }
      } catch (error) {
        resolveTourFrame(record, "error", lang() === "ar" ? "تعذّر فحص شاشة العرض من هذه الصفحة." : "The demo screen could not be inspected from this page.");
      }
    }, 120);
  });
  tourFrames.appendChild(iframe);
  pollTourFrame(record);
  applyTourView();
}

function applyTourView() {
  const record = tourState.frame;
  const launched = Boolean(record);
  const loading = launched && record.status === "loading";
  const error = launched && record.status === "error";
  const ready = launched && record.status === "ready";

  if (tourPoster) tourPoster.hidden = launched;
  if (tourLoading) tourLoading.hidden = !loading;
  if (tourFallback) tourFallback.hidden = !error;
  if (record) {
    record.iframe.classList.toggle("is-active", ready);
    record.iframe.hidden = !ready;
  }
  if (!launched) setTourBadge("asleep");
  else if (loading) setTourBadge("loading");
  else if (ready) setTourBadge("ready");
  else {
    setTourBadge("error");
    const copy = tourFallback?.querySelector("p");
    if (copy && record.error) copy.textContent = record.error;
  }
}

function syncDemoParam() {
  try {
    const url = new URL(window.location.href);
    url.searchParams.set("demo", tourState.page);
    window.history.replaceState({}, "", url);
  } catch (error) { /* history can be restricted on file:// */ }
}

function selectTourPage(page, { focusTab = false, updateUrl = true } = {}) {
  if (!TOUR_PAGES[page]) return;
  const changed = tourState.page !== page;
  tourState.page = page;
  if (changed) destroyTourFrame();
  const selectedTab = tourTabFor(page);
  tourTabs.forEach((tab) => {
    const active = tab === selectedTab;
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active ? 0 : -1;
  });
  if (selectedTab && tourPanel) tourPanel.setAttribute("aria-labelledby", selectedTab.id);
  if (focusTab && selectedTab) selectedTab.focus();
  updateTourPoster();
  applyTourView();
  if (updateUrl && changed) syncDemoParam();
}

tourTabs.forEach((tab) => {
  tab.addEventListener("click", () => selectTourPage(tab.dataset.page));
  tab.addEventListener("keydown", (event) => {
    const index = tourTabs.indexOf(tab);
    const rtl = isRtl();
    let next = null;
    if (event.key === "ArrowRight") next = (index + (rtl ? -1 : 1) + tourTabs.length) % tourTabs.length;
    if (event.key === "ArrowLeft") next = (index + (rtl ? 1 : -1) + tourTabs.length) % tourTabs.length;
    if (event.key === "Home") next = 0;
    if (event.key === "End") next = tourTabs.length - 1;
    if (next !== null) {
      event.preventDefault();
      selectTourPage(tourTabs[next].dataset.page, { focusTab: true });
    }
  });
});

tourLaunch?.addEventListener("click", () => createTourFrame());
tourRetry?.addEventListener("click", () => createTourFrame());

const initialParams = new URLSearchParams(window.location.search);
const requestedDemo = initialParams.get("demo") || initialParams.get("tab");
if (TOUR_PAGES[requestedDemo]) tourState.page = requestedDemo;
selectTourPage(tourState.page, { updateUrl: false });
if (requestedDemo && TOUR_PAGES[requestedDemo] && initialParams.get("autostart") === "1") {
  createTourFrame();
}

window.McpForgeDemo = {
  getEngine,
  version: "1.0.0",
  navigate(page) {
    if (TOUR_PAGES[page]) selectTourPage(page);
  },
};

/* --------------------------------------------------------------------------
   Pipeline 3D + static stage controls
-------------------------------------------------------------------------- */
const PIPELINE_STAGES = [
  {
    kicker: { en: "01 / Input", ar: "01 / الإدخال" },
    title: { en: "Read any OpenAPI 3.x or Swagger 2.0 spec.", ar: "اقرأ أي مواصفة OpenAPI 3.x أو Swagger 2.0." },
    body: {
      en: "JSON and YAML both work. Local JSON Pointer <code>$ref</code>s are resolved, external refs are rejected so the server never fetches schemas at startup, and documents are capped at 10 MiB by default.",
      ar: "تعمل JSON وYAML معًا. تُحلّ مراجع JSON Pointer المحلية <code>$ref</code> وتُرفض المراجع الخارجية كي لا يجلب الخادم مخططات عند البدء، ويُحدّ حجم المستندات بـ 10 ميغابايت افتراضيًا.",
    },
    points: {
      en: ["OpenAPI 3.x and Swagger 2.0", "Optional <code>PyYAML</code> for YAML documents", "Clear errors for malformed or oversized specs"],
      ar: ["OpenAPI 3.x و Swagger 2.0", "<code>PyYAML</code> اختياري لمستندات YAML", "أخطاء واضحة للمواصفات المشوّهة أو المفرطة الحجم"],
    },
    code: "mcpforge tools API.yaml",
  },
  {
    kicker: { en: "02 / Normalize", ar: "02 / التطبيع" },
    title: { en: "One internal shape for every input format.", ar: "شكل داخلي واحد لكل صيغة إدخال." },
    body: {
      en: "Swagger 2.0 and OpenAPI 3.x are normalized before tools are built. Swagger conversion covers definitions, parameters, bodies, produces/consumes, security definitions and server fields so downstream stages only see one representation.",
      ar: "يُطبَّع Swagger 2.0 و OpenAPI 3.x قبل بناء الأدوات. ويغطي تحويل Swagger التعريفات والمعاملات والأجسام و produces/consumes وتعريفات الأمان وحقول الخادم لترى المراحل اللاحقة تمثيلًا واحدًا.",
    },
    points: {
      en: ["Swagger 2.0 converted into OpenAPI-style operations", "Local <code>$ref</code>s resolved; external refs rejected", "Conversion details surfaced as findings"],
      ar: ["تحويل Swagger 2.0 إلى عمليات بأسلوب OpenAPI", "تُحلّ مراجع <code>$ref</code> المحلية وتُرفض الخارجية", "تظهر تفاصيل التحويل كملاحظات"],
    },
    code: "mcpforge tools legacy-swagger.json",
  },
  {
    kicker: { en: "03 / Catalog", ar: "03 / الكتالوج" },
    title: { en: "Forge one strict MCP tool per operation.", ar: "اصنع أداة MCP صارمة واحدة لكل عملية." },
    body: {
      en: "Every operation gets a stable, sanitized, unique name of at most 64 characters, a description, annotations derived from method/path/security, a strict root input object and an output schema when JSON success responses are declared.",
      ar: "تحصل كل عملية على اسم ثابت منظّف فريد لا يتجاوز 64 حرفًا ووصف وتعليقات مشتقة من الطريقة والمسار والأمان وكائن إدخال جذري صارم ومخطط إخراج عند الإعلان عن استجابات JSON ناجحة.",
    },
    points: {
      en: ["No catch-all request tool", "<code>additionalProperties: false</code> on every root input", "Filters: <code>--methods</code>, <code>--tag</code>, <code>--max-tools</code>, include/exclude regexes"],
      ar: ["لا أداة طلب شاملة", "<code>additionalProperties: false</code> على كل إدخال جذري", "مرشحات: <code>--methods</code> و<code>--tag</code> و<code>--max-tools</code> وتعبيرات include/exclude"],
    },
    code: "mcpforge tools API.yaml --tag orders --max-tools 20",
  },
  {
    kicker: { en: "04 / Serving", ar: "04 / التقديم" },
    title: { en: "Speak MCP over stdio or stateless HTTP.", ar: "تحدّث MCP عبر stdio أو HTTP عديم الجلسات." },
    body: {
      en: "Modern clients use <code>server/discover</code>, <code>tools/list</code>, <code>tools/call</code> and <code>ping</code> on protocol 2026-07-28. Legacy clients starting with <code>initialize</code> are supported back to 2024-11-05. Choose newline-delimited stdio or stateless Streamable HTTP POST.",
      ar: "يستخدم العملاء الحديثون <code>server/discover</code> و<code>tools/list</code> و<code>tools/call</code> و<code>ping</code> على البروتوكول 2026-07-28. وتُدعم العملاء القدماء الذين يبدأون بـ <code>initialize</code> حتى 2024-11-05. اختر stdio بأسطر جديدة أو Streamable HTTP POST عديم الجلسات.",
    },
    points: {
      en: ["JSON-RPC 2.0 with precise error codes", "Stdio for local clients, HTTP for network access", "Bearer auth, origin checks and TLS options on HTTP"],
      ar: ["JSON-RPC 2.0 برموز أخطاء دقيقة", "stdio للعملاء المحليين و HTTP للوصول عبر الشبكة", "مصادقة Bearer وفحص الأصل وخيارات TLS على HTTP"],
    },
    code: "mcpforge serve API.yaml --http 127.0.0.1:8765",
  },
  {
    kicker: { en: "05 / Guardrails", ar: "05 / الحواجز" },
    title: { en: "Validate, scope and protect every upstream call.", ar: "تحقّق وقيّد واحمِ كل استدعاء للخدمة الخلفية." },
    body: {
      en: "Arguments are validated before any network request. Upstream URLs must be HTTPS by default, private and loopback addresses are blocked after DNS resolution, redirects are revalidated, credentials are scoped to matching security requirements and structured output is checked against the schema.",
      ar: "تُتحقق الوسائط قبل أي طلب شبكة. يجب أن تكون عناوين الخدمة الخلفية HTTPS افتراضيًا، وتُحجب العناوين الخاصة و loopback بعد حل DNS، وتُعاد مراجعة إعادة التوجيه، وتُقيَّد بيانات الاعتماد بمتطلبات الأمان المطابقة، ويُفحص الإخراج المنظم مقابل المخطط.",
    },
    points: {
      en: ["Private, loopback and link-local destinations blocked by default", "Env credentials never sent to <code>security: []</code> operations", "Response size caps, timeouts and cross-origin redirect credential stripping"],
      ar: ["حجب الوجهات الخاصة و loopback و link-local افتراضيًا", "لا تُرسل بيانات بيئة الاعتماد إلى عمليات <code>security: []</code>", "حدود حجم الاستجابة والمهل وحذف بيانات الاعتماد عند إعادة التوجيه عبر الأصول"],
    },
    code: "mcpforge serve API.yaml --allow-host api.example.com --auth-env API_TOKEN",
  },
  {
    kicker: { en: "06 / Review & audit", ar: "06 / المراجعة والتدقيق" },
    title: { en: "Check the catalog, then leave a verifiable trail.", ar: "افحص الكتالوج ثم اترك أثرًا قابلًا للتحقق." },
    body: {
      en: "Static doctor checks catch risky names, weak schemas, auth scoping problems and prompt-injection patterns; live checks probe a running endpoint. Every <code>tools/call</code> can append a hash-chained audit entry using SHA-256 or HMAC-SHA256.",
      ar: "تلتقط فحوصات doctor الساكنة الأسماء الخطرة والمخططات الضعيفة ومشكلات نطاق المصادقة وأنماط حقن التوجيهات؛ وتفحص الفحوصات الحية نقطة نهاية قيد التشغيل. ويمكن لكل <code>tools/call</code> إضافة مدخل تدقيق بسلسلة تجزئة عبر SHA-256 أو HMAC-SHA256.",
    },
    points: {
      en: ["Static review plus optional live endpoint checks", "Argument digests, not raw arguments, in the audit log", "<code>audit-verify</code> detects modified or removed entries"],
      ar: ["مراجعة ساكنة مع فحوصات حية اختيارية لنقطة النهاية", "بصمات الوسائط لا الوسائط الخام في سجل التدقيق", "يكشف <code>audit-verify</code> المدخلات المعدّلة أو المحذوفة"],
    },
    code: "mcpforge doctor API.yaml\nmcpforge audit-verify audit.jsonl --audit-hmac-env AUDIT_KEY",
  },
];

const pipelineVisual = document.getElementById("pipelineVisual");
const pipelineCanvas = document.getElementById("pipelineCanvas");
const pipelineDetail = document.getElementById("pipelineDetail");
const pipelineRail = document.getElementById("pipelineRail");
const pipelinePlay = document.getElementById("pipelinePlay");
const pipelineHint = document.getElementById("pipelineHint");
const pipelineFallback = document.getElementById("pipelineFallback");

const pipelineState = {
  stage: 0,
  playing: !prefersReducedMotion(),
  visible: false,
  scene: null,
  scenePromise: null,
  failed: false,
};

function renderPipelineButton() {
  if (!pipelinePlay) return;
  const playing = pipelineState.playing;
  pipelinePlay.setAttribute("aria-pressed", String(playing));
  const label = playing
    ? (lang() === "ar" ? "إيقاف الجولة" : "Pause tour")
    : (lang() === "ar" ? "تشغيل الجولة" : "Play tour");
  pipelinePlay.innerHTML = playing
    ? `<svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor" aria-hidden="true"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg><span>${label}</span>`
    : `<svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor" aria-hidden="true"><path d="M8 5v14l11-7z"/></svg><span>${label}</span>`;
}

function renderPipelineRail() {
  if (!pipelineRail) return;
  const labels = {
    en: [["Read the spec", "OpenAPI or Swagger"], ["Normalize", "one internal shape"], ["Forge tools", "catalog & schemas"], ["Serve MCP", "protocol & transports"], ["Guard calls", "SSRF, creds, validation"], ["Review & audit", "doctor + hash chain"]],
    ar: [["اقرأ المواصفة", "OpenAPI أو Swagger"], ["طبّع", "شكل داخلي واحد"], ["اصنع الأدوات", "الكتالوج والمخططات"], ["قدّم MCP", "البروتوكول والنقل"], ["احمِ الاستدعاءات", "SSRF والاعتماد والتحقق"], ["راجع ودقّق", "doctor وسلسلة التجزئة"]],
  };
  const rows = labels[lang()] || labels.en;
  pipelineRail.innerHTML = rows
    .map(([title, sub], index) => `<button class="stage-pill" type="button" data-stage="${index}" aria-pressed="${index === pipelineState.stage}"><span class="stage-pill-num">${String(index + 1).padStart(2, "0")}</span><span><strong>${escapeHtml(title)}</strong><small>${escapeHtml(sub)}</small></span></button>`)
    .join("");
  pipelineRail.querySelectorAll(".stage-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      fadePipelineHint();
      selectPipelineStage(Number(pill.dataset.stage), { pauseTour: true });
    });
  });
}

function renderPipelineDetail(index, animate = true) {
  const stage = PIPELINE_STAGES[index];
  if (!stage || !pipelineDetail) return;
  const language = lang() === "ar" ? "ar" : "en";
  pipelineDetail.innerHTML = `
    <span class="detail-kicker">${escapeHtml(stage.kicker[language])}</span>
    <h3>${stage.title[language]}</h3>
    <p>${stage.body[language]}</p>
    <ul class="detail-points">${stage.points[language].map((point) => `<li>${point}</li>`).join("")}</ul>
    <pre class="detail-code"><code>${escapeHtml(stage.code)}</code></pre>`;
  if (animate) {
    pipelineDetail.classList.remove("is-switching");
    void pipelineDetail.offsetWidth;
    pipelineDetail.classList.add("is-switching");
  }
}

function fadePipelineHint() {
  pipelineHint?.classList.add("is-faded");
}

function selectPipelineStage(index, { pauseTour = false, fromScene = false } = {}) {
  const next = ((index % PIPELINE_STAGES.length) + PIPELINE_STAGES.length) % PIPELINE_STAGES.length;
  pipelineState.stage = next;
  pipelineRail?.querySelectorAll(".stage-pill").forEach((pill) => {
    pill.setAttribute("aria-pressed", String(Number(pill.dataset.stage) === next));
  });
  renderPipelineDetail(next);
  pipelineState.scene?.setStage(next);
  if (fromScene) fadePipelineHint();
  if (pauseTour && pipelineState.playing) {
    pipelineState.playing = false;
    renderPipelineButton();
  }
}

function showPipelineFallback() {
  pipelineState.failed = true;
  if (pipelineFallback) pipelineFallback.hidden = false;
  if (pipelineCanvas) pipelineCanvas.style.visibility = "hidden";
}

function ensurePipelineScene() {
  if (pipelineState.scene || pipelineState.scenePromise || pipelineState.failed) {
    return pipelineState.scenePromise;
  }
  pipelineState.scenePromise = loadThreeScenes()
    .then(({ createPipelineScene }) => {
      try {
        pipelineState.scene = createPipelineScene({
          canvas: pipelineCanvas,
          reducedMotion: prefersReducedMotion(),
          onPick: (index) => selectPipelineStage(index, { pauseTour: true, fromScene: true }),
        });
        pipelineState.scene.setStage(pipelineState.stage);
        pipelineState.scene.setVisible(pipelineState.visible);
      } catch (error) {
        console.warn("3D pipeline unavailable; using diagram mode.", error);
        showPipelineFallback();
      }
    })
    .catch((error) => {
      console.warn("3D pipeline module failed to load; using diagram mode.", error);
      showPipelineFallback();
    });
  return pipelineState.scenePromise;
}

pipelinePlay?.addEventListener("click", () => {
  pipelineState.playing = !pipelineState.playing;
  renderPipelineButton();
});
pipelineCanvas?.addEventListener("pointerdown", fadePipelineHint, { once: true, passive: true });

if (pipelineVisual) {
  if ("IntersectionObserver" in window) {
    const pipelineObserver = new IntersectionObserver(
      (entries) => {
        const entry = entries[0];
        const near = entry.isIntersecting;
        const visible = near && entry.intersectionRatio > 0.08;
        pipelineState.visible = visible;
        if (near) ensurePipelineScene();
        pipelineState.scene?.setVisible(visible);
      },
      { rootMargin: "220px 0px", threshold: [0, 0.08, 0.2] }
    );
    pipelineObserver.observe(pipelineVisual);
  } else {
    pipelineState.visible = true;
    pipelineState.scenePromise = ensurePipelineScene();
  }
}

renderPipelineButton();
renderPipelineRail();
selectPipelineStage(0);

/* --------------------------------------------------------------------------
   Mission game: four cumulative rules
-------------------------------------------------------------------------- */
const GAME_KEY = "mcpforge.mission-game.v1";
const gameShell = document.getElementById("gameShell");
const gameChapter = document.getElementById("gameChapter");
const gameScore = document.getElementById("gameScore");
const gameProgress = document.getElementById("gameProgress");
const gameProgressFill = document.getElementById("gameProgressFill");
const gameRules = document.getElementById("gameRules");
const gameQuestion = document.getElementById("gameQuestion");
const gameCaption = document.getElementById("gameCaption");
const gameAnswers = document.getElementById("gameAnswers");
const gameFeedback = document.getElementById("gameFeedback");
const gameFeedbackTitle = document.getElementById("gameFeedbackTitle");
const gameFeedbackText = document.getElementById("gameFeedbackText");
const gameStart = document.getElementById("gameStart");
const gameUndo = document.getElementById("gameUndo");
const gameNext = document.getElementById("gameNext");
const gameReplay = document.getElementById("gameReplay");
const gameReplay2 = document.getElementById("gameReplay2");
const gameComplete = document.getElementById("gameComplete");
const gameCompleteTitle = document.getElementById("gameCompleteTitle");
const gameCompleteText = document.getElementById("gameCompleteText");
const gameCompare = document.getElementById("gameCompare");
const gameCanvasWrap = document.getElementById("gameCanvasWrap");
const gameTranscript = document.getElementById("gameTranscript");

const emptyGame = () => ({ started: false, current: 0, passed: [], firstTry: [], wrongNow: false, log: [] });
let game = safeStorageGet(GAME_KEY, emptyGame());
if (!game || typeof game !== "object" || !Array.isArray(game.passed) || !Array.isArray(game.firstTry) || !Array.isArray(game.log)) {
  game = emptyGame();
}
game.passed = game.passed.filter((id) => GAME_MISSIONS.some((mission) => mission.options.some((option) => option.id === id && option.ok))).slice(0, GAME_MISSIONS.length);
game.firstTry = game.firstTry.slice(0, game.passed.length);
game.wrongNow = false;
game.flash = null;
game.current = Number.isInteger(game.current) ? game.current : game.passed.length;
if (game.passed.length >= GAME_MISSIONS.length) game.current = GAME_MISSIONS.length;
else game.current = Math.min(Math.max(game.current, game.passed.length), GAME_MISSIONS.length - 1);

function saveGame() { safeStorageStore(GAME_KEY, game); }
function safeStorageStore(key, value) { safeStorageSet(key, value); }

function gameTranslate(entry) {
  return typeof entry === "string" ? entry : pick(entry);
}

function renderGameRules() {
  if (!gameRules) return;
  const done = game.passed.length;
  gameRules.innerHTML = GAME_RULES.map((rule, index) => {
    const state = index < done ? "is-added" : index === done && game.started ? "is-current" : "is-pending";
    const marker = index < done ? "✓" : index === done ? "→" : "·";
    return `<li class="rule-item ${state}"><span class="rule-marker" aria-hidden="true">${marker}</span><div><strong>${escapeHtml(pick(rule.name))}</strong><span>${escapeHtml(pick(rule.detail))}</span></div></li>`;
  }).join("");
}

function renderGameLog() {
  if (!gameTranscript) return;
  gameTranscript.innerHTML = game.log.map((line) => `<li>${escapeHtml(gameTranslate(line))}</li>`).join("");
}

function renderGame() {
  if (!gameShell) return;
  const complete = game.current >= GAME_MISSIONS.length;
  const mission = GAME_MISSIONS[Math.min(game.current, GAME_MISSIONS.length - 1)];
  const done = game.passed.length;

  gameChapter.textContent = complete
    ? (lang() === "ar" ? "اكتمل التحدي" : "Challenge complete")
    : pick(mission.chapter);
  gameScore.textContent = lang() === "ar" ? `${done} / 4 قواعد` : `${done} / 4 rules`;
  gameProgress.setAttribute("aria-valuenow", String(done));
  gameProgressFill.style.width = `${(done / GAME_MISSIONS.length) * 100}%`;

  gameComplete.hidden = !complete;
  gameCanvasWrap.hidden = complete;
  gameChapter.hidden = complete;
  gameProgress.hidden = complete;
  gameReplay.hidden = complete;
  gameUndo.hidden = complete || !game.started || done === 0;
  renderGameRules();
  renderGameLog();
  saveGame();

  if (complete) {
    gameStart.hidden = true;
    gameNext.hidden = true;
    gameFeedback.hidden = true;
    const firstTryCount = game.firstTry.filter(Boolean).length;
    gameCompleteTitle.textContent = lang() === "ar" ? "تم صنع كتاب قواعدك." : "Your rulebook is forged.";
    gameCompleteText.textContent = lang() === "ar"
      ? `طابقت الإجابة الحقيقية للمشروع في ${done} من 4 مهام. حصلت على ${firstTryCount} من 4 من المحاولة الأولى.`
      : `You matched the project's real answer on ${done} of 4 missions. You got ${firstTryCount} of 4 right on the first try.`;
    gameCompare.innerHTML = GAME_MISSIONS.map((m, index) => {
      const option = m.options.find((item) => item.id === game.passed[index]);
      return `<div class="compare-row ${game.firstTry[index] ? "is-first-try" : "is-retry"}"><div><strong>${escapeHtml(pick(m.title))}</strong><span class="compare-tag">${game.firstTry[index] ? (lang() === "ar" ? "من المحاولة الأولى" : "first try") : (lang() === "ar" ? "بعد إعادة المحاولة" : "after retry")}</span></div><p><b>${lang() === "ar" ? "اختيارك:" : "Your choice:"}</b> ${escapeHtml(gameTranslate(option?.text))}</p><p><b>${lang() === "ar" ? "الحقيقة:" : "Real answer:"}</b> ${escapeHtml(pick(m.real))}</p></div>`;
    }).join("");
    return;
  }

  gameStart.hidden = game.started;
  if (!game.started) {
    gameQuestion.textContent = lang() === "ar" ? "ابدأ اللعبة لاستلام مهمتك الأولى." : "Start the game to receive your first mission.";
    gameCaption.textContent = lang() === "ar" ? "أربع مهام. كل خيار يُفحص مقابل القواعد السابقة." : "Four missions. Every choice is checked against the previous rules.";
    gameAnswers.innerHTML = "";
    gameFeedback.hidden = true;
    gameNext.hidden = true;
    return;
  }

  gameQuestion.textContent = pick(mission.title);
  gameCaption.textContent = pick(mission.brief);
  const feedback = game.flash;
  const showFeedback = Boolean(feedback);
  gameFeedback.hidden = !showFeedback;
  if (showFeedback) {
    gameFeedback.classList.toggle("is-correct", Boolean(feedback.ok));
    gameFeedback.classList.toggle("is-wrong", !feedback.ok);
    gameFeedbackTitle.textContent = gameTranslate(feedback.title);
    gameFeedbackText.textContent = gameTranslate(feedback.text);
  }
  gameAnswers.innerHTML = mission.options.map((option, index) => {
    const selected = feedback?.optionId === option.id;
    const cls = selected ? (option.ok ? "is-correct" : "is-wrong") : "";
    return `<button class="answer-btn ${cls}" type="button" data-option="${option.id}" ${feedback?.ok ? "disabled" : selected && !option.ok ? "disabled" : ""}><span class="answer-key">${index + 1}</span><span>${escapeHtml(gameTranslate(option.text))}</span></button>`;
  }).join("");
  gameAnswers.querySelectorAll(".answer-btn").forEach((button) => {
    button.addEventListener("click", () => answerGame(button.dataset.option));
  });
  gameNext.hidden = !feedback?.ok;
  if (feedback?.ok) {
    gameNext.textContent = game.current >= GAME_MISSIONS.length - 1
      ? (lang() === "ar" ? "اعرض النتيجة →" : "See result →")
      : (lang() === "ar" ? "المهمة التالية ←" : "Next mission →");
  }
}

function startGame() {
  game = emptyGame();
  game.started = true;
  renderGame();
}

function beginMission() {
  game.wrongNow = false;
  game.flash = null;
  game.started = true;
  renderGame();
}

function answerGame(optionId) {
  const missionIndex = game.current;
  const mission = GAME_MISSIONS[missionIndex];
  if (!mission) return;
  const option = mission.options.find((item) => item.id === optionId);
  if (!option) return;
  if (option.ok) {
    const firstTry = !game.wrongNow;
    game.passed.push(option.id);
    game.firstTry.push(firstTry);
    game.log.push({
      en: `${pick(mission.chapter)}: chose "${pick(option.text)}" — correct.`,
      ar: `${pick(mission.chapter)}: اخترت "${pick(option.text)}" — صحيح.`,
    });
    game.flash = {
      ok: true,
      optionId,
      title: { en: "Correct — rule added", ar: "صحيح — أُضيفت القاعدة" },
      text: {
        en: `${pick(option.feedback)} ${pick(mission.real)}`,
        ar: `${pick(option.feedback)} ${pick(mission.real)}`,
      },
    };
  } else {
    game.wrongNow = true;
    const rule = GAME_RULES[option.failsRule] || GAME_RULES[missionIndex];
    game.flash = {
      ok: false,
      optionId,
      title: { en: `Blocked by rule ${option.failsRule + 1}: ${pick(rule.name)}`, ar: `محجوب بالقاعدة ${option.failsRule + 1}: ${pick(rule.name)}` },
      text: option.feedback,
    };
    game.log.push({
      en: `${pick(mission.chapter)}: "${pick(option.text)}" blocked by rule ${option.failsRule + 1}.`,
      ar: `${pick(mission.chapter)}: "${pick(option.text)}" محجوب بالقاعدة ${option.failsRule + 1}.`,
    });
  }
  renderGame();
}

function undoGame() {
  if (game.passed.length === 0) return;
  game.passed.pop();
  game.firstTry.pop();
  game.log = game.log.slice(0, -1);
  game.current = Math.min(game.passed.length, GAME_MISSIONS.length - 1);
  game.wrongNow = false;
  game.flash = null;
  game.started = true;
  renderGame();
}

function nextGame() {
  if (!game.flash?.ok) return;
  game.current = Math.min(game.passed.length, GAME_MISSIONS.length);
  game.flash = null;
  game.wrongNow = false;
  renderGame();
}

gameStart?.addEventListener("click", startGame);
gameUndo?.addEventListener("click", undoGame);
gameNext?.addEventListener("click", nextGame);
[gameReplay, gameReplay2].forEach((button) => button?.addEventListener("click", startGame));

gameShell?.addEventListener("keydown", (event) => {
  if (!game.started || game.current >= GAME_MISSIONS.length) return;
  if (/^[1-4]$/.test(event.key) && !game.flash?.ok) {
    const mission = GAME_MISSIONS[game.current];
    const option = mission?.options[Number(event.key) - 1];
    if (option) {
      event.preventDefault();
      answerGame(option.id);
    }
  } else if (event.key.toLowerCase() === "u") {
    event.preventDefault();
    undoGame();
  }
});

/* --------------------------------------------------------------------------
   Quiz: 4 levels × 8 questions, unlock at 6/8, review deck
-------------------------------------------------------------------------- */
const QUIZ_KEY = "mcpforge.quiz.v1";
const quizLevelsEl = document.getElementById("quizLevels");
const quizDifficulty = document.getElementById("quizDifficulty");
const quizCounter = document.getElementById("quizCounter");
const quizProgressFill = document.getElementById("quizProgressFill");
const quizQuestion = document.getElementById("quizQuestion");
const quizOptions = document.getElementById("quizOptions");
const quizExplanation = document.getElementById("quizExplanation");
const quizExplanationText = document.getElementById("quizExplanationText");
const quizNext = document.getElementById("quizNext");
const quizResult = document.getElementById("quizResult");
const quizResultScore = document.getElementById("quizResultScore");
const quizResultTitle = document.getElementById("quizResultTitle");
const quizResultText = document.getElementById("quizResultText");
const quizRetake = document.getElementById("quizRetake");
const quizNextLevel = document.getElementById("quizNextLevel");
const quizReviewList = document.getElementById("quizReviewList");
const quizScore = document.getElementById("quizScore");
const quizStatus = document.getElementById("quizStatus");
const quizReset = document.getElementById("quizReset");
const quizCard = document.getElementById("quizCard");

const defaultQuiz = () => ({ unlocked: 1, best: {}, missed: [] });
let quizProgress = safeStorageGet(QUIZ_KEY, defaultQuiz());
if (!quizProgress || typeof quizProgress !== "object") quizProgress = defaultQuiz();
quizProgress.unlocked = Math.min(4, Math.max(1, Number(quizProgress.unlocked) || 1));
quizProgress.best = quizProgress.best && typeof quizProgress.best === "object" ? quizProgress.best : {};
quizProgress.missed = Array.isArray(quizProgress.missed) ? quizProgress.missed.filter((id) => QUIZ_QUESTIONS.some((q) => q.id === id)) : [];
let quizSession = null;
let quizLevelView = Math.min(4, Math.max(1, Number(initialParams.get("level")) || 1));
if (quizLevelView > quizProgress.unlocked) quizLevelView = quizProgress.unlocked;

function saveQuiz() { safeStorageSet(QUIZ_KEY, quizProgress); }

function shuffle(items) {
  const copy = [...items];
  for (let i = copy.length - 1; i > 0; i -= 1) {
    const j = Math.floor(Math.random() * (i + 1));
    [copy[i], copy[j]] = [copy[j], copy[i]];
  }
  return copy;
}

function levelMeta(level) {
  return QUIZ_LEVELS.find((item) => item.level === level) || QUIZ_LEVELS[0];
}

function startQuiz(level) {
  if (level > quizProgress.unlocked) {
    quizStatus.textContent = lang() === "ar"
      ? `المستوى ${level} مقفل. اجتز المستوى السابق أولًا.`
      : `Level ${level} is locked. Pass the previous level first.`;
    return;
  }
  const questions = shuffle(QUIZ_QUESTIONS.filter((q) => q.level === level)).map((q) => ({
    id: q.id,
    optionOrder: shuffle(q.options.en.map((_, index) => index)),
  }));
  quizSession = { level, order: questions, index: 0, score: 0, selected: null, checked: false, finished: false };
  quizLevelView = level;
  saveQuiz();
  renderQuiz();
}

function currentQuizQuestion() {
  if (!quizSession) return null;
  const entry = quizSession.order[quizSession.index];
  return QUIZ_QUESTIONS.find((q) => q.id === entry.id);
}
function currentQuizEntry() {
  return quizSession ? quizSession.order[quizSession.index] : null;
}

function renderQuizLevels() {
  if (!quizLevelsEl) return;
  quizLevelsEl.innerHTML = QUIZ_LEVELS.map((item) => {
    const locked = item.level > quizProgress.unlocked;
    const active = item.level === quizLevelView;
    const best = quizProgress.best[item.level];
    return `<button class="quiz-level ${active ? "is-active" : ""} ${locked ? "is-locked" : ""}" type="button" role="tab" data-level="${item.level}" aria-selected="${active}" aria-disabled="${locked}" tabindex="${active ? "0" : "-1"}"><span class="quiz-level-num">${item.level}</span><span><strong>${escapeHtml(pick(item.name))}</strong><small>${locked ? (lang() === "ar" ? "أكمل المستوى السابق" : "Pass the previous level") : `${escapeHtml(pick(item.subtitle))}${best !== undefined ? ` · ${escapeHtml(lang() === "ar" ? `أفضل نتيجة ${best}/8` : `best ${best}/8`)}` : ""}`}</small></span></button>`;
  }).join("");
  quizLevelsEl.querySelectorAll(".quiz-level").forEach((button) => {
    button.addEventListener("click", () => startQuiz(Number(button.dataset.level)));
  });
  quizLevelsEl.querySelectorAll(".quiz-level[aria-disabled='false']").forEach((button) => {
    button.addEventListener("keydown", (event) => {
      const unlockedButtons = Array.from(quizLevelsEl.querySelectorAll(".quiz-level[aria-disabled='false']"));
      const index = unlockedButtons.indexOf(button);
      let target = null;
      if (event.key === "ArrowRight") target = (index + (isRtl() ? -1 : 1) + unlockedButtons.length) % unlockedButtons.length;
      if (event.key === "ArrowLeft") target = (index + (isRtl() ? 1 : -1) + unlockedButtons.length) % unlockedButtons.length;
      if (event.key === "Home") target = 0;
      if (event.key === "End") target = unlockedButtons.length - 1;
      if (target !== null) {
        event.preventDefault();
        const next = unlockedButtons[target];
        const targetLevel = Number(next.dataset.level);
        startQuiz(targetLevel);
        window.requestAnimationFrame(() => quizLevelsEl.querySelector(`.quiz-level[data-level="${targetLevel}"]`)?.focus());
      }
    });
  });
}

function renderQuizReview() {
  if (!quizReviewList) return;
  const missed = quizProgress.missed.map((id) => QUIZ_QUESTIONS.find((q) => q.id === id)).filter(Boolean);
  if (missed.length === 0) {
    quizReviewList.innerHTML = `<p class="quiz-review-empty">${escapeHtml(lang() === "ar" ? "لا أسئلة فائتة بعد. أخطاؤك ستظهر هنا تلقائيًا." : "No missed questions yet. Anything you miss will appear here automatically.")}</p>`;
    return;
  }
  quizReviewList.innerHTML = missed.map((q) => `<article class="quiz-review-item"><span class="quiz-review-level">${lang() === "ar" ? `المستوى ${q.level}` : `Level ${q.level}`}</span><h4>${escapeHtml(pick(q.prompt))}</h4><p><b>${lang() === "ar" ? "الإجابة:" : "Answer:"}</b> ${escapeHtml(pick(q.options)[q.answer])}</p><p>${escapeHtml(pick(q.explanation))}</p></article>`).join("");
}

function quizFooter() {
  const level = quizSession?.level || quizLevelView;
  const best = quizProgress.best[level];
  quizScore.textContent = best !== undefined
    ? (lang() === "ar" ? `أفضل نتيجة للمستوى ${level}: ${best}/8` : `Best for level ${level}: ${best}/8`)
    : (lang() === "ar" ? "أفضل نتيجة: —" : "Best: —");
  quizStatus.textContent = lang() === "ar"
    ? `فُتح حتى المستوى ${quizProgress.unlocked} من 4`
    : `Unlocked through level ${quizProgress.unlocked} of 4`;
}

function renderQuiz() {
  if (!quizCard) return;
  renderQuizLevels();
  renderQuizReview();
  quizFooter();
  const meta = levelMeta(quizLevelView);
  const inSession = Boolean(quizSession);
  const finished = Boolean(quizSession?.finished);

  quizResult.hidden = !finished;
  quizExplanation.hidden = true;
  if (!inSession) {
    quizDifficulty.textContent = `${lang() === "ar" ? "المستوى" : "Level"} ${meta.level} · ${pick(meta.name)}`;
    quizCounter.textContent = lang() === "ar" ? "8 أسئلة" : "8 questions";
    quizProgressFill.style.width = "0%";
    quizQuestion.textContent = lang() === "ar" ? "اختر مستوى للبدء." : "Choose a level to begin.";
    quizOptions.innerHTML = "";
    quizStatus.textContent = lang() === "ar" ? `فُتح حتى المستوى ${quizProgress.unlocked} من 4` : `Unlocked through level ${quizProgress.unlocked} of 4`;
    return;
  }

  const sessionMeta = levelMeta(quizSession.level);
  quizDifficulty.textContent = `${lang() === "ar" ? "المستوى" : "Level"} ${sessionMeta.level} · ${pick(sessionMeta.name)}`;
  quizCounter.textContent = lang() === "ar" ? `السؤال ${quizSession.index + 1} من 8` : `Question ${quizSession.index + 1} of 8`;
  quizProgressFill.style.width = `${(quizSession.index / 8) * 100}%`;
  if (finished) {
    quizQuestion.textContent = lang() === "ar" ? "انتهى المستوى." : "Level complete.";
    quizOptions.innerHTML = "";
    const passed = quizSession.score >= 6;
    quizResultScore.textContent = `${quizSession.score} / 8`;
    quizResultTitle.textContent = passed
      ? (lang() === "ar" ? "اجتزت المستوى!" : "Level passed!")
      : (lang() === "ar" ? "تحتاج 6 من 8 للاجتياز" : "You need 6 of 8 to pass");
    quizResultText.textContent = passed
      ? (lang() === "ar"
        ? `نتيجتك ${quizSession.score} من 8. ${quizSession.level < 4 ? "فُتح المستوى التالي." : "أكملت أعلى مستوى."}`
        : `You scored ${quizSession.score} of 8. ${quizSession.level < 4 ? "The next level is unlocked." : "You completed the highest level."}`)
      : (lang() === "ar"
        ? `نتيجتك ${quizSession.score} من 8. راجع الأسئلة الفائتة ثم أعد المحاولة.`
        : `You scored ${quizSession.score} of 8. Review the missed questions and try again.`);
    quizNextLevel.hidden = !(passed && quizSession.level < 4);
    quizStatus.textContent = passed ? (lang() === "ar" ? "تم الاجتياز" : "Passed") : (lang() === "ar" ? "لم يُجتز" : "Not passed yet");
    return;
  }

  const question = currentQuizQuestion();
  const entry = currentQuizEntry();
  quizQuestion.textContent = pick(question.prompt);
  quizOptions.innerHTML = entry.optionOrder.map((originalIndex) => {
    const text = pick(question.options)[originalIndex];
    const selected = quizSession.selected === originalIndex;
    const isCorrect = originalIndex === question.answer;
    const cls = quizSession.checked && selected ? (isCorrect ? "is-correct" : "is-wrong") : "";
    const reveal = quizSession.checked && isCorrect ? "is-correct" : "";
    return `<button class="quiz-option ${cls} ${reveal}" type="button" data-index="${originalIndex}" ${quizSession.checked ? "disabled" : ""}>${escapeHtml(text)}</button>`;
  }).join("");
  quizOptions.querySelectorAll(".quiz-option").forEach((button) => {
    button.addEventListener("click", () => answerQuiz(Number(button.dataset.index)));
  });
  if (quizSession.checked) {
    quizExplanation.hidden = false;
    const correct = quizSession.selected === question.answer;
    quizExplanationText.innerHTML = `<strong>${correct ? (lang() === "ar" ? "إجابة صحيحة." : "Correct.") : (lang() === "ar" ? "إجابة غير صحيحة." : "Not quite.")}</strong> ${escapeHtml(pick(question.explanation))}`;
    quizNext.textContent = quizSession.index >= 7
      ? (lang() === "ar" ? "اعرض النتيجة →" : "See result →")
      : (lang() === "ar" ? "السؤال التالي ←" : "Next question →");
  }
}

function answerQuiz(index) {
  if (!quizSession || quizSession.checked || quizSession.finished) return;
  const question = currentQuizQuestion();
  if (!question) return;
  quizSession.selected = index;
  quizSession.checked = true;
  if (index === question.answer) {
    quizSession.score += 1;
    quizProgress.missed = quizProgress.missed.filter((id) => id !== question.id);
  } else if (!quizProgress.missed.includes(question.id)) {
    quizProgress.missed.push(question.id);
  }
  saveQuiz();
  renderQuiz();
}

function nextQuizQuestion() {
  if (!quizSession || !quizSession.checked) return;
  if (quizSession.index >= 7) {
    quizSession.finished = true;
    const level = quizSession.level;
    const previousBest = Number(quizProgress.best[level]);
    if (!Number.isFinite(previousBest) || quizSession.score > previousBest) quizProgress.best[level] = quizSession.score;
    if (quizSession.score >= 6) {
      quizProgress.unlocked = Math.max(quizProgress.unlocked, Math.min(4, level + 1));
    }
    saveQuiz();
    renderQuiz();
    return;
  }
  quizSession.index += 1;
  quizSession.selected = null;
  quizSession.checked = false;
  renderQuiz();
}

quizNext?.addEventListener("click", nextQuizQuestion);
quizRetake?.addEventListener("click", () => startQuiz(quizSession?.level || quizLevelView));
quizNextLevel?.addEventListener("click", () => {
  const next = (quizSession?.level || quizLevelView) + 1;
  if (next <= 4) startQuiz(next);
});
quizReset?.addEventListener("click", () => {
  quizProgress = defaultQuiz();
  quizSession = null;
  quizLevelView = 1;
  saveQuiz();
  renderQuiz();
});

renderGame();
if (initialParams.get("quiz") === "start") startQuiz(quizLevelView);
else renderQuiz();

/* --------------------------------------------------------------------------
   Mid-page anchors, reduced motion and language changes
-------------------------------------------------------------------------- */
reducedMotionQuery.addEventListener?.("change", () => {
  if (prefersReducedMotion()) {
    heroPlaying = false;
    renderHeroPause();
    pipelineState.playing = false;
    renderPipelineButton();
  }
});

document.addEventListener("mcpforge:langchange", () => {
  syncLangButtons();
  renderHeroPause();
  renderStats();
  updateTourPoster();
  if (tourState.frame) tourState.frame.iframe.title = `${pick(TOUR_PAGES[tourState.page].title)} — ${lang() === "ar" ? "عرض حي" : "live demo"}`;
  applyTourView();
  renderPipelineButton();
  renderPipelineRail();
  selectPipelineStage(pipelineState.stage);
  renderGame();
  renderQuiz();
  applyI18n();
});

const originalTitle = document.title;
function syncDocumentTitle() {
  document.title = lang() === "ar"
    ? "mcpforge — حوّل أي مواصفة OpenAPI إلى خادم MCP حقيقي"
    : originalTitle;
}
syncDocumentTitle();
document.addEventListener("mcpforge:langchange", syncDocumentTitle);
