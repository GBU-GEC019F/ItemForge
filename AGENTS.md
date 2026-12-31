# AGENTS.md — 炼题工坊 ItemForge

> 这是写给在本仓库写代码的 AI 的施工图。
> 设计思路与取舍看 `docs/architecture.md`，本文件只管"做什么、不许做什么、怎么算做完"。

---

## 1. 这个项目是什么

给一份结构化的"出题要求"，生成一道高中数学题；让多个模型在看不到答案的前提下各做一遍；再由评审环节独立解一遍、把模型答案代回题目条件检查，最后给出判定：这道题是好的，还是坏的，坏在哪一条条件上。

三个步骤：**生成 → 盲解 → 评审**。

---

## 2. 本次范围（重要，先看这一节）

### 要做

- 读一份人工填好的规格 JSON
- 生成题面、条件清单、参考答案、解题步骤
- 调用多个模型盲解，记录轨迹与消耗
- 独立解 + 回代验证 + 八分类判定
- 每道题落一份日志

### 不做（明确不做，不要顺手实现）

- 画图工具
- 指纹库、真题库硬判重（只保留 A3 的撞题软告警：结果卡与历史展示，不自动打回、不改判定）
- 难度分位合成、难度打分
- 整卷组卷、排版、导出 PDF
- 自动批改

自动重出（2026-12-18 增，唯一例外）：判定为「题面级/范围级」问题（`broken_contradiction` /
`broken_ambiguous` / `broken_out_of_scope`）时带着 `verdict.feedback` 自动重出，最多 3 轮；
`pass` 与规格/质量类（`too_easy` / `too_hard` / `trap_dead` / `subquestions_unrelated`）立即停——规格没变，让 A3 重出也白烧
（`run.py` 的 `run_rounds`；命令行仍按 `--round/--feedback` 手动重跑）。每轮快照写
`out/<item_id>/rounds/r{n}.json`，`role` 三态：`final`（通过）、`falseDemo`（错题：`broken_contradiction` /
`broken_ambiguous`，不可下载）、`usable`（题目正确但未达标：`too_easy` / `too_hard` / `trap_dead` /
`broken_out_of_scope` / `subquestions_unrelated`，**可下载**）。`/status` 的 `items` 按轮返回全部 attempts；HTML 导出允许所有
非错题（`contracts.DOWNLOADABLE_CLASSES`），错题才返回说明页。

诱饵提示（2026-12-18 增）：`config/bait_lexicon.yaml` 维护「计算量型」诱饵词表（内部规则）。
命中时 `POST /spec/hint` 给前端出题简报返回一行提示「该陷阱可能不会被 AI 触发」（纯展示，不进 feedback）；
出题时保留原诱饵并额外要求 A3 新增一个结构性主陷阱（`contracts.extra_trap_guidance`）；A5 判定时
命中且陷阱捕获率为 0 → 按 `trap_dead` 而非 `too_easy` 处理。

规格是人工填的，不是程序生成的。约束集也是人工给的。

如果你觉得某个"不做"的东西很重要，停下来问人，不要自己加。

---

## 3. 技术栈与调用方式

- Python 3.12+，`openai` 库（OpenAI 兼容接口）
- `base_url`：`https://ailab.gbu.edu.cn/v1`
- API Key 从环境变量读：`OPENAI_API_KEY` 或 `GBU_AILAB_API_KEY`；`modules/llm.py` 启动时会自动读仓库根目录的 `.env`
- **本地调试先处理 key，再动手写代码**：
  - 有 key 就写进仓库根目录 `.env`，一行 `OPENAI_API_KEY=sk-...`。`.env` 在 `.gitignore` 里，不会被提交；
  - **没有 key 就停下来问带你的人要**，不要自己在代码里写死，不要提交到仓库，也不要因为没 key 就把调用改成假的；
  - 乌班图/system Python 不能直接 `pip install`（PEP 668），先建虚拟环境：`python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`；
  - 拿到 key 后先跑一条自检，确认 key 通、effort 走哪条通道、token 怎么给：`.venv/bin/python -m modules.llm --model gpt-6-astra --effort high`。看到 `usage` 和 `effort_channel` 再往下写。
- **模型名不要写死在代码里**，从 `config/models.yaml` 读

模型池不在代码里，全在 `config/models.yaml`。字段含义以该文件的注释和 `modules/contracts.py` 为准，
这里只记三条不能变的规则：

- 三个角色（出题 / 解题池 / 评审）由使用者选，默认值在 `defaults` 段；
- 解题池 2–4 个，两两**按 (模型, 档位)** 不能重复；出题与评审**按模型**不能相同（换档位不算不同）；
- `pool_version` 不手写，由整份生效配置哈希派生（含档位），配置一变历史数据自动不可比。

