# PDF → Markdown → 数据底：教材与题库转换方案（C）

> 历史转换方案（2026-12-25 注）：`_stage/`、`_md/`、`_logs/` 是本地转换中间目录，已被 `.gitignore` 排除，不入库；转换并修补后的教材 md、`assets/` 与 PDF 原件已入库 `data/textbooks/`。以下命令按仓库根目录执行，MinerU 工具路径用环境变量 `PDF2MD_SCRIPT` 指定。

> 目标不是"把这 5 本转完"，而是**后面还有上百本真题卷、习题册、试卷要过同一条管线**。
> 所以这份文档记的是：怎么跑、哪里会坏、坏了怎么发现、下一版改什么。
> 落地脚本：`tools/convert_textbooks.ps1`（驱动）、`tools/check_md.py`（质检）。

---

## 1. 三层分工，别混

| 层 | 用什么 | 为什么不能用别的 |
|---|---|---|
| PDF → Markdown | 本机 MinerU 4.0.12（VLM 整页解析，`PDF2MD_SCRIPT` 指向其 `pdf2md.ps1`） | 知识库自带的 OCR 通道只支持通用视觉模型，公式变图片、表格错行；MinerU 出的是 `$LaTeX$` 与真 Markdown 表 |
| Markdown → 章节条目 | `tools/` 下的切分脚本 | 一本 1–7 MB 的单文件进检索，命中只能到"整本书"，落不到"第 4 章" |
| 条目 → 数据底 | frontmatter + 目录约定 | 索引是缓存，删了能重建；**md 才是资产**，所以格式必须一次定死 |

---

## 2. 标准跑法

```powershell
# 0) 设置 MinerU 的 pdf2md.ps1 路径（按本机安装位置）
$env:PDF2MD_SCRIPT = '<你的 MinerU 目录>\pdf2md.ps1'

# 1) 源文件先 ASCII 化（含【】·（）等字符会让命令行按 GBK 传参时损坏 → 无日志静默失败）
#    统一放 data\textbooks\_stage\（本地临时目录，不入库），命名 <学科>_<册次>.pdf

# 2) 转换。两个驱动，按环境选：
#    串行版（默认，本机就用它）—— 同步调用，不改进程，最稳
powershell -NoProfile -ExecutionPolicy Bypass -File tools\convert_textbooks_serial.ps1
#    并发版 —— 只有在确认 Start-Process 可用的机器上才用（16 GB 显存上限 2–3 路）
powershell -NoProfile -ExecutionPolicy Bypass -File tools\convert_textbooks.ps1 -Workers 2

# 3) 质检（公式密度、base64 残留、乱码率）
python tools\check_md.py data\textbooks\_md --math
```

**必须先停向量服务**（8899，占 2 GB 显存）：`Stop-Process -Id <venv垫片>,<base python> -Force`。
转完再按本机 MinerU 安装位置启动向量/embedding 服务（幂等）。

---

## 3. v1 实测踩到的坑（都已进脚本或写进这里）

### 3.1 沙箱拦 `Start-Process` → `pid=` 为空、MinerU 根本没起（关沙箱也没用）

- **现场**：驱动脚本 `LAUNCH ... pid=` 全空，`_driver.log` 只有 START/LAUNCH，`mineru-kit` 进程为 0；后来 v2 加了显式检查，直接打出 `ERROR Start-Process 返回空`。
- **根因**：`Start-Process` 在本会话的 `sandbox-cli.exe` 里创建子进程被拦，返回 `$null`。**把 `dangerouslyDisableSandbox` 打开后依然为空**——拦截不在文件系统层，在进程创建层。
- **改法**：放弃 `Start-Process`，改用 `& powershell -File pdf2md.ps1 ...` 同步调用（`tools/convert_textbooks_serial.ps1`）。顶层工具命令能起 powershell，脚本内的 `&` 也能，只有 `Start-Process` 不行。
- **代价**：串行，一本转完下一本。对批量反而更好估时。
- **守则**：**`pid=` 为空一律视为没启动**，立刻 `Get-Process mineru-kit` 复核。文件名合规也会 pid 为空，所以不能只按"编码炸弹"排查。

