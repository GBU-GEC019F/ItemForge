# C 模块交件说明（2026-12-11；2026-12-25 更新）

> 对应 `docs/五人分工与AI提示词.md` §3「C｜数据底 + 查阅 + 出题」与架构 §4.2/§4.3。

## 1. 三个交付物

| 文件 | 状态 | 说明 |
|---|---|---|
| `data/formulas.json` | **134 条** | 已审计 129 条 + 2026-12-24 新增 5 条（解三角形/直线与圆/复合函数导数/随机变量数字特征） |
| `data/knowledge.json` | **81 条** | 按五册教材目录校准，新增/拆分 8 条，旧 ID 全保留；前置闭包与 in_scope 校验通过 |
| `prompts/a3_generate.md` | **已更新** | 运行时自包含；新增 `reference_materials` 素材使用规则（不新增占位符，仍只用 B 的 4 个占位符） |
| `modules/a2.py` | **整文件替换桩** | 查表 + 依赖闭包，不调模型、不落盘 |
| `modules/a3.py` | **已增强** | 调模型出题、补 ID、指纹 warning、自动加载教材节选与同题型真题参考（≤2 道） |

数据底的外围资产（教材、真题、知识库、各种提取脚本）见各自文档：
`PIPELINE.md` / `TEXTBOOK_EXTRACTION.md` / `TEXTBOOK_ALL_FORMULAS.md` /
`EXAM_FINGERPRINTS.md` / `KB_AND_FORMULAS.md` / `FORMULA_AUDIT.md`。

## 2. 接口（B 已冻结，向后兼容）

```python
# a2：输入 dict、输出 dict，不读写文件
build_constraints(spec: dict, kb: {"formulas": [...], "knowledge": [...]}) -> dict

# a3：原签名与 B 的 run.py 调用完全一致；新增可选 materials（不传则自动从 data/ 读取）
generate_item(
    spec, constraints, *, item_id, llm, gen,
    round_no=1, feedback=None, extra_trap=None,
    materials: dict | None = None,
) -> dict
```

a3 用 `modules.llm.load_prompt` 渲染提示词，用 `llm.chat_json(model, user, system, effort, max_tokens, step, ...)` 调模型。
`gen` 由 `run.py` 从 `config/models.yaml` 传入，a3 不读配置、不自建模型客户端。

## 3. 关键实现决策

### a2：约束集是可行域，不是解法指令

- `allowed_formulas` = 规格点名的公式 ∪ 知识点自带的公式（去重保序）
- 约束集另带 `knowledge_points`（kp_id/name/domain/chapter）与 `allowed_formulas_detail`（formula_id/name/latex）：spec 和 `allowed_formulas` 只有编号，不给名称模型就分不出换没换知识点，会一直出同一类题；A5 评审输入按白名单筛选，不受这两个字段影响
- 按 `spec.domain` 合并领域词表（11 个领域各有参数范围、条件形式、解法工具黑白名单）
- `prerequisite_check.required` 是**先修闭包**（递归收集 prerequisites），不只是直接先修
- `learned` 看知识点的 `in_scope`，不看公式在不在池里——`F-VEC-012` 挂在选学知识点上，公式在池里但必须判超纲
- 规格 `forbidden_patterns` 里出现“特征方程/母函数/极限”等词时，自动加进 `solution_tools_banned`，防 A3 换皮使用

### a3：参考素材自动加载（2026-12-24 增）

- **教材**：按 `spec.knowledge_points` 从 `data/kp_excerpts.json` 取节选（人教 A 版，由 `tools/build_kp_excerpts.py` 生成，`data/KP_SECTIONS.md` 定位到三级小节）；多个知识点时总预算约 6000 字。节选 v2 已剔除例题/解答、课后练习、书末索引/后记/附录、问题探究与页眉噪声；跨节综合知识点按 `KP_KEYWORDS` 关键词加权，保留定义/定理/公式/性质/步骤原文。
- **真题参考**：从 `data/exam_fingerprints.json` 里筛 **同题型**（`spec.format` → 指纹 `qtype`：解答题→解答、填空题→填空、单选题→单选、多选题→多选、笼统“选择题”→单选+多选），且与规格知识点有**共同绑定公式**（`knowledge.formulas ∪ spec.required_formulas` 交指纹 `formulas` 非空）；概念课无绑定公式时退化为**同领域+同题型**。排序按共同公式数、同领域、年份倒序，最多 **2 道**，再按年份/卷别/题号从 `data/exams_parsed/<year>-new_gaokao_paper_1.json`（2021–2024）或 `<year>-national_paper_1.json`（2025–2026）取原题面、选项、答案与解析（解析截 1200 字）。
- **传递方式**：素材放进传给模型的 `constraints_json` 副本的 `reference_materials` 字段，原始 `constraints` 不被修改；因为 B 的 `llm.render` 只认 `KNOWN_VARS` 里的 4 个占位符，不新增占位符。`materials={}` 可显式关闭，读取失败也静默退化，不阻断出题。
- **提示词约束**：先读教材（校准概念/记号/适用范围，不照抄教材段落或例题、不带超纲内容）；再读同题型真题（理解考法，严禁照抄或只改数字换皮，新题情境/结构/设问须实质不同，与 `forbidden_patterns` 冲突时以规格为准）；素材为空就独立命题，不编造教材原文或真题。
- **归因**：`item["_generation"]` 记 `textbook_excerpts`（kp_id）与 `exam_references`（fp_id），方便留档核查。