模型可能会换，代码只认配置。某个模型调不通时跳过它并记录原因，不要让整条流程崩掉。

**端点有三条硬事实**（2026-12-05 实测，详见 `docs/architecture.md` §2.4 末节），实现时照此走、别再试：

1. `gpt-6-*` 只支持 `openai-response` 协议，`chat/completions` 直接 400 → 统一走 `/v1/responses`；
2. 该接口强制 `stream: true`，不给流式会报 `Stream must be set to true`；
3. **`max_output_tokens` 被忽略** → token 预算只能客户端自己掐（流式累加、超了断流），effort 走 `reasoning: {effort}` 对象。

---

## 4. 目录与归属

```text
itemforge/
├── run.py                  # B
├── AGENTS.md               # 本文件
├── README.md               # E
├── config/models.yaml      # B
├── data/
│   ├── formulas.json       # C
│   └── knowledge.json      # C
├── spec/
│   ├── spec_schema.json    # A
│   └── S-001.json ~ S-003.json
├── modules/
│   ├── llm.py              # B（公共层）模型调用、usage、effort 通道、提示词渲染
│   ├── runlog.py           # B（公共层）jsonl 日志、原子写盘
│   ├── contracts.py        # B（公共层）字段校验、配置校验、pool_version 派生
│   ├── a2.py               # C
│   ├── a3.py               # C
│   ├── a4.py               # D
│   └── a5.py               # D
├── prompts/
│   ├── a3_generate.md      # C
│   ├── a4_solve.md         # D
│   └── a5_review.md        # D
├── examples/               # E
├── web/
│   ├── app.py              # B（FastAPI 服务）
│   └── index.html          # A（单页界面）
├── docs/architecture.md    # A（从课程目录同步，不要改）
└── out/                    # 运行时产物，不提交
    ├── Q-001/
    │   ├── constraints.json        # a2 产出
    │   ├── item.json               # a3 产出
    │   ├── solve_<model>_<effort>.json
    │   ├── failures.json           # 仅当有模型失败时出现
    │   ├── verdict.json
    │   └── run.log.jsonl           # 一题一份，只追加
    └── _batch/<run_id>.json        # 一批题的汇总
```

`modules/` 下 `llm.py`、`runlog.py`、`contracts.py` 是公共层，**归 B，C 和 D 只 import 不改**。
`a2`~`a5` 一律「输入 dict、输出 dict」，不读写文件、不建目录——落盘只有 `run.py` 干。

只改自己名下的文件。要改别人的文件，先在群里说一声。

### ⚠️ `a2`~`a5` 目前是桩（2026-12-05）

四个模块里现在是 B 写的 **STUB**：函数签名、入参出参、字段名全按最终契约，
但**不调模型**、返回固定的假数据。目的是让 `python run.py --step all` 现在就能从头跑到尾，
C 和 D 交件时只换函数体，不用先搭 IO。

- 桩文件首行都写了 `⚠️ 这是 STUB`，并标了归属人；
- **实现时整文件替换**，不要在桩上打补丁，也不要把 `_stub: true` 留在产物里；
- `a4.py` 的 `_assert_blind`、`a5.py` 的 `_assert_untrusted` **不是桩，是 §6 的硬性不变式，替换时不要删**；
- 桩跑出来的 `out/` 全是假数据，不能进 `examples/`，也不能写进报告。

---

## 5. 数据契约

字段名必须与这里一致，不要自创别名。完整定义见 `docs/architecture.md` §3。

### 规格 spec

由 A 人工填写，程序只读不写。至少包含：

```jsonc
{
  "spec_id": "S-001",
  "domain": ["数列"],
  "knowledge_points": ["K-SEQ-012"],
  "required_formulas": ["F-SEQ-004"],
  "forbidden_patterns": ["..."],
  "ability": ["迁移"],
  "difficulty_class": "I-c",
  "trap_spec": {
    "bait": "...",
    "expected_wrong_answer": "...",
    "correct_path": ["...", "..."]
  }
}
```

走错路会违反哪条条件**不在规格里写**，由 A5 把错误答案代回题目实测，写进 `verdict.evidence.back_substitution[].violated`。

### 题目 item.json

```jsonc
{
  "item_id": "Q-001",
  "spec_id": "S-001",
  "statement": "完整题面",
  "conditions": [
    { "id": "C1", "text": "条件内容", "role": "necessary" }
  ],
  "reference_answer": "...",
  "reference_solution": ["第一步", "第二步"]
}
```

`conditions[].id` 是后续所有验证的锚点，必须有且唯一。

### 盲解 solve_<model>_<effort>.json

`effort` 为 null 时文件名省略后缀（`solve_gpt-6-luna.json`）。不这样分开，同模型两个档位会互相覆盖。