### 3.2 只按「md 是否存在」跳过 → 源文件更新后永不重转

- 原 `convert-all.ps1` 的软肋，`pdf2md.ps1` 内部其实有 mtime 判断，但驱动层先把它过滤掉了。
- **改法**：v2 同时比 `sha256` 与 mtime，源变了就重转。

### 3.3 半成品 md 被当成成品

- MinerU 中途被杀（OOM / 手动 kill）会留下一个 md，驱动看到文件存在就跳过 → **脏数据静默进库，比失败更危险**。
- **改法**：v2 加体积门槛（< 30 KB 判异常）+ exit code + `_manifest.json` 里的 `status` 字段；异常标 `partial`，不当作 ok。

### 3.4 一本特别密的书能把 2 路并发顶爆

- 并发按"文件个数"算，不按显存。公式密集的一本单进程可吃到 8 GB，两本同时到峰值就 OOM。
- **改法**：v2 起任务前查 `nvidia-smi memory.free`，低于 6 GB 就等下一轮。

### 3.5 已有的 `convert-all.ps1` 不接受 `-Source`

- 旧脚本把源目录硬编码成作者本机的桌面路径，直接改它会影响原来那批 10 本书的任务。
- **改法**：不动原脚本，另写 `tools/convert_textbooks.ps1`，参数化源/输出，其余守则照搬。

### 3.6 PowerShell 5.1 读无 BOM 的 UTF-8 脚本 → 中文注释炸掉整个文件

- **现场**：脚本报 `67:106 "(" 后面应为表达式`、`52:11 意外的标记"REQUEUE"`，且错误位置全落在中文串里的英文单词上。
- **根因**：PS 5.1 对无 BOM 的 `.ps1` 按 ANSI（本机 GBK）解码，中文注释被拆成非法字节序列，引号与括号的配对全乱。**文件内容本身是对的，编码是错的。**
- **改法**：所有含中文的 `.ps1` 一律存成 **UTF-8 with BOM**。
  ```powershell
  $c = Get-Content -LiteralPath $p -Raw -Encoding UTF8
  Set-Content -LiteralPath $p -Value $c -Encoding UTF8 -NoNewline   # PS5.1 的 UTF8 = 带 BOM
  ```
- **守则**：写完脚本先 `[Parser]::ParseFile()` 验一遍再跑，别跑到一半才发现是编码问题。

### 3.7 `(GpuFree())` 这种空括号调用也不合法

- 自定义函数用 `(GpuFree)`，别写 `(GpuFree())`——后者被当成"传了一个空表达式"，报 `(` 后缺表达式。
- 内置 cmdlet 容错，自定义函数不容错。这条纯属踩过才知道。

### 3.8 「看日志 LastWriteTime 判断死活」这条守则本身不可靠

- **现场**：`mineru-*.log` 停在 `00:59:34` 十几分钟不动，但 `nvidia-smi` 显示 6 GB / 50%、两个 `mineru-kit` 都在。误以为卡死。
- **根因**：进度是 tqdm 的 `\r` 原地刷新，重定向到文件后**不会追加字节**，所以文件大小和 mtime 会长时间不动。
- **改法**：判断死活按这个优先级——① `Get-Process mineru-kit` 的进程数与起始时间；② `nvidia-smi` 的显存与利用率；③ 日志里出现**非 tqdm 的行**（如 `model_list infer finished`、`cost=…s`）才算阶段推进。
- 反向利用：日志里出现 `infer finished, pages=114, cost=316s` 说明 VLM 阶段结束，进入组装，此时离出 md 不远了。

### 3.9 章首页的艺术字 → 章标题丢失，且目录页章名会被误当正文

