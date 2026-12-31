# 炼题工坊 ItemForge

给一份人工填写的出题要求，生成一道高中数学题；让多个模型只看题面独立盲做；评审再独立解一遍、把答案代回条件，最后给出判定和证据。

流程：**出题要求 → 约束 → 出题 → 盲解 → 独立评审与回代 → 题目、判定、日志**。

- 在线演示（GitHub Pages，模拟界面，无需安装）：https://gbu-gec019f.github.io/ItemForge/demo/
- 项目主页与使用走查（GitHub Pages）：https://gbu-gec019f.github.io/ItemForge/
- 项目团队：GBU GEC019F Fall 2026 · G16 **closeAI**（个人仓库 `berhbro/ItemForge` 为开发仓库，本仓库为公开发布版）
- 许可：代码与团队原创文档为 **MIT**，详见 [LICENSE](LICENSE) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)

> **公开版说明**：本项目需要 Python 后端和用户自备的 OpenAI 兼容端点 / API Key。GitHub Pages 托管的是项目主页与**模拟界面演示**（`demo/`，页面内 mock 后端、预置演示数据，不联网也不调用模型），不能在线运行真实模型流程。教材原件（PDF / 转换 Markdown / 插图）与高考真题解析属于第三方版权内容，**不在本仓库分发，也不适用 MIT 许可**；运行时读不到这些素材会自动退化为空参考，出题流程照常进行。

## 快速开始

### 0. 直接下载发布包（Windows，免安装 Python）

不想碰命令行的话，用 Release 里的免安装包：