```jsonc
{
  "item_id": "Q-001",
  "model": "gpt-6-sol",
  "pool_version": "P-a3f2c8d1",
  "reasoning_effort": "high",
  "answer": "...",
  "confidence": "medium",
  "first_reaction": "...",
  "path": ["...", "..."],
  "stuck_at": null,
  "contradiction": null,
  "conditions_used": ["C1"],
  "truncated": false,
  "verdict": "solved",
  "usage": { "steps": 1, "tool_calls": 0, "tokens_in": 0, "tokens_out": 0 }
}
```

- `verdict` 只能是 `solved` / `unsolved` / `timeout`。
- `truncated` 单独一个布尔：**流式累加，超 `budget.max_tokens` 立刻断流**，记 `truncated: true` + `verdict: timeout`，统计时单列。
  这才是预算，事后统计只是记账。**预算给小了不等于模型不会做。**
  客户端已经这么做了（`llm.chat_json` 返回 `data={}` + `meta.truncated=True`），a4 拿到就直接记 timeout，别去解析空 data。
- 时间维度另走 `wall_clock_s`：`chat_json(timeout_s=budget["wall_clock_s"])`，靠传输层强制中断——端点不会自己停。
- `reasoning_effort` 必须留：没有它，三个月后不知道这份报告来自哪一档。
- `usage` 就这四个字段。耗时和 reasoning token 写日志行，不进这里。
- `pool_version` 由生效配置哈希派生，不手写。
- **答案记法要在 `a4_solve.md` 里钉死**：通项写 `a_n`，不要写 `a(n)`，不要加 `$`。
  捕获率是子串比对，记法不统一就系统性漏判，好题会被误判成 `trap_dead`。
  这比让匹配器去猜 LaTeX 等价形式可靠得多。

### 判定 verdict.json

```jsonc
{
  "item_id": "Q-001",
  "round": 1,
  "class": "pass",
  "evidence": {
    "independent_solve": "...",
    "back_substitution": [
      { "model": "gpt-6-sol", "answer_satisfies_conditions": false, "violated": "C2" }
    ],
    "trap_capture_rate": 0.33,
    "trap_self_heal_rate": 0.0
  },
  "route_to": "store",
  "flags": {
    "gen_in_pool": false,
    "review_in_pool": false,
    "pool_single_model": false,
    "cross_model_consistency": "ok"
  },
  "elapsed_s": 182.4,
  "feedback": "..."
}
```

`class` 只能是这七个之一，不许自创：

`pass` / `broken_contradiction` / `broken_ambiguous` / `broken_out_of_scope` / `subquestions_unrelated` / `too_easy` / `too_hard` / `trap_dead`

`subquestions_unrelated`（前后设问无关，2026-12-20 增）：**仅限多问（≥2 个设问）的解答题**——题目数学正确、能做、可下载（`usable`），只是各问缺少引导关系；判据看"前问有没有引导后问思考"（共享中间量/结论不是必要条件，共享某一步、某一路径、同一个坑也算引导），**不要过于严格**（3 问时允许 (1)(2) 独立，只要 (1)(2) 合起来共同引导 (3) 仍算有引导）。**质量类优先于难度类**（同时支持 `too_easy` 等时判本类）；`ROUTE_TO` → `a3`；**不自动重出**；`feedback` 写明哪几问缺少引导、前问为何没帮到后问。

`route_to` 由 `class` 查表得出，不让模型自己说（表在 `modules/contracts.py` 的 `ROUTE_TO`）。

`flags` 与 `elapsed_s` 由 `run.py` 填，不是评委模型的产出：

| 字段 | 含义 |
|---|---|
| `gen_in_pool` | 出题模型也在解题池里；放行但结果页要说明局限 |
| `review_in_pool` | 评审模型也在解题池里；同上 |
| `pool_single_model` | 池里全是同一个模型 |
| `cross_model_consistency` | `ok`（池 ≥3 且非单一模型）/ `partial`（池只有 2 个）/ `skipped`（池全同一模型） |

**为什么池为 2 只能标 partial**：两个模型都错，说明不了「多个模型错在同一处」，那需要至少三个。

### 捕获率与自愈率：代码算，不经模型

这两个数会写进报告，所以规则先钉死。让模型报比例，它会给一个看着合理的假数。

**归一化**（比对前两边都做）：去空格、去 `$`、去 `\left` `\right`、`^{x}` 与 `^x` 统一、Unicode 上下标转 ASCII。

**匹配**：把归一化后的期望错答与报告里的 `answer` 全文、`path` 每一条分别做子串比对。
期望错答取 `spec.trap_spec.expected_wrong_answer`；该字段选填，留空时回退用出题模型写在
`item.trap_check.wrong_answer` 里的自拟错答（见 `prompts/a3_generate.md`）。

