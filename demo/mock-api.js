/* 在线演示 · 静态 Mock 后端（仅 demo/ 页面使用）
 *
 * 拦截页面发出的 API 请求，用仓库里真实的 data/*.json 与预置的演示数据作答：
 *   GET  /knowledge /formulas /models         → 仓库真实数据
 *   POST /connection/check /connection/ping   → 直接通过（不联网）
 *   POST /spec/hint                           → 与真实后端一致的「计算量型诱饵」提示
 *   POST /run                                 → 分配演示任务号，返回 {id}
 *   GET  /status/{id}                         → 按时间推进 排队 → 出题 → 盲做 → 评审 → 完成
 *   GET  /history  DELETE /history/{id}       → 演示历史（含一条 usable、一条 falseDemo）
 *   GET  /export/{id}                         → 真实导出样例 HTML / 未通过说明页
 *
 * 所有结果都是模拟数据：不请求任何模型接口，不产生任何费用。
 */
(function () {
  "use strict";

  var realFetch = window.fetch.bind(window);
  var DEMO = (window.__ITEMFORGE_DEMO__ = window.__ITEMFORGE_DEMO__ || {});

  /* ---------- 演示连接：直接进入工作台，顶栏显示「演示模式」 ---------- */
  try {
    window.localStorage.setItem(
      "itemforge.connection",
      JSON.stringify({ base_url: "https://demo.local/v1", api_key: "demo-key-local-only" })
    );
  } catch (err) { /* 隐私模式读不了 localStorage：停在连接页，填任意地址都能通过 */ }

  /* ---------- 预载真实知识点 / 公式表 ---------- */
  var KNOWLEDGE = [];
  var FORMULAS = [];
  var ready = Promise.all([
    realFetch("../data/knowledge.json").then(function (r) { return r.ok ? r.json() : []; }).catch(function () { return []; }),
    realFetch("../data/formulas.json").then(function (r) { return r.ok ? r.json() : []; }).catch(function () { return []; })
  ]).then(function (res) {
    KNOWLEDGE = Array.isArray(res[0]) ? res[0] : [];
    FORMULAS = Array.isArray(res[1]) ? res[1] : [];
  });

  /* ---------- 模型池（与 config/models.yaml 默认值一致） ---------- */
  var MODELS = {
    available: ["deepseek-flash", "deepseek-v4-pro"],
    defaults: {
      generate: { model: "deepseek-flash", effort: "high" },
      solve: [
        { model: "deepseek-flash", effort: "low" },
        { model: "deepseek-v4-pro", effort: "low" }
      ],
      review: { model: "deepseek-v4-pro", effort: "high" }
    }
  };

  /* ---------- 与 modules/contracts.computation_heavy_trap 同口径的提示 ---------- */
  var COMPUTE_WORDS = [
    "计算量大", "计算量较大", "计算量很大", "运算量大", "运算量很大", "运算繁琐",
    "计算繁琐", "计算复杂", "过程繁琐", "繁琐计算", "繁琐的运算", "容易算错",
    "易算错", "容易出错", "计算出错", "计算失误", "计算错误", "算错", "粗心",
    "笔误", "硬算", "死算", "暴力计算", "暴力展开", "暴力求解", "纯计算"
  ];
  var REDUCE_COMPUTE_RE = /(?:减少|减低|降低|省去|避免|简化|绕过|摆脱)[^，。；,;\s]{0,8}?(?:计算|运算)/g;

  function computationHeavyTrap(trap) {
    var text = [trap.bait, trap.target_students, trap.expected_wrong_answer]
      .map(function (s) { return String(s || ""); })
      .join(" ")
      .replace(REDUCE_COMPUTE_RE, "");
    return COMPUTE_WORDS.some(function (w) { return text.indexOf(w) !== -1; });
  }

  /* ---------- 默认演示规格：集合的选择题（与第 1 步预填一致） ---------- */
  var DEMO_SPEC = {
    spec_id: "S-001",
    domain: ["集合与逻辑"],
    knowledge_points: ["K-SET-003"],
    required_formulas: [],
    forbidden_patterns: [],
    ability: [],
    difficulty_class: "I-a",
    entry_structure: "narrow_entry",
    information_load: { explicit_conditions: 2, redundant_conditions: 0 },
    trap_spec: {
      bait: "把交集当成并集，或者忘记端点 2 取不到，误选 (1, 2]。",
      target_students: "只背了集合运算口诀、不检查端点开闭的高一学生",
      expected_wrong_answer: "B. (1, 2]",
      correct_path: [
        "解 x²−3x+2<0 得 1<x<2，所以 A=(1,2)",
        "B=(1,+∞)，在数轴上取交集得 A∩B=(1,2)",
        "对照选项，选 A"
      ]
    },
    format: "选择题",
    score: 5
  };

  /* ---------- 演示题目 ---------- */
  var PASS_ITEM = {
    item_id: "Q-001",
    round: 1,
    role: "final",
    statement: "已知集合 $A=\\{x\\mid x^2-3x+2<0\\}$，$B=\\{x\\mid x>1\\}$，则 $A\\cap B=$（　　）\n\nA. $(1,2)$　　B. $(1,2]$　　C. $(1,+\\infty)$　　D. $\\varnothing$",
    conditions: [
      { id: "C1", text: "$x^2-3x+2<0$ 的解集为 $(1,2)$", role: "necessary" },
      { id: "C2", text: "集合 $B=\\{x\\mid x>1\\}$", role: "necessary" }
    ],
    verdict: {
      class: "pass",
      feedback: "题面条件自洽、答案唯一；盲做池中一名模型落入端点陷阱，判定为通过，可导出。",
      evidence: {
        back_substitution: [
          { model: "deepseek-flash", answer_satisfies_conditions: false, violated: "C1" },
          { model: "deepseek-v4-pro", answer_satisfies_conditions: true, violated: null }
        ],
        trap_capture_rate: 0.5
      }
    },
    failures: [],
    novelty_warning: []
  };
  var SOLVING_ITEM = {
    item_id: PASS_ITEM.item_id,
    round: 1,
    role: null,
    statement: PASS_ITEM.statement,
    conditions: PASS_ITEM.conditions,
    verdict: null,
    failures: [],
    novelty_warning: []
  };

  /* 历史样例：usable（陷阱没抓到人） */
  var USABLE_ITEM = {
    item_id: "Q-002",
    round: 1,
    role: "usable",
    statement: "一台数值处理器逐轮更新显示的数值，记第 $n$ 轮显示的数为 $a_n$（$n$ 为正整数）。更新规则如下：\n\nC1：第 1 轮显示的数为 $1$，即 $a_1=1$；\n\nC2：每轮更新时，先将上一轮显示的数乘以 $2$，再加上 $1$，所得结果作为本轮显示的数，即 $a_{n+1}=2a_n+1$。\n\n（1）数列 $\\{a_n\\}$ 是否为等比数列？请用计算结果说明理由。（4 分）\n\n（2）求第 $n$ 轮显示的数 $a_n$，并写出推导过程。（8 分）",
    conditions: [
      { id: "C1", text: "第 1 轮显示的数为 $1$，即 $a_1=1$", role: "necessary" },
      { id: "C2", text: "对每个正整数 $n$，$a_{n+1}=2a_n+1$", role: "necessary" }
    ],
    verdict: {
      class: "trap_dead",
      feedback: "三份报告均避开了规格所述的「忽略常数项 1」错误分支，并给出满足条件的通项；可复核该陷阱在本组报告中未触发。题目数学正确，判定为未达标（可下载）。",
      evidence: {
        back_substitution: [
          { model: "deepseek-flash", answer_satisfies_conditions: true, violated: null },
          { model: "deepseek-v4-pro", answer_satisfies_conditions: true, violated: null }
        ],
        trap_capture_rate: 0
      }
    },
    failures: [],
    novelty_warning: []
  };

  /* 历史样例：falseDemo（条件互相矛盾，不导出） */
  var BAD_ITEM = {
    item_id: "Q-003",
    round: 1,
    role: "falseDemo",
    statement: "（10 分）已知等比数列 $\\{a_n\\}$ 满足以下条件：\n\nC1：$a_1=1$；\n\nC2：公比 $q=2$；\n\nC3：$a_3=5$。\n\n求数列 $\\{a_n\\}$ 的通项公式。",
    conditions: [
      { id: "C1", text: "$a_1=1$", role: "necessary" },
      { id: "C2", text: "公比 $q=2$", role: "necessary" },
      { id: "C3", text: "$a_3=5$", role: "necessary" }
    ],
    verdict: {
      class: "broken_contradiction",
      feedback: "C1、C2 强制推出 $a_3=4$，而 C3 要求 $a_3=5$，题面本身无解，应修订条件后再作为有效题目使用。",
      evidence: { back_substitution: [], trap_capture_rate: null }
    },
    failures: [],
    novelty_warning: []
  };

  /* 历史样例对应的出题规格（载入历史时回填第 1 步） */
  var SPEC_SEQ = {
    spec_id: "S-002",
    domain: ["数列"],
    knowledge_points: ["K-SEQ-012"],
    required_formulas: [],
    forbidden_patterns: [],
    ability: [],
    difficulty_class: "I-c",
    entry_structure: "multi_fork",
    information_load: { explicit_conditions: 2, redundant_conditions: 0 },
    trap_spec: {
      bait: "把递推式 a_{n+1}=2a_n+1 直接当成等比数列，套用 a_n=2^{n-1}",
      target_students: "看到「乘以 2 再加 1」就套等比数列通项的学生",
      expected_wrong_answer: "a_n=2^{n-1}",
      correct_path: [
        "构造 b_n=a_n+1，得 b_{n+1}=2b_n",
        "b_1=2，故 b_n=2^n，a_n=2^n−1"
      ]
    },
    format: "解答题",
    score: 12
  };
  var SPEC_GEO = {
    spec_id: "S-003",
    domain: ["数列"],
    knowledge_points: ["K-SEQ-013"],
    required_formulas: [],
    forbidden_patterns: [],
    ability: [],
    difficulty_class: "I-a",
    entry_structure: "narrow_entry",
    information_load: { explicit_conditions: 3, redundant_conditions: 0 },
    trap_spec: {
      bait: "给出 a_1、公比与 a_3 三条条件，但第三条与前两条推导结果不一致",
      target_students: "不验算 a_3 是否自洽、直接代通项公式的学生",
      expected_wrong_answer: "由 a_1=1、q=2 得 a_n=2^{n-1}，并忽略 a_3=5",
      correct_path: [
        "由 a_1=1、q=2 得 a_3=4，与 C3 的 a_3=5 矛盾",
        "题面条件互相矛盾，无满足全部条件的数列"
      ]
    },
    format: "解答题",
    score: 10
  };

  /* ---------- 运行任务与历史 ---------- */
  var tasks = {};        // id → { id, startedAt, spec, flags, item, live, t0 }
  var liveOrder = [];    // 新任务在前
  var taskSeq = 0;
  var seedSeen = false;

  function pad(n) { return String(n).padStart(2, "0"); }
  function nowIso() {
    var d = new Date();
    return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()) +
      "T" + pad(d.getHours()) + ":" + pad(d.getMinutes()) + ":" + pad(d.getSeconds());
  }

  function computeFlags(models) {
    var gen = (models.generate || {}).model;
    var rev = (models.review || {}).model;
    var solve = (models.solve || []).map(function (m) { return m.model; });
    var uniq = [];
    solve.forEach(function (m) { if (uniq.indexOf(m) === -1) uniq.push(m); });
    var single = uniq.length <= 1;
    return {
      gen_in_pool: solve.indexOf(gen) !== -1,
      review_in_pool: solve.indexOf(rev) !== -1,
      pool_single_model: single,
      cross_model_consistency: single ? "skipped" : (uniq.length === 2 ? "partial" : "ok")
    };
  }

  function ensureSeeds() {
    if (seedSeen) return;
    seedSeen = true;
    var defaults = computeFlags(MODELS.defaults);
    tasks["T-demo-0002"] = { id: "T-demo-0002", startedAt: "2026-12-30T16:42:00", spec: SPEC_SEQ, flags: defaults, item: USABLE_ITEM, live: false };
    tasks["T-demo-0003"] = { id: "T-demo-0003", startedAt: "2026-12-30T16:18:00", spec: SPEC_GEO, flags: defaults, item: BAD_ITEM, live: false };
  }

  function runSummary(t) {
    var it = t.item;
    return {
      task_id: t.id,
      item_id: it.item_id,
      spec_id: (t.spec && t.spec.spec_id) || "S-001",
      state: "done",
      stage: null,
      message: null,
      error: null,
      started_at: t.startedAt,
      finished_at: t.startedAt,
      verdict_class: it.verdict && it.verdict.class,
      role: it.role,
      statement: String(it.statement || "").slice(0, 160),
      novelty_warning: [],
      spec: t.spec
    };
  }

  function historyList() {
    ensureSeeds();
    var out = [];
    liveOrder.forEach(function (id) { if (tasks[id]) out.push(runSummary(tasks[id])); });
    ["T-demo-0002", "T-demo-0003"].forEach(function (id) { if (tasks[id]) out.push(runSummary(tasks[id])); });
    return out;
  }

  function statusPayload(t) {
    var base = { flags: t.flags, error: null };
    if (!t.live) {
      base.state = "done";
      base.stage = null;
      base.message = "跑完了。";
      base.items = [t.item];
      return base;
    }
    var el = Date.now() - t.t0;
    if (el < 1500) {
      base.state = "queued"; base.stage = null; base.items = [];
      base.message = "已排队，等待开始…";
    } else if (el < 3500) {
      base.state = "running"; base.stage = "generate"; base.items = [];
      base.message = "正在生成题面、条件清单与参考答案…";
    } else if (el < 5500) {
      base.state = "running"; base.stage = "solve"; base.items = [SOLVING_ITEM];
      base.message = "盲做模型只拿到题面，正在独立作答…";
    } else if (el < 7500) {
      base.state = "running"; base.stage = "review"; base.items = [SOLVING_ITEM];
      base.message = "评审模型独立求解、回代验证并给出判定…";
    } else {
      base.state = "done"; base.stage = null; base.items = [t.item];
      base.message = "跑完了。";
    }
    return base;
  }

  /* ---------- 响应与导出 ---------- */
  function jsonResp(obj, status) {
    return new Response(JSON.stringify(obj), {
      status: status || 200,
      headers: { "Content-Type": "application/json; charset=utf-8" }
    });
  }

  function htmlResp(text, status) {
    return new Response(text, {
      status: status || 200,
      headers: { "Content-Type": "text/html; charset=utf-8" }
    });
  }

  DEMO.downloadExport = async function (taskId) {
    ensureSeeds();
    var t = tasks[taskId];
    var item = t && t.item;
    var role = item && item.role;
    var file = role === "falseDemo" ? "./notice-export.html" : "./sample-export.html";
    var res = await realFetch(file);
    var text = await res.text();
    var blob = new Blob([text], { type: "text/html;charset=utf-8" });
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = ((item && item.item_id) || "Q-001") + ".html";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 4000);
  };
  DEMO.spec = DEMO_SPEC;

  /* ---------- 第 1 步预填示例（仅在表单为空时执行一次） ---------- */
  var prefilled = false;
  function maybePrefill() {
    if (prefilled) return;
    if (typeof window.applySpecToForm !== "function") return;
    var baitEl = document.getElementById("bait");
    if (!baitEl) return;
    if (baitEl.value.trim()) { prefilled = true; return; }
    try {
      window.applySpecToForm(DEMO_SPEC);
      prefilled = true;
    } catch (err) { /* 预填失败不影响手动填写 */ }
  }

  /* ---------- fetch 拦截 ---------- */
  var KNOWN = ["/knowledge", "/formulas", "/models", "/connection", "/spec", "/run", "/status", "/history", "/export"];

  window.fetch = async function (input, init) {
    var raw = typeof input === "string" ? input : (input && input.url) || String(input || "");
    var path = raw;
    try { path = new URL(raw, window.location.href).pathname; } catch (err) { /* 保持原样 */ }
    var method = String((init && init.method) || (input && input.method) || "GET").toUpperCase();
    var hit = KNOWN.some(function (p) { return path === p || path.indexOf(p + "/") === 0; });
    if (!hit) return realFetch(input, init);

    await ready;

    try {
      if (path === "/knowledge" && method === "GET") {
        setTimeout(maybePrefill, 150);
        return jsonResp(KNOWLEDGE);
      }
      if (path === "/formulas" && method === "GET") return jsonResp(FORMULAS);
      if (path === "/models" && method === "GET") return jsonResp(MODELS);
      if ((path === "/connection/check" || path === "/connection/ping") && method === "POST") {
        return jsonResp({ ok: true, models: MODELS.available.length, available: MODELS.available, defaults: MODELS.defaults });
      }
      if (path === "/spec/hint" && method === "POST") {
        var payload = {};
        try { payload = JSON.parse((init && init.body) || "{}"); } catch (err) { payload = {}; }
        var trap = payload.trap_spec && typeof payload.trap_spec === "object" ? payload.trap_spec : payload;
        var hints = [];
        if (computationHeavyTrap(trap)) {
          hints.push({
            code: "computation_bait",
            text: "该陷阱可能不会被 AI 触发",
            detail: "建议再补一个结构性陷阱方向（如分类不全、隐含条件遗漏）。"
          });
        }
        return jsonResp({ hints: hints });
      }
      if (path === "/run" && method === "POST") {
        ensureSeeds();
        var body = {};
        try { body = JSON.parse((init && init.body) || "{}"); } catch (err) { body = {}; }
        taskSeq += 1;
        var id = "T-demo-" + String(1000 + taskSeq);
        tasks[id] = {
          id: id,
          startedAt: nowIso(),
          spec: body.spec || DEMO_SPEC,
          flags: computeFlags(body.models || MODELS.defaults),
          item: PASS_ITEM,
          live: true,
          t0: Date.now()
        };
        liveOrder.unshift(id);
        return jsonResp({ id: id });
      }
      if (path.indexOf("/status/") === 0 && method === "GET") {
        ensureSeeds();
        var tid = decodeURIComponent(path.slice("/status/".length));
        if (!tasks[tid]) return jsonResp({ detail: "演示里没有这个任务编号" }, 404);
        return jsonResp(statusPayload(tasks[tid]));
      }
      if (path === "/history" && method === "GET") {
        return jsonResp({ runs: historyList() });
      }
      if (path.indexOf("/history/") === 0 && method === "DELETE") {
        ensureSeeds();
        var did = decodeURIComponent(path.slice("/history/".length));
        var gone = tasks[did];
        if (!gone) return jsonResp({ detail: "没有这个历史任务" }, 404);
        delete tasks[did];
        liveOrder = liveOrder.filter(function (x) { return x !== did; });
        return jsonResp({ ok: true, item_id: gone.item.item_id, removed_dir: false, removed_runs: 1 });
      }
      if (path.indexOf("/export/") === 0 && method === "GET") {
        ensureSeeds();
        var eid = decodeURIComponent(path.slice("/export/".length));
        var et = tasks[eid];
        var role = (et && et.item && et.item.role) || "final";
        var file = role === "falseDemo" ? "./notice-export.html" : "./sample-export.html";
        var res = await realFetch(file);
        return htmlResp(await res.text());
      }
      return jsonResp({ detail: "演示接口不存在：" + method + " " + path }, 404);
    } catch (err) {
      return jsonResp({ detail: "演示接口出错：" + (err && err.message ? err.message : err) }, 500);
    }
  };
})();