- **现场**：按 `## 第X章` 切分，必修第一册只切出 5 条且第一章重复，缺第二、四章；选必三缺第七章。
- **根因**：人教版每章开头是**大号艺术字章号**，MinerU 在这些页上没输出 `##` 标题；而**目录页**里的章名倒被识别成了 `## 第一章 …`，于是第一次匹配落在目录上。
- **改法**：**不要用识别出的章标题切分**。用小节号 `### N.M` 定位章边界，章名走固定表（`tools/split_textbook.py` 的 `CHAP_NAMES`）。识别结果只用来决定"章引言从哪开始"，且要求 `## 第X章` 落在本章第一节之前 3000 字符内才算数。
- **结果**：23 条，五本章号全齐（1–5 / 6–10 / 1–3 / 4–5 / 6–8），总字节与原 md 一一对上。
- **教训**：**凡是"教材结构"这种确定性信息，用表写死，不要指望 OCR**。OCR 给的是内容，不是骨架。

### 3.10 「整节消失」多半是标题层级错位，不是内容丢失

- **现场**：必修第一册第二章只解析出 2.1、2.2 两节，人教A版明明有 2.3「二次函数与一元二次方程、不等式」，一度以为转换丢了整节内容。
- **真因**：`grep` 发现原文里有 `# 2.3 二次函数与一元二次方程、不等式`——**H1**，不是 H3。内容一个字没丢，只是标题层级错了，而清洗规则当时只处理 `## N.M`。
- **改法**：清洗时把 `^#{1,3}\s*\d+\.\d+` 一律拉成 H3，`N.M.K`（如 3.1.1）拉成 H4。全五本统计：199 个节标题是 H2、仅 1 个是 H1，但漏掉这一个就少了一整节。
- **教训**：**报"章节丢失"之前，先 grep 内容本身在不在**。层级错位和内容丢失的处理成本差两个数量级——前者改一行正则，后者要重跑半小时。

---

## 4. 验收指标（每本书都要过，不是抽查）

| 指标 | 合格线 | 怎么算 |
|---|---|---|
| 公式还原 | `$$` 块 + 行内 `$` 合计 ≥ 50（数学教材），且含 `\frac` / `^` 等命令 | `check_md.py` |
| base64 残留 | **0 处** `data:image` | `check_md.py` |
| 乱码率 | U+FFFD / 总字符 < 0.1% | `check_md.py` |
| 章节结构 | 二级标题 ≥ 章数（教材 8–10 个） | `check_md.py` |
| 体积 | 教材类 md 一般 300 KB–2 MB；< 30 KB 判 partial | 驱动层 |
| 抽读 | 随机 3 处，公式与表格肉眼对得上 PDF | 人工 |

**不过线就不进库。** 半成品进库会污染后续所有检索与出题。

---

## 5. 后续大批量的排队策略

- **估时只看页面密度，不看文件大小**：185 MB 英语文本 49 min，48 MB 微积分 199 min。数学卷/教材按 `页数 × 0.5~1.2 min` 估。
- **分批 3 本一轮**，跑完质检再下一批。不要一次性把 100 本丢进去——中途 OOM 你分不清是哪本坏了。
- **夜间跑**：转换不烧 token，也不占人，长任务交给 `run_in_background` 或 WMI，第二天看 `_manifest.json`。
- **真题卷优先级高于教材**：真题是判重与评测的刚需（`data/exam_fingerprints.json`），教材是背景。

---

## 6. 还没解决的问题（如实记）

1. **扫描版 vs 文字版未区分**。这批 5 本 18–40 MB，大概率是矢量文字版；若是扫描件，VLM 的 OCR 会引入错字，需要单独跑一遍 `advanced` 对比。
2. **双栏 + 旁注（"思考""探究""观察"栏目）**。MinerU 的阅读顺序可能把边栏插进正文。高中数学教材这种版式很多，切章后要抽检 2–3 章看语句是否连贯。
3. **切分正则是启发式**。人教A版的标题是 `1.1 集合的概念`、`第一章 集合与常用逻辑用语` 两种混排，`split_chapters.py` 原本只认"第N章 / Chapter N"，**必须给教材补 `extra` 正则**，否则整本一条。
4. **入库触发**。`kb_check({rebuild:true})` 只有 DSH 插件能调；本会话没有 `kb_*` 工具，所以 D 盘知识库的索引重建要**用户侧执行**，或等我把条目写好后由 DSH 触发。
5. **没有页级对照**。MinerU 的 `middle.json` 里有 bbox 与页号，目前丢弃了。要精确定位"公式在第几页"，得留这个文件。