| 情况 | 记法 |
|---|---|
| 最终 `answer` 命中 | `captured = true` |
| 仅 `path` 命中、最终答对 | `captured = true`，且计入 `self_healed` |
| 都没命中 | `captured = false` |
| 规格 `expected_wrong_answer` 为空、`item.trap_check.wrong_answer` 也为空 | 该题 `trap_capture_rate = null`，不参与均值 |

```text
trap_capture_rate   = captured 数 / 有效模型数
trap_self_heal_rate = self_healed 数 / captured 数
```

`captured` 数为 0 时自愈率写 `0.0`，不写 `null`——分母为零不是数据缺失，是真的没抓到。

实现只有一个：`modules/contracts.py` 的 `capture_stats()`。a5 直接调用，**不许在别处再写一套**，
否则报告、页面、日志三处数字对不上，且没人能判断哪个是对的。

---

## 6. 五条硬性不变式

这几条一旦破了，整个产品的证据链就作废，不是"影响体验"那么轻。

**① 盲解只能拿到题面。**
`a4.py` 里必须有显式检查：若入参包含 `spec`、`reference_answer` 或 `reference_solution`，直接抛异常。不要降级成警告，不要注释掉。
做法：`solve_pool(statement)` 只收题面字符串，连 item 都拿不到；`solve_blind(payload)` 若收到 dict，键里出现 `spec / spec_id / reference_answer / reference_solution / trap_spec / conditions / forbidden_patterns` 任一，抛 `BlindLeakError`（继承 `modules/contracts.py` 的 `InvariantError`）。有人图省事把整个 `item.json` 传进来，就死在这一步。

**② 运行时提示词必须自包含。**
`prompts/*.md` 在运行时发出去，模型看不到仓库里的任何文件。里面出现"参考架构文档""见 docs/"这类话就是错的。

**③ 评审不许信任 `reference_answer`。**
它是待验证对象，不是基准答案。A5 必须自己独立解一遍。
做法：`review_item` 拼提示词走白名单（`statement` / `conditions` / `subquestions` + spec 的 `trap_spec` / `forbidden_patterns` / `difficulty_class` + 各份报告），拼完断言提示词里没有参考答案。
**断言只查字段名和标记块，不做全文子串比对**——参考答案是 `"2"` 这种短串时，子串比对在任何含 2 的文本里都命中，会天天误报。短答案（少于 8 字符）跳过子串比对。

**④ 超时不并进答错。**
`timeout` 和 `unsolved` 是两件事，混在一起就丢了"时间管理"这个维度。

**⑤ 消耗只用于难度，不进入质量评分。**
token 数不是"题目好不好"的指标。用它做质量奖励，系统会朝"对 AI 难"的方向演化，产出人类看着莫名其妙的题。

---

## 7. 工程流程

```text
1. git pull --rebase              # 同步
2. git switch -c feat/<模块>       # 默认开分支，不用问
3. 读文档对应章节，复述接口，等人确认
4. 写代码，只改自己名下的文件
5. 自测，把生成的 JSON 贴出来
6. git add . && git commit -m "feat(a3): 增加出题模块"
7. git switch main && git pull --rebase
8. git merge feat/<模块> && git push
```

- **默认在分支上干活。** 一件小事一个分支，活不过两天。半成品烂在自己分支上，不会把别人卡住。
- **谁开谁合，不经过别人。** 不走 PR，也不需要谁批准。
- 合之前一定先 `git switch main && git pull --rebase`，保证 main 是最新的。
- 冲突自己解。解不了就把两边的代码贴到群里问，不要硬猜一个版本留下。
- **不要 `push -f`。** 会覆盖别人的提交，git 里找不回来。
- 只改自己名下的文件。要改别人的文件，先在群里说一声。
- 改共享文件（`run.py`、`models.yaml`、`spec_schema.json`、`docs/`、`AGENTS.md`）前先打招呼。
- 合完在群里说一句"我合了 a3"。别人 `pull` 之前别动同一个文件。

`.gitignore` 至少包含：

```gitignore
out/
__pycache__/
.env
*.key
```

---

## 8. 验收标准

`python run.py` 跑完，同时满足：

- [ ] 不报错跑完，三道题各产出完整文件
- [ ] 好题判 `pass`
- [ ] 坏题判 `broken_contradiction` 或 `broken_ambiguous`，且 `violated` 指得出条件编号
- [ ] `usage` 里有真实 token 数与调用次数
- [ ] 盲解记录里有非空的 `path` 和 `first_reaction`

最后一条容易被忽略：如果模型不给过程只给答案，难度和陷阱的证据就全没了。

---

## 9. 写代码时容易犯的错

