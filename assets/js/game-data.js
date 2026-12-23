/* "Forge the core" mission game: four cumulative rules grounded in the real package. */
export const GAME_RULES = [
  {
    id: "one_tool",
    name: { en: "One operation → one strict tool", ar: "عملية واحدة ← أداة صارمة واحدة" },
    detail: {
      en: "No catch-all request tool. Names are sanitized, unique, ≤ 64 characters and stable.",
      ar: "لا أداة طلب شاملة. الأسماء منظّفة وفريدة وطولها 64 حرفًا كحد أقصى وثابتة.",
    },
  },
  {
    id: "honest_annotations",
    name: { en: "Annotations must tell the truth", ar: "يجب أن تقول التعليقات الحقيقة" },
    detail: {
      en: "readOnlyHint describes the method; destructive and idempotent hints follow real semantics.",
      ar: "يصف readOnlyHint الطريقة، وتتبع تلميحات destructive و idempotent الدلالة الحقيقية.",
    },
  },
  {
    id: "strict_validation",
    name: { en: "Validate before upstream", ar: "تحقّق قبل استدعاء الخدمة" },
    detail: {
      en: "Every root schema rejects extra properties, checks required fields, patterns and limits before any network call.",
      ar: "كل مخطط جذر يرفض الخصائص الإضافية ويتحقق من الحقول المطلوبة والأنماط والحدود قبل أي اتصال.",
    },
  },
  {
    id: "verifiable_audit",
    name: { en: "Keep the audit trail verifiable", ar: "أبقِ سجل التدقيق قابلًا للتحقق" },
    detail: {
      en: "Never rewrite hashes or delete entries to hide a change. Restore data, verify, and protect the chain with an external HMAC key when needed.",
      ar: "لا تعد كتابة التجزئات ولا تحذف مدخلات لإخفاء تغيير. استعد البيانات وتحقّق واحمِ السلسلة بمفتاح HMAC خارجي عند الحاجة.",
    },
  },
];

const opt = (id, text, ok, failsRule, feedback) => ({ id, text, ok, failsRule, feedback });
const bi = (en, ar) => ({ en, ar });