### 跨模块：A5 第二阶段参考素材（2026-12-25 增）

- `modules/a5.py` 在**第一阶段独立求解完成、数学证据冻结之后**调用 `a3.build_reference_materials(spec, constraints)`，把教材节选与同题型真题（≤2 道）放入第二阶段 `extra.reference_materials`；第一阶段提示词不含这些材料，保持盲解。
- `prompts/a5_review.md` 明确：教材节选用于核对范围/定义/记号，节选不完整不能据此直接判超纲；同题型真题用于结构、新颖度与难度基线，其答案/解析是外部真题答案，不是本题标准答案，不得据此改写第一阶段结论。
- 参考素材按白名单重组（`kp_id/name/book/sections/excerpt`；`fp_id/year/paper/qno/qtype/domain/skeleton/question_form/match_basis/shared_formulas/stem/choices/answer/solution`），不含 `reference_answer/reference_solution/correct_path`；Verdict 的 `evidence.reference_materials` 记录本次使用的教材知识点与真题编号。
- 冒烟测试：S-001 下第一阶段 user 无 `reference_materials`/教材节选，第二阶段含 `K-SEQ-012`、`FP-GD-2025-16`、`FP-GD-2022-17`，且不含本题参考答案字段。

### a3：只出题，不判题

- **feedback 必须拼进提示词**：桩里只记录不使用，注释写明“否则第 2 轮等于重掷骰子”。本实现已修复（自测确认 feedback 出现在渲染后的 user 里）。
- **ID 由程序补**：`item_id` / `spec_id` 不让模型生成，防它编一个和本次不一致的。
- **截断即报错**：`res.meta.truncated` 为真时抛 `ContractError`，不让半成品流到盲解。
- **指纹只标不打回**：架构 §3.3 说“重合三项即判模板题直接打回”，但 123 道广东真题自比有 7.4%（557/7503）的题对重合三项以上，硬打回会误杀正常题。本实现改为 `novelty_warning` 字段，判定权留 A5。依据见 `EXAM_FINGERPRINTS.md` §3。
- 结构校验调 B 的 `validate_item`，warnings 挂到 `item["_warnings"]`，a3 不写日志。

## 4. 自测记录

| 项 | 结果 |
|---|---|
| `python -m py_compile modules/a2.py modules/a3.py` | 通过 |
| a2 用 S-001 跑约束集 | 与架构 §4.2 示例对齐；`F-SEQ-007` 自动补出；“特征方程/母函数/极限”从禁用模板抽进 banned |
| 提示词渲染（4 个占位符） | 通过；feedback 与 round 都正确拼入 |
| a3 用假 llm 出题 | 七个内容字段齐全，ID 由程序补，`validate_item` 返回 `[]`，无 `_stub` |
| 第 2 轮带 feedback | feedback 出现在 user 里（自测确认） |
| 第 1 轮 feedback=None | 不报错，`feedback_used=False` |
| `python tools/validate_data.py` | 全绿（81 知识点 / 134 公式 / 123 指纹，2026-12-24） |
| a3 素材检索 | S-001（K-SEQ-012，解答题）命中教材节选（v2，含递推/通项/构造）+ 2 道同题型真题（FP-GD-2025-16、FP-GD-2022-17，共同公式 F-SEQ-007）；解三角形解答题命中 2026/2024 新高考 1 卷 2 道；同一知识点换单选题不混入解答题；81 知识点 × 4 题型共 324 组合全量测试通过（≤2 道、题型一致、教材不缺） |
| a3 提示词渲染 + 假 llm | 通过（v2 节选下 user 长度 16,907，含 `reference_materials`、教材节选与真题；`_generation` 记录素材来源；原 constraints 未被污染） |

**未测**：真实模型调用（本机无 API key，离线用 FakeLLM 验证提示词装配与素材读取；`run.py --help` 可正常启动）。

## 5. 我在这轮发现的偏差（已修正）

重读分工文件后确认：此前我把时间全花在数据底外围（教材/真题/知识库），
而 C 的三项核心代码交付（a2、a3、a3_generate）一直没做。根因是拿“等 A 的 spec”当借口——
但开发提示词明确写了 a3 只依赖架构文档 §4.3/§3.3/§3.2，不依赖实际规格文件。
本次已补齐。

## 6. 还需要别人做的

- **B**：装 `pyyaml`（`run.py` 当前 `ModuleNotFoundError: No module named 'yaml'`），配好模型 key 后跑一次真实 `python run.py`。
- **A**：确认领域扩到 11 类（`SOURCES.md` §2）；确认 §3.3 的“重合三项打回”与 §9 的“新颖度当权重”冲突如何落定。
- **你本人**：Part 1 的访谈记录、Part 2 的贡献与学习总结，作业标明 **NO AI**，我不能代写；视频需真人出镜。