| 错误 | 后果 |
|---|---|
| 把三个步骤耦合成一个函数 | 没法单独调试，也没法只跑其中一步 |
| 失败时清空 `out/` 目录 | 已生成的证据全丢，无法复查 |
| 一个模型挂了让整批失败 | 其他模型的数据本来是可以用的 |
| 提示词里写"参考上面的规格" | 模型看不到上下文，会瞎猜 |
| 把 `reference_answer` 当正确答案传进评审 | 评审变成自我确认，坏题永远判不出来 |
| 自己加一个"难度分"字段 | 超出范围，且会把质量算歪 |
| 在页面里复制一份判定逻辑 | 命令行和页面结论会不一致，而且没法排查 |

---

## 10. 展示层（Web 界面）

给不懂终端的人用。不是核心链路的一部分，判定逻辑一行都不复制，只调用 `modules/` 里已有的函数。

**前置**：生成 → 盲解 → 评审能跑通、字段名冻结之后才开工。

### 技术

- 一个 FastAPI 进程，同时托管页面和接口
- 不引入 npm、React、Vite 或任何构建步骤
- 页面 = `web/index.html` + 原生 fetch
- 运行状态用后台线程 + 内存字典；任务索引落本地 SQLite（`web/store.py` → `out/itemforge.db`），不引入 Redis、Celery
- 网页每次提交以服务端 UUID 任务号分配 `out/_tasks/<task_id>/`；逻辑题号不变，台账保存产物目录、状态、时间、判定类别、模型阵容。CLI 保持 `out/<item_id>/`。服务重启后从库恢复历史，未结束的任务标为失败/中断，不伪装成仍在运行；
  老版本没有台账的 `out/Q-*` 会在启动时补录为 `H-<item_id>` 历史记录，只补录没有任何旧目录引用的题；已有台账就地兼容，不迁移旧产物

### 接口

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/` | 返回 index.html |
| GET | `/models` | 返回 `available` 与 `defaults`，给三个下拉用 |
| GET | `/knowledge` | 返回 `data/knowledge.json` 的条目（`kp_id` / `name` / `domain`），给知识点下拉用 |
| GET | `/formulas` | 返回 `data/formulas.json` 的条目（`formula_id` / `latex`），给「必用公式」勾选用 |
| POST | `/spec/hint` | 出题简报轻提示：收 `{bait, target_students, expected_wrong_answer}`（或 `{trap_spec}`），命中计算量型诱饵词表返回 `{hints:[{code, text, detail}]}`；只展示，不进 feedback、不影响判定 |
| POST | `/connection/check` | 首页「开始使用」用：收 `{base_url, api_key}`，调端点 `/models` 验证连通并把返回的模型 id 写回 `config/models.yaml` 的 `available`（必要时补合法 `defaults`，保留注释）；返回 `{ok, models, available, defaults}`；不耗推理额度 |
| POST | `/connection/ping` | 轻量探活（主界面顶栏每 30 秒调一次）：收 `{base_url, api_key}`，只调端点 `/models` 判连通（超时 5 秒），**无副作用**（不改 yaml、不调模型）；返回 `{ok, models}`，失败 400 `{detail}`（中文类别，不回显 key） |
| POST | `/run` | 接收 `{spec, models, connection?}`，校验后启动运行，立刻返回任务 id |
| GET | `/status/{id}` | 当前进度；同时返回软标记；`items` 为全部轮次（含 `round` / `role: final|falseDemo|usable`）；服务重启后可从台账恢复 |
| GET | `/history` | 本地台账列表：`{runs:[{task_id,item_id,spec_id,state,verdict_class,role,started_at,finished_at,statement,spec}]}`；`spec` 是当时的完整出题要求，载入历史时回填第 1 步表单（知识点、公式、诱饵、条件条数、题型分值、难度、能力等），按开始时间倒序，最多 50 条 |
| DELETE | `/history/{id}` | 仅删除所选任务记录，独立产物移入 `out/.trash/` 以便恢复；共享旧目录仍被其它历史记录引用时保留文件；运行中任务返回 409，不合法路径返回 400。返回 `{ok, task_id, item_id, removed_dir, trashed, trash_path, removed_runs, shared_legacy}` |
| GET | `/export/{id}` | 下载题目：单文件 HTML（题目+图｜答案，Markdown 渲染，可复制）。凡 `DOWNLOADABLE_CLASSES`（`pass` / `too_easy` / `too_hard` / `trap_dead` / `broken_out_of_scope` / `subquestions_unrelated`）均可下载并标明判定；仅 `broken_contradiction` / `broken_ambiguous` 返回「未通过，不导出」说明页 |
| GET | `/export/md/{id}` | 旧版 Markdown 导出（兼容保留） |

`/knowledge` 与 `/formulas` 是界面要求的补齐：§10「界面」要求知识点下拉读 `data/knowledge.json`，
但接口表原先没有对应路径。`web/index.html` 已按这两个路径实现，后端要改路径先跟 A 说一声，
页面顶部注释里写明了它对后端的全部字段期望。

`POST /run` 的 `models` 就是 §2.4 那三段：`{generate: {model, effort}, solve: [{model, effort}...], review: {model, effort}}`。
后端必须再跑一遍硬校验（池 2–4、按 (模型,档位) 不重复、出题≠评审），前端标红只是体验，后端才是防线。
校验通过后把当次配置快照写进 `out/_tasks/<task_id>/config.yaml`，**不回写仓库里的 `models.yaml`**。

**`connection`（首页填的 URL + key，2026-12-17 增）**：
发布版不带 `.env`，凭据由使用者在网页首页填写，不落盘、不进版本库。流程是——
1. 首页收 `{base_url, api_key}` → 调 `POST /connection/check`；通过后前端把它们存在浏览器内存/本地存储，
   随每次 `POST /run` 一起带上（字段 `connection`）。
2. 后端用 `contracts.normalize_connection()` 校验形状（只收这两个键，`base_url` 必须 `http(s)://`），
   规范化结果放 `cfg["connection"]`，传给 `LLMClient`。**不混进 `cfg["api"]`、不写进快照、不进 `pool_version`**。