export const GAME_MISSIONS = [
  {
    id: "m1",
    ruleIndex: 0,
    chapter: bi("Mission 1 · Foundations", "المهمة 1 · الأساسيات"),
    title: bi("Name the tool", "سمِّ الأداة"),
    brief: bi(
      "The Seed Supply spec declares GET /products/{product_id} with operationId getProduct. Choose the tool the real builder creates.",
      "تعلن مواصفة Seed Supply عن GET /products/{product_id} بمعرّف عملية getProduct. اختر الأداة التي ينشئها الباني الحقيقي.",
    ),
    real: bi(
      "The real catalog contains 13 tools. get_product is one of them: sanitized from getProduct, marked readOnlyHint: true and openWorldHint: true.",
      "يحتوي الكتالوج الحقيقي على 13 أداة. get_product إحداها: مشتقة من getProduct ومعلّمة بـ readOnlyHint: true و openWorldHint: true.",
    ),
    options: [
      opt("a", bi("get_product", "get_product"), true, null, bi("Correct. It is the stable, sanitized name derived from the operation.", "صحيح. هذا هو الاسم الثابت المنظّف المشتق من العملية.")),
      opt("b", bi("request", "request"), false, 0, bi("Blocked by rule 1: a single catch-all request tool is forbidden.", "محجوب بالقاعدة 1: أداة الطلب الشاملة الواحدة ممنوعة.")),
      opt("c", bi("products.get", "products.get"), false, 0, bi("Blocked by rule 1: dots are not a valid sanitized tool name.", "محجوب بالقاعدة 1: النقطة ليست جزءًا صالحًا من اسم أداة منظّف.")),
      opt("d", bi("get_product_or_fallback_request", "get_product_or_fallback_request"), false, 0, bi("Blocked by rule 1: no fallback catch-all names; keep one tool per operation.", "محجوب بالقاعدة 1: لا أسماء بديلة شاملة؛ أداة واحدة لكل عملية.")),
    ],
  },
  {
    id: "m2",
    ruleIndex: 1,
    chapter: bi("Mission 2 · Honest hints", "المهمة 2 · تلميحات صادقة"),
    title: bi("Annotate the cancellation", "علّم عملية الإلغاء"),
    brief: bi(
      "POST /orders/{order_id}/cancel becomes cancel_order. Which tool definition passes rules 1 and 2?",
      "تتحول POST /orders/{order_id}/cancel إلى cancel_order. أي تعريف أداة يجتاز القاعدتين 1 و2؟",
    ),
    real: bi(
      "The real cancel_order has readOnlyHint: false, destructiveHint: true, idempotentHint: false and openWorldHint: true.",
      "الأداة الحقيقية cancel_order لديها readOnlyHint: false و destructiveHint: true و idempotentHint: false و openWorldHint: true.",
    ),
    options: [
      opt("a", bi("cancel_order · readOnlyHint: false, destructiveHint: true, idempotentHint: false", "cancel_order · readOnlyHint: false, destructiveHint: true, idempotentHint: false"), true, null, bi("Correct. The name follows rule 1 and the hints match the POST cancellation semantics.", "صحيح. الاسم يتبع القاعدة 1 والتلميحات تطابق دلالة الإلغاء عبر POST.")),
      opt("b", bi("cancel_order · readOnlyHint: true, destructiveHint: false", "cancel_order · readOnlyHint: true, destructiveHint: false"), false, 1, bi("Blocked by rule 2: calling a state-changing cancellation read-only is a false safety hint.", "محجوب بالقاعدة 2: وصف إلغاء يغيّر الحالة بأنه للقراءة فقط تلميح أمان كاذب.")),
      opt("c", bi("request · destructiveHint: true", "request · destructiveHint: true"), false, 0, bi("Blocked by rule 1: request is a catch-all name, not one tool for this operation.", "محجوب بالقاعدة 1: request اسم شامل وليس أداة لهذه العملية.")),
      opt("d", bi("cancel-order · readOnlyHint: false, destructiveHint: true", "cancel-order · readOnlyHint: false, destructiveHint: true"), false, 0, bi("Blocked by rule 1: the name is not sanitized to the stable underscored form.", "محجوب بالقاعدة 1: الاسم غير منظّف إلى الصيغة الثابتة بشرطة سفلية.")),
    ],
  },
  {
    id: "m3",
    ruleIndex: 2,
    chapter: bi("Mission 3 · Guard the call", "المهمة 3 · احمِ الاستدعاء"),
    title: bi("Send a call that passes validation", "أرسل استدعاءً يجتاز التحقق"),
    brief: bi(
      "You need to create an order. Its real schema requires body.user_id matching usr_NNNN, 1–10 items with product_id and quantity, and no extra properties. Which call passes all three rules?",
      "تحتاج إلى إنشاء طلب. مخططه الحقيقي يتطلب body.user_id بصيغة usr_NNNN، ومن 1 إلى 10 عناصر فيها product_id و quantity، وبلا خصائص إضافية. أي استدعاء يجتاز القواعد الثلاث؟",
    ),
    real: bi(
      "The strict schema accepts {body:{user_id:'usr_0001',items:[{product_id:'prd_0001',quantity:2}]}}. The real demo call creates ord_0073.",
      "المخطط الصارم يقبل {body:{user_id:'usr_0001',items:[{product_id:'prd_0001',quantity:2}]}}. استدعاء العرض الحقيقي ينشئ ord_0073.",
    ),
    options: [
      opt("a", bi("create_order · {body:{user_id:'usr_0001', items:[{product_id:'prd_0001', quantity:2}]}}", "create_order · {body:{user_id:'usr_0001', items:[{product_id:'prd_0001', quantity:2}]}}"), true, null, bi("Correct. The operation name, nested body, required fields and types all pass.", "صحيح. اسم العملية والجسم المتداخل والحقول المطلوبة والأنواع كلها تجتاز.")),
      opt("b", bi("create_order · {user_id:'usr_0001', items:[{product_id:'prd_0001', quantity:2}]}", "create_order · {user_id:'usr_0001', items:[{product_id:'prd_0001', quantity:2}]}"), false, 2, bi("Blocked by rule 3: create_order requires the request body under the body key.", "محجوب بالقاعدة 3: تتطلب create_order جسم الطلب تحت المفتاح body.")),
      opt("c", bi("create_order · {body:{user_id:'usr_0001', items:[{product_id:'prd_0001', quantity:2}], priority:'rush'}}", "create_order · {body:{user_id:'usr_0001', items:[{product_id:'prd_0001', quantity:2}], priority:'rush'}}"), false, 2, bi("Blocked by rule 3: additionalProperties is false, so priority is rejected before any upstream call.", "محجوب بالقاعدة 3: القيمة additionalProperties هي false، لذا يُرفض priority قبل أي استدعاء.")),
      opt("d", bi("request · {body:{user_id:'usr_0001', items:[{product_id:'prd_0001', quantity:2}]}}", "request · {body:{user_id:'usr_0001', items:[{product_id:'prd_0001', quantity:2}]}}"), false, 0, bi("Blocked by rule 1: even valid arguments do not make a catch-all tool acceptable.", "محجوب بالقاعدة 1: حتى الوسائط الصالحة لا تجعل أداة شاملة مقبولة.")),
    ],
  },
  {
    id: "m4",
    ruleIndex: 3,
    chapter: bi("Mission 4 · Trust the trail", "المهمة 4 · ثق بالأثر"),
    title: bi("Repair the audit chain honestly", "أصلح سلسلة التدقيق بأمانة"),
    brief: bi(
      "audit-verify reports: line 3 — hash mismatch (entry was modified). What action satisfies all four rules?",
      "يبلغ audit-verify: السطر 3 — عدم تطابق التجزئة (عُدّل المدخل). أي إجراء يحقق القواعد الأربع؟",
    ),
    real: bi(
      "The real verifier detects the modified line 3. Restoring the entry makes the chain verify again; an HMAC key stored outside the log makes whole-file rewrites much harder.",
      "يكشف المتحقق الحقيقي السطر 3 المعدّل. استعادة المدخل تجعل السلسلة تتحقق مجددًا؛ ومفتاح HMAC المحفوظ خارج السجل يجعل إعادة كتابة الملف كله أصعب بكثير.",
    ),
    options: [
      opt("a", bi("Restore line 3 from the known-good record, run audit-verify again, and keep an external HMAC key for stronger evidence.", "استعد السطر 3 من السجل السليم المعروف، وشغّل audit-verify مجددًا، واحفظ مفتاح HMAC خارجيًا لإثبات أقوى."), true, null, bi("Correct. You repaired the data without rewriting the chain or hiding the event, and used the optional HMAC guard.", "صحيح. أصلحت البيانات دون إعادة كتابة السلسلة أو إخفاء الحادث، واستخدمت حماية HMAC الاختيارية.")),
      opt("b", bi("Recompute every later hash so the modified line 3 verifies cleanly.", "أعد حساب كل التجزئات اللاحقة كي يتحقق السطر 3 المعدّل بنجاح."), false, 3, bi("Blocked by rule 4: rewriting the chain hides tampering and destroys the evidence.", "محجوب بالقاعدة 4: إعادة كتابة السلسلة تخفي العبث وتدمّر الدليل.")),
      opt("c", bi("Delete entry 3 and renumber the log.", "احذف المدخل 3 وأعد ترقيم السجل."), false, 3, bi("Blocked by rule 4: audit-verify detects removed existing entries too.", "محجوب بالقاعدة 4: يكشف audit-verify المدخلات الموجودة المحذوفة أيضًا.")),
      opt("d", bi("Turn off audit logging, call the tool again, and request with the catch-all request tool.", "أوقف تدقيق السجل، واستدعِ الأداة من جديد باستخدام الأداة الشاملة request."), false, 3, bi("Blocked by rules 1 and 4: a catch-all tool is forbidden and disabling audit removes accountability.", "محجوب بالقاعدتين 1 و4: الأداة الشاملة ممنوعة وتعطيل التدقيق يزيل المساءلة.")),
    ],
  },
];