1. 打开仓库的 [Releases](https://github.com/GBU-GEC019F/ItemForge/releases) 页面，下载最新版 `ItemForge-windows-x64.zip`；
2. 解压到任意**可写目录**（桌面、文档都可以，不要放在 `C:\Program Files`）；
3. 双击 `ItemForge\ItemForge.exe`：会弹出一个命令行窗口并自动打开浏览器（`http://127.0.0.1:8000/`，端口被占会自动顺延）；
4. 在网页的连接配置页填你自己的 OpenAI 兼容端点 URL 与 API Key（只存在浏览器本地）；使用期间不要关闭那个命令行窗口，关掉即退出。

说明：

- exe 自带 Python 与全部依赖，不需要本机安装 Python；`web/ config/ prompts/ spec/ data/` 都打包在 `ItemForge\_internal\` 里，历史记录与产物写在 `ItemForge\_internal\out\`；
- 公开版不含教材原件与高考真题解析，参考素材会自动退化为空，出题流程照常；
- exe 未做代码签名，Windows 首次运行可能弹 SmartScreen，点「更多信息 → 仍要运行」即可；
- 发布包由 GitHub Actions 在打 `v*` tag 时自动构建并挂到 Release（也可在 Actions 页面手动触发下载 Artifacts）；本机 Windows 自行打包：`powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1`。

### 1. 安装依赖

需要 Python 3.12+，先进入仓库根目录 `ItemForge/`。

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py --help
```

**Linux / macOS**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python run.py --help
```

之后所有命令直接用虚拟环境里的 Python 即可，不需要改系统环境或 PowerShell 执行策略。

### 2. 启动 Web 界面（推荐）

**Windows**

```powershell
.\.venv\Scripts\python.exe web\app.py
# 默认地址 http://127.0.0.1:8000/
```

**Linux / macOS**

```bash
.venv/bin/python web/app.py
```

端口 8000 被占用时，换一个端口启动：

```powershell
.\.venv\Scripts\python.exe -m uvicorn web.app:app --host 127.0.0.1 --port 8765
# 打开 http://127.0.0.1:8765/
```

浏览器打开后会先进入**连接配置页**：

1. **端点 URL**：填你的 OpenAI 兼容接口地址，例如 `https://ailab.gbu.edu.cn/v1`。
2. **API Key**：填你自己的密钥。
3. 点「开始使用」。页面会调一次端点的 `/models` 验证连通性（不消耗推理额度），成功后进入主界面。

说明：
- Key 只保存在当前浏览器（localStorage），出题时随请求发送给本地服务，不写进服务器文件；任何报错都不会回显 Key。
- 验证通过后，服务端会把端点返回的模型列表同步写回 `config/models.yaml` 的 `available`（必要时补 `defaults`）。所以首次连接后这个文件可能会有本地改动，提交代码时注意别把自己的模型配置误提交。
- 主界面顶栏有连接状态标签（每 30 秒探活一次）和「设置」按钮，可随时改端点或 Key。

进入主界面后按三步操作：

| 步骤 | 做什么 |
|---|---|
| ① 出题要求 | 选知识点（可多选）和题型分值，选难度类型与条件结构；写清「这题难在哪」「学生会怎么想错」，选填错误答案、正确解题思路、必用公式、不要出现的题型等。下方会实时生成出题简报。 |
| ② 模型阵容 | 选出题模型、盲做池（2–4 个，`(模型, 档位)` 两两不能重复）、评审模型。出题模型和评审模型不能是同一个；阵容局限会以提示显示。 |
| ③ 运行与判定 | 提交后显示「出题 → 盲解 → 评审」进度，跑完按轮展示题面、判定和依据。判定为「题面级 / 范围级」的坏题时，会自动带着评审意见重新出题，最多 3 轮。 |

判定结果看角色：

- `final`：`pass`，通过，可导出。
- `usable`：题目数学上正确但未达标（`too_easy` / `too_hard` / `trap_dead` / `broken_out_of_scope` / `subquestions_unrelated`），可导出，导出页会标注原因。
- `falseDemo`：真错题（`broken_contradiction` 条件矛盾、`broken_ambiguous` 非预期多解），不导出，只返回说明页。

题面、公式和解答在页面上用 KaTeX 渲染；可下载的题可以在结果区点「下载 HTML」导出单文件（内联 KaTeX，公式可正常排版）。

### 3. 一次演示任务（Demo Day 现场用）

前置：已按第 2 步打开页面并成功连接端点（需要你自己的 OpenAI 兼容端点和 API Key，会真实消耗模型额度）。

**Web 路线（约 2–5 分钟）**

1. 点「开始使用」，进入第 ① 步「出题要求」。
2. 必填项示例：知识点选「集合的基本运算」（`K-SET-003`），题型选「单选题」，分值填 `5`，难度类型选 `I-a`，条件形式选 `narrow_entry`；「这题难在哪」「学生会怎么想错」按本次想检验的易错点填写；「想错的人会算出什么」「正确解题思路」可留空。
3. 进入第 ② 步「模型阵容」，保持默认：出题 `deepseek-flash` high，盲做池 `deepseek-flash` low + `deepseek-v4-pro` low，评审 `deepseek-v4-pro` high。
4. 进入第 ③ 步点提交，页面按「出题 → 盲解 → 评审」显示进度。
5. 跑完后看判定类别与依据：`pass` 或 `usable` 类可点「下载 HTML」；`falseDemo`（坏题）只返回说明、不导出。判定决定实际题目与证据，不要预先假定一定是哪一类。

**命令行路线（跳过页面）**

```powershell
.\.venv\Scripts\python.exe run.py --spec spec\S-001.json --step all
```

产物在 `out/Q-001/`（`spec.json`、`item.json`、`solve_*.json`、`verdict.json`、`run.log.jsonl`）。`spec/S-001.json` 是正常题意图，`S-002.json` 要求矛盾条件，`S-003.json` 关注正负公比；规格编号不代表实际判定，务必看实际题面和判定证据。

### 4. 离线测试（不调用模型）

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

测试用临时目录和模拟流水线覆盖：Web 历史台账隔离与删除、导出 HTML 答案卡显隐切换、A5 第一阶段预算截断兜底。不需要 API Key、不消耗模型额度；在普通终端运行，部分用例的临时目录清理在受限环境中可能被系统拦截。

### 5. 用 `.env` 配密钥（命令行与开发者模式用）

Web 界面不需要 `.env`；命令行 `run.py` 和自检需要。在仓库根目录新建 `.env`：

```dotenv
OPENAI_API_KEY=替换为你的实际密钥
```

也可以设置环境变量 `OPENAI_API_KEY` 或 `GBU_AILAB_API_KEY`。读取顺序见 `config/models.yaml` 的 `api.api_key_env`；`.env` 已在 `.gitignore` 中，**不要把密钥写进代码或提交**。

如果已经配好 `.env`，也可以在 Web 连接配置页把「端点 URL」和「API Key」都填成 `admin`，直接使用服务端 `.env` + `config/models.yaml` 里的凭据。

验证密钥与模型是否能通（会真实调用并消耗额度），模型名以 `config/models.yaml` 的 `available` 为准：

```powershell
.\.venv\Scripts\python.exe -m modules.llm --model deepseek-flash --effort high
```

## 配置说明

配置都在 `config/models.yaml`：

- `available`：端点当前可用的模型名，前端下拉只从这里取。
- `defaults`：出题（`generate`）、盲做池（`solve`）、评审（`review`）三个角色的默认模型和档位。
- `api`：`base_url` 与密钥环境变量名。
- `budget`：按 `effort`（`low` / `medium` / `high` / 空）合并的输出预算，含 `max_tokens` 与 `wall_clock_s`。

规则：盲做池 2–4 项，`(模型, 档位)` 两两不同；出题与评审不能是同一模型。`pool_version` 由生效配置自动派生，不用手填。

预算提醒：推理模型的思考过程也计入 `max_tokens`。当前 `high` 档留的额度是 `32000 tokens / 600s`；如果换用思考更长的模型后仍看到「出题输出被 token 预算截断」，程序会先在同档把 token 预算翻倍、再逐档降低 reasoning 档位自动重试；都失败时再考虑降低档位或继续调高 `budget.high.max_tokens` / `wall_clock_s`。

## 命令行（CLI）

Windows 示例；Linux/macOS 把 Python 路径换成 `.venv/bin/python`。

```powershell
# 跑 spec/ 下全部规格（生成 → 盲解 → 评审）
.\.venv\Scripts\python.exe run.py

# 单道规格分步执行；下游需要上游产物
.\.venv\Scripts\python.exe run.py --spec spec/S-001.json --step generate
.\.venv\Scripts\python.exe run.py --spec spec/S-001.json --step solve
.\.venv\Scripts\python.exe run.py --spec spec/S-001.json --step review

# 单道规格一次跑完
.\.venv\Scripts\python.exe run.py --spec spec/S-001.json --step all

# 人工重跑：递增轮次并带上上一轮评审意见
.\.venv\Scripts\python.exe run.py --spec spec/S-001.json --step review --round 2 --feedback "条件 C2 不足"
```

其他参数：`--item`（必须搭配 `--spec`）、`--config`；完整列表以 `run.py --help` 为准。命令行模式下，自动重出只发生在 Web 的 `/run` 流程里，CLI 重跑用 `--round` / `--feedback` 手动触发。

S-001 是正常题意图；S-002 要求矛盾条件；S-003 关注正负公比。规格编号不代表实际判定，务必看实际题面和判定证据。

### 产物

网页每次任务的产物在 `out/_tasks/T-…/`，历史索引在 `out/itemforge.db`。命令行仍使用 `out/Q-xxx/`（由 `spec_id` 派生，如 `S-001` → `Q-001`）。旧网页记录仍能读取旧目录，但已被旧版本覆盖的产物无法重建；多个旧记录共享目录时删除一条会保留其它记录引用的文件。删除独立任务会将产物移入 `out/.trash/` 暂存。

```text
spec.json                 # 本次出题规格
config.yaml               # 本次生效的模型阵容与预算快照
constraints.json          # 约束
item.json                 # 题面、条件、参考答案、解题步骤
solve_<model>_<effort>.json  # 各模型盲做报告（effort 为空时省略后缀）
failures.json             # 有模型失败时出现
verdict.json              # 判定与证据
rounds/r*.json            # 多轮时每轮快照
run.log.jsonl             # 运行日志（模型调用、usage、错误）
```

`out/` 不提交；正式实验请另存题面、配置、日志和 Git 提交，防止重跑覆盖。核实过的非敏感示例放在 `examples/`。

## 数据与知识库

仓库包含运行与离线复核所需的数据底：

| 数据 | 位置 | 说明 |
|---|---|---|
| 教材原文 | `data/textbooks/pdf/` | 人教A版五册 PDF，共 5 本 |
| 教材转换版 | `data/textbooks/<册>/` | 23 个分章/导引 Markdown；2026-12-25 已做语法、结构与链接核验，图片占位 0、空 `<img src="">` 0 |
| 教材插图 | `data/textbooks/assets/` | 896 张 PNG，全部被正文引用（Markdown 885 条 + 表格内 `<img>` 11 条，0 坏链、0 备用）；核验与命名见 `data/textbooks/assets/README.md`、`data/textbooks/_reports/` |
| 知识点与公式 | `data/knowledge.json`、`data/formulas.json` | 81 个知识点、134 条公式 |
| 教材节选素材 | `data/kp_excerpts.json` | v2，81 个知识点全覆盖；可用 `python tools/build_kp_excerpts.py` 重建 |
| 真题解析 | `data/exams_parsed/` | 只保留 2021–2026 广东用卷 6 套（2021–2024 新高考1卷、2025–2026 全国1卷），共 123 题 |
| 真题指纹 | `data/exam_fingerprints.json` | 123 条结构指纹，供 A3 撞题软告警和 A3/A5 同题型参考 |

A3 出题和 A5 第二阶段评审会自动读取教材节选与同题型真题（最多 2 道）。数据校验：`python tools/validate_data.py`。

> 公开版仓库已移除 `data/textbooks/`（教材 PDF、转换 Markdown、插图）与 `data/exams_parsed/`（真题解析），原因与版权归属见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。`data/kp_excerpts.json`、`data/exam_fingerprints.json`、`data/knowledge.json`、`data/formulas.json` 仍在仓库中，主流程可正常运行；如需完整的教材/真题参考素材，请把你有权使用的副本放回上述目录（`.gitignore` 已忽略它们，不会被提交）。

## 常见问题

| 现象 | 处理 |
|---|---|
| 连接页提示「密钥无效或已过期」 | 重新填 Key；确认端点 URL 和 Key 属于同一个服务 |
| 连接页提示「连不上端点」 | 检查 URL 能否在浏览器打开、网络/代理是否可达，再重试 |
| 顶栏显示未连接 | 点「设置」重新保存，或用 `/connection/ping` 检查网络；Key 过期时所有调用都会失败 |
| 出题报「被 token 预算截断」 | 推理模型把预算花在思考上；程序已自动兜底重试。仍失败就降低出题档位，或调高 `config/models.yaml` 的 `budget.high.max_tokens` / `wall_clock_s` |
| 8000 端口被占用 | 用 `uvicorn ... --port <端口>` 换端口启动 |
| 页面能打开但模型下拉为空 | 先在连接配置页成功点一次「开始使用」，同步 `available` 模型列表 |
| 缺 `item.json` / 缺盲解报告 | 命令行按顺序先跑 `--step generate` / `--step solve`，或看 `out/Q-xxx/run.log.jsonl` |

## 当前范围与局限

已实现并接入真实模型调用：约束构建、出题、盲做、两阶段独立评审与回代、八分类判定、Web 三步界面、单文件 HTML 导出、多轮自动重出、运行日志与导出公式渲染。

明确不做：画图工具、自动指纹去重、难度分位评分、组卷排版、PDF 输出、自动批改。

数学有效只排除部分缺陷，不等于陷阱捕获率或难度合适；模型消耗不能直接代表学生难度，也不用于质量评分。**已知边界**：当评审想给出 `too_easy`、但盲解池缺少「低预算档完成」或「相同解题路径」证据时，A5 会以 `ReviewEvidenceError: too_easy 缺完整池的低预算消耗及相同路径证据` 结束本次任务，而不是输出证据不足的判定；这时调整模型阵容/档位后重跑。另：90 秒以上的长跑依赖模型流式返回，推理模型高预算下出题+盲解+两阶段评审可能耗时数分钟到十几分钟。详细的接口、不变式与判定规则见 [AGENTS.md](AGENTS.md)；示例与人工基线材料见 [examples/README.md](examples/README.md)、[labeled_set.md](examples/labeled_set.md)、[baseline.md](examples/baseline.md)。

## 文档与协作

- [AGENTS.md](AGENTS.md)：当前范围、接口、不变式与归属。
- [架构设计](docs/architecture.md)：设计理由；超出当前实现的内容不是已实现功能。
- [五人分工](docs/五人分工与AI提示词.md)：任务卡。
- [课程 Part 1](docs/Final_Group_Project_Assignment_Part_1.md)、[Part 2](docs/Final_Group_Project_Assignment_Part_2.md)：交付与 AI 约定。
- [E 交付入口](examples/README.md)：真题标签、好题/坏题对照、人工基线与视频提纲。
- [第三方声明](THIRD_PARTY_NOTICES.md)：MIT 覆盖范围、教材/真题版权说明、KaTeX 许可。

仓库约定各自开分支、同步后自行合并，不走 PR；共享文件先沟通。AI 协助披露见 [baseline.md](examples/baseline.md)。

## 许可与数据说明

- **代码**：`run.py`、`web/`、`modules/`、`tools/`、`tests/`、`config/`、`spec/`、`prompts/`、团队原创文档与示例 —— MIT，见 [LICENSE](LICENSE)。
- **团队整理的派生数据**：`data/knowledge.json`、`data/formulas.json`、`data/exam_fingerprints.json`、`data/exam_index.json`、`data/_fp/`、`data/kp_excerpts.json` —— 随代码以 MIT 发布；其中 `kp_excerpts.json` 引用的教材/真题原文片段版权仍归原权利人，仅用于课程学习研究。
- **不适用 MIT、也不随本仓库分发**：人教A版高中数学教材 PDF / 转换 Markdown / 插图（版权归人民教育出版社）、2021–2026 高考真题解析（版权归原命题与出版方）。相关文件已从公开仓库移除并在 `.gitignore` 中忽略。
- **第三方代码**：`web/vendor/katex/` 为 KaTeX（MIT，Copyright (c) 2013-2020 Khan Academy and other contributors），未做修改；完整许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
- **模型输出**：出题、盲解、评审文本由使用者自己的模型 API 在运行时生成，不属于本仓库版权内容。