3. 优先级：前端 `connection` > `.env`/环境变量 > `config/models.yaml`。`connection` 留空就回退到 `.env`，
   所以本机开发和命令行照旧能跑，不必填首页。
4. 密钥绝不回显：`/connection/check` 和所有日志只报"能不能连/错误类别"，不输出 key 本体。
   快照 `config.yaml` 里没有 key 字段。前端设置页由 A 负责；B 只保证这套接口契约。
5. 模型列表随端点自动同步（2026-12-18 增）：`/connection/check` 通过后，`config/models.yaml`
   的 `available` 按该端点实际返回的模型 id 重写（排序去重）；若当前 defaults 里的模型不在新列表，
   自动拼一套合法默认（出题≠评审、解题池 2–4、按 (模型,档位) 不重复）。`api`/`budget` 段与注释不动。
   前端随后 `GET /models` 拿到的就是该端点真实可用的模型，用户直接选。
6. 顶栏连接标签随探活刷新（2026-12-18 增）：主界面每 30 秒调一次 `POST /connection/ping`（浏览器标签页隐藏时跳过），
   成功显示「端点已连接」、失败显示「端点未连通」（悬停 title 显示原因）、读不到后端显示「服务未连接」。
   探活无副作用（不改 yaml、不调模型），超时 5 秒，不与上一次探活重叠。
7. 数学排版（2026-12-20 增）：题面、条件、参考解、盲解路径等要展示的数学内容，A3/A4 提示词统一要求用 `$...$` 行内定界符（独立行用 `$$...$$`）+ LaTeX 命令（`\vec{}`、`\frac{}{}`、`\sqrt{}`），**不许用 Unicode 组合符**（`⃗`/`̂`/`¯`）或纯文本上下标（`S2n`）。
   - 定界符选 `$` 而非 `\(\)`：`normalize_answer()` 会剥 `$`，捕获率/文本核查不受影响；`\(` 不剥，会污染匹配。
   - 多位指数仍写 `2^(n-1)` 不写 `2^{n-1}`（后者归一化成 `2^n-1`，与规格 `^(n-1)` 失配）。
   - 模型常在 JSON 字符串里漏转义反斜杠（`\vec`），`llm._repair_latex_escapes()` 在严格解析失败后兜底修复，合法 JSON 不走该分支。
   - 前端/导出模板的 KaTeX 渲染支持 `$$`/`\[`/`\(/$` 及裸 LaTeX 片段；渲染层不必改，问题在提示词侧。
8. 开发者暗号（2026-12-20 增，B 后端）：`connection` 的 `base_url` 与 `api_key` **都写 `admin`**（忽略大小写/空白）
   即视为本机开发者，后端改用本机 `.env`（按 `api.api_key_env` 取 key）+ `config/models.yaml` 的 `api.base_url`，
   等价于命令行不带 connection 运行。三个入口（`/connection/check`、`/connection/ping`、`/run`）统一走
   `web/app.py:_resolve_connection` 解析；前端表单对 `admin/admin` 跳过 URL 形状校验，其它字段校验不变。没有 `.env` 或没配 key 时 key 为空，
   沿用既有报错（check/ping 的「请填写端点 URL 和密钥」、run 的 ConfigError），不另开反馈、不回显 key。
   只识别「两者同时为 admin」，单个写 admin 仍按普通连接形状校验（base_url 必须 http(s)://）。
9. A3 命题提示词（2026-12-20 增）：A3 以「资深高考数学命题教研员」视角命题，先审规格定立意与问题链，
   再逆向埋陷阱、落条件、成文验算；新增好题/平庸题分界与多问问题链、陷阱质量自查。
   这些是工艺层约束，不放宽下方硬要求、不改变输出 schema，也不越权自评（判定仍归 A5）。
10. 参考解规范（2026-12-20 增）：导出 HTML 展示的是 A3 的 `reference_answer` + `reference_solution`（A4 盲解报告不导出）。
    A3 提示词强制写作「规范解答」：按设问分条写答案；参考解每段为可独立阅读的完整推导（依据/关键等式链/分类讨论/结论写全），
    禁止只列主要步骤或跳步。A4 盲解报告不导出，不要求写成规范解答。
11. 评审超预算兜底（2026-12-25 增，B/C）：`config/models.yaml` 的 `budget.review` 可单独覆盖评审角色预算
    （缺省沿用 effort 档位；当前 `high`=32000/600s，`review`=48000/900s）。评审第一阶段独立求解只拿评审预算的 45%，
    超 token 预算被截断时照 A3 思路阶梯重试：同档翻倍 token（墙钟同步 ×1.5）→ 逐档降 effort，最多 3 次并记
    `budget_fallback` 日志；仍截断才判失败并提示降档位/调 `budget.review`。前端 `friendlyError` 把预算截断类报错
    翻成中文引导（本轮无产出，可降档或换更省 token 的模型）。
12. 预算与档位解耦 + 截断容忍（2026-12-31 增，B）：
    - `budget` 不再按 `low/medium/high` 递减，所有档位统一 `32000/600s`（评审仍走 `budget.review` 48000/900s）。
      effort 只表达思考深度，预算只约束输出长度；低档模型不会再被小预算掐断。
    - A5 捕获率只在「有完整候选答案 + 公开轨迹」的盲解报告上测量；截断（`truncated`）/空答/未完成的报告
      从分母剔除并在证据 `capture_rate_sample` 注明（`基于 m/n 份` + `excluded_models`），
      不再因为一份报告没做完就令 `measurable=False`、整轮判定失败。
    - `pass` / `trap_dead` 由捕获率统计直接推出，不要求模型在 `supported_classes` 重复声称；
      其余需要证据的类别（`broken_*` / `subquestions_unrelated` / `too_easy` / `too_hard`）仍必须由模型声称。

### 接口形状（已冻结，2026-12-05）

A 的页面按这套实现，B 的后端按这套返回。**要改先两边说一声，别各猜一套。**

```jsonc
// POST /run → { "id": "T-xxxxxxxxxx" }        // 失败时 HTTP 400 + FastAPI 默认的 {detail}
// GET /status/{id}
{
  "state": "queued | running | done | failed",
  "stage": "generate | solve | review | null",
  "message": "出题中",
  "flags": { "gen_in_pool": false, "review_in_pool": false,
             "pool_single_model": false, "cross_model_consistency": "ok" },
  "items": [{
    "item_id": "Q-001",
    "round": 1,
    "role": "final | falseDemo | usable",
    "statement": "……",
    "conditions": [{ "id": "C1", "text": "……", "role": "necessary" }],
    "verdict": { "class": "pass", "feedback": "……",
                 "evidence": { "back_substitution": [{ "model": "…", "answer_satisfies_conditions": false, "violated": "C2" }],
                               "trap_capture_rate": 0.33 } },
    "failures": [{ "model": "gpt-5.6-terra", "reason": "……" }],
    "novelty_warning": ["A3 指纹与真题重合项数超阈值时的软提示（可为空数组）"]
  }],
  "error": null
}
```

三条容易踩的细节：

- `items` 是数组，即使一次只跑一道题——页面按数组渲染，别为省事改成对象；自动重出时同一
  `item_id` 会有多条（按 `round` 升序，`role` 为 `final` / `falseDemo` / `usable`）：
  `final`=通过；`falseDemo`=错题（不可下载）；`usable`=题目正确但未达标（可下载）。
  **任何没有 verdict 的 item 都不能当判定结果展示**（后端 role 不再兜底成 `falseDemo`）：
  页面按 task 的 `state` + 是否有 verdict 判中性状态——`queued`/`running` 且无题面显示「生成中」+「正在生成题面…」；
  已有题面但无 verdict 显示「判定中」并保留题面；`failed` 仍无 verdict 显示「未判定」。只有拿到 verdict 才按真实 role 渲染。
  只有题面/范围级失败会继续重出，质量未达标或通过即停；
- 失败原因是 `reason`（不是 `error`）。`failures.json` 里也写 `reason`，只在页面出口统一一次，别两头各记一套；
- 字面量换行兜底：`llm._repair_latex_escapes()` 只补真正 LaTeX 命令的反斜杠，合法 `\n`/`\t` 等控制转义原样保留；
  旧产物里被多转义成字面量 `\n` 的题面/反馈，由 `contracts.normalize_item_texts()` 在页面与导出读取时还原为换行。
- 软标记在 **task 级的 `data.flags`**，不在 `verdict` 里。页面从 `data.flags` 读，用来在结果区提示
  （出题模型在池内 / 评审在池内 / 池内同一模型 / 跨模型一致性降级）。`verdict.json` 里也存了一份 flags，
  那是给证据留档的，**页面别去 verdict 里找**；
- `GET /export/{id}` **必须带 `Content-Disposition: attachment; filename="Q-001.html"`**（HTML 导出，模板 `web/export_template.html` + Python 注入 `modules/exporter.py`）。
  带上这个头，`window.location = "/export/..."` 触发的是下载而不是页面跳转；
  HTML 内文本走 Markdown 渲染、**公式走内联 KaTeX 渲染**（`web/vendor/katex` 的 CSS/JS/字体以 data URI 打进单文件，离线可用）、`item.figures` 的 SVG 内联，每道题左「题目+图」右「答案」，带复制题目/答案/图像按钮。
  超长行内公式（`$...$`）若宽度超过所在文本块，导出页与工作台都会加 `.math-wide` 改成块级、在框内横向滚动，不会冲出分栏/卡片；独立公式 `$$...$$` 本就块级滚动。
  旧版 `GET /export/md/{id}` 仍保留 markdown（`filename="Q-001.md"`）。
- 可下载的题（`pass` 或未达标但题目正确）返回完整导出；只有错题（`broken_contradiction` / `broken_ambiguous`）
  返回 **200 + 说明页**（"未通过，不导出" + 理由），不是 404：
  题目和判定都真实存在，只是不该导出，用 404 等于把"没通过"说成"没有这个东西"。404 只留给任务号不存在。
- 结果侧栏「下载 HTML」下方有「引用为反面案例重新出题」按钮（低饱和砖红）：取最新一条同时带 `statement` 与 `verdict`
  的轮次，把「反面案例题面：…」「A5 判定（类别中文）：feedback」两行追加进第 1 步「不要出现哪类题」
  （`forbidden_patterns`，已含同一题面则跳过），随后跳回第 1 步、展开「更多限制」并高亮聚焦该输入框；
  不自动提交，不新增后端接口。

启动：

```bash
.venv/bin/python -m uvicorn web.app:app --host 127.0.0.1 --port 8000
```

页面与接口同一个进程，`/` 直接返回 `web/index.html`，不需要另起静态服务器。

### 界面

- 规格用分层表单，不让人粘贴 JSON
- 必填：知识点（下拉，读 `data/knowledge.json`）、题型、分值、这题难在哪、不要出现哪类题
- 必填：学生会怎么想错（一句话）、想错的人会算出什么
- 高级（默认折叠）：必用公式、正确解法步骤、信息量
- **不放「目标难度分位」**：老师答不出这个数是什么意思，MVP 也不做难度分档，它不参与任何判定。
  表单里不出现，缺省值取 `spec_schema.json` 里 `target_token_quantile` 的 `default`（0.7），由后端补齐。
- 难度四选一，显示中文短语，不要写 I-a / I-b / I-c / II

| 界面显示 | 对应 |
|---|---|
| 入口窄：找到那条路就会做，找不到完全卡死 | I-a |
| 路数多：几条路都能走通，各有长短 | I-b |
| 岔路多：方向选错就掉坑，错法五花八门 | I-c |
| 信息杂：条件一大堆，得自己筛 | II |

- 界面上一律不出现内部字段名和编号（`trap_spec`、`C1`、`I-c` 之类）。
  条件显示成"条件①"加原文；评审结论说人话："这个答案与条件②冲突"
- 某个模型失败时显示"该模型失败，原因 X"，其余结果照常展示，不阻断整次运行
- 字段在表单里根本填不出来时，停下来问人，不要给默认值兜底
- 页面报错一律显示中文：`friendlyError()` 把 401/403/404/429/5xx/超时/连接失败/缺密钥/解析失败等映射成中文；
  未识别的错误也只给中文提示，英文原文写浏览器控制台，不直接甩给用户
- 撞题软告警（2026-12-23 增）：A3 的 `novelty_warning` 经 `/status` 的 `items[]` 与 `/history` 返回；
  结果卡显示「注意撞题风险：与真题 … 结构接近」，历史行显示「撞题风险」标签（悬停看详情）。
  只提示、不自动打回、不改判定类别——最终是否新颖仍由 A5 判
- 轮询不抖（2026-12-23）：结果区每 2 秒拉 `/status`，但只有 `taskId + state + items` 签名变化时才重建 DOM；
  数据没变直接跳过，避免等待动画、折叠展开与滚动位置被反复重置。KaTeX 就绪后强制重渲染一次

### 不做

对话框、自然语言转规格、用户登录、多用户并发。历史记录只做本地单机台账，不做跨设备同步。

### 验收

不开终端，用页面完成一次完整演示：填表 → 看进度 → 看判定 → 导出。
