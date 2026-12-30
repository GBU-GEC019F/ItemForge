# -*- coding: utf-8 -*-
"""数据底校验：每次改完 knowledge.json / formulas.json 都跑一遍。

10 项检查，任一 FAIL 就不该提交。这是数据底唯一的守门人——
A 填规格、A5 判超纲都建立在这两个文件上，错一条会一路错到出题。
"""
import json
import os
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KP_PATH = os.path.join(ROOT, "data", "knowledge.json")
F_PATH = os.path.join(ROOT, "data", "formulas.json")

KP_FIELDS = ["kp_id", "name", "domain", "chapter", "formulas", "prerequisites", "in_scope"]
F_FIELDS = ["formula_id", "latex", "domain", "kp_refs"]

FP_PATH = os.path.join(ROOT, "data", "exam_fingerprints.json")

# 与 data/FP_VOCAB.md 必须一致；改词表要同时改这里
VOCAB = {
    "skeleton": {
        "直接求值", "参数反求", "集合运算", "几何量计算", "数列构造",
        "分布与期望", "性质判定", "解三角形", "解析几何综合", "导数综合",
        "计数与二项式", "统计推断",
    },
    "trap_type": {
        "无", "形式套用", "隐含条件遗漏", "端点与开闭", "分类不全",
        "方向误判", "定义域越界", "符号与绝对值", "多选漏选",
    },
    "question_form": {
        "求值", "求范围", "求最值", "求方程", "求通项",
        "求概率", "求分布列", "证明", "判断",
    },
}
FP_FIELDS = ["fp_id", "year", "paper", "qno", "qtype", "domain",
             "formulas", "skeleton", "trap_type", "question_form", "digest"]

fails, warns = [], []


def fail(msg):
    fails.append(msg)


def warn(msg):
    warns.append(msg)


def main():
    kps = json.load(open(KP_PATH, encoding="utf-8"))
    fms = json.load(open(F_PATH, encoding="utf-8"))

    # 1. 必填字段
    for k in kps:
        for f in KP_FIELDS:
            if f not in k:
                fail(f"{k.get('kp_id', '?')} 缺字段 {f}")
    for f in fms:
        for key in F_FIELDS:
            if key not in f:
                fail(f"{f.get('formula_id', '?')} 缺字段 {key}")

    # 2. ID 唯一
    dup_k = [i for i, c in Counter(k["kp_id"] for k in kps).items() if c > 1]
    dup_f = [i for i, c in Counter(f["formula_id"] for f in fms).items() if c > 1]
    if dup_k:
        fail(f"kp_id 重复：{dup_k}")
    if dup_f:
        fail(f"formula_id 重复：{dup_f}")

    kp_ids = {k["kp_id"] for k in kps}
    fmap = {f["formula_id"]: f for f in fms}

    # 3. 双向引用一致
    for k in kps:
        for fid in k["formulas"]:
            if fid not in fmap:
                fail(f"{k['kp_id']} 引用了不存在的公式 {fid}")
            elif k["kp_id"] not in fmap[fid]["kp_refs"]:
                fail(f"{fid} 的 kp_refs 缺 {k['kp_id']}（双向不一致）")
    for f in fms:
        for kid in f["kp_refs"]:
            if kid not in kp_ids:
                fail(f"{f['formula_id']} 挂了不存在的知识点 {kid}")
            elif f["formula_id"] not in next(x for x in kps if x["kp_id"] == kid)["formulas"]:
                fail(f"{f['formula_id']} 未被 {kid} 的 formulas 引用（双向不一致）")
        if not f["kp_refs"]:
            fail(f"{f['formula_id']} 是孤儿公式（没有任何知识点引用）")

    # 4. 领域一致：公式的 domain 必须等于引用它的知识点的 domain
    kp_dom = {k["kp_id"]: k["domain"] for k in kps}
    for f in fms:
        doms = {kp_dom[k] for k in f["kp_refs"]}
        if len(doms) > 1:
            fail(f"{f['formula_id']} 跨领域引用 {doms}")
        elif doms and f["domain"] not in doms:
            fail(f"{f['formula_id']} 的 domain={f['domain']} 与知识点 {doms} 不符")

    # 5. 先修存在且无环
    for k in kps:
        for p in k["prerequisites"]:
            if p not in kp_ids:
                fail(f"{k['kp_id']} 的先修 {p} 不存在")
    graph = {k["kp_id"]: [p for p in k["prerequisites"] if p in kp_ids] for k in kps}
    color = {}

    def dfs(u, path):
        color[u] = 1
        for v in graph.get(u, []):
            if color.get(v) == 1:
                fail(f"先修成环：{' → '.join(path + [u, v])}")
            elif not color.get(v):
                dfs(v, path + [u])
        color[u] = 2

    for k in kp_ids:
        if not color.get(k):
            dfs(k, [])

    # 6. latex 非空且是数学表达式
    for f in fms:
        lx = f["latex"].strip()
        if len(lx) < 3:
            fail(f"{f['formula_id']} 的 latex 过短：{lx!r}")
        if not any(c in lx for c in "\\=$^_"):
            warn(f"{f['formula_id']} 的 latex 不含数学符号，像纯文字：{lx!r}")

    # 7. chapter 格式
    for k in kps:
        if " · " not in k["chapter"] or "第" not in k["chapter"]:
            fail(f"{k['kp_id']} 的 chapter 格式异常：{k['chapter']}")

    # 8. in_scope
    off = [k["kp_id"] for k in kps if not k["in_scope"]]
    if len(off) > 3:
        warn(f"in_scope=false 有 {len(off)} 个：{off}")

    # 9. 空公式知识点
    empty = [k["kp_id"] for k in kps if not k["formulas"]]
    if empty:
        warn(f"无公式的知识点 {len(empty)} 个（概念课，可接受）：{empty}")

    # 10. 规模
    if len(kps) < 20:
        warn(f"知识点仅 {len(kps)} 个，覆盖可能不足")

    # 11. 真题指纹库（有就校验）
    fp_n = 0
    if os.path.exists(FP_PATH):
        fps = json.load(open(FP_PATH, encoding="utf-8"))
        fp_n = len(fps)
        doms = set(kp_dom.values())
        for it in fps:
            tag = it.get("fp_id", "?")
            for fld in FP_FIELDS:
                if fld not in it:
                    fail(f"{tag} 缺字段 {fld}")
            if it.get("domain") not in doms:
                fail(f"{tag} 的 domain={it.get('domain')!r} 不在 11 类里")
            for fid in it.get("formulas", []):
                if fid not in fmap:
                    fail(f"{tag} 引用了不存在的公式 {fid}")
            for fld, vocab in VOCAB.items():
                if it.get(fld) not in vocab:
                    fail(f"{tag} 的 {fld}={it.get(fld)!r} 不在词表里")
            if it.get("qno") and not (1 <= it["qno"] <= 25):
                fail(f"{tag} 的 qno={it['qno']} 越界")
        for i, c in Counter(x["fp_id"] for x in fps).items():
            if c > 1:
                fail(f"fp_id 重复：{i}")
        key = Counter((x["year"], x["paper"], x["qno"]) for x in fps)
        for k, c in key.items():
            if c > 1:
                fail(f"同一题出现多次：{k}")

    # ---- 报告 ----
    print(f"知识点 {len(kps)} / 公式 {len(fms)} / 领域 {len(set(kp_dom.values()))}"
          + (f" / 真题指纹 {fp_n}" if fp_n else ""))
    print("按领域：" + "、".join(f"{d} {c}" for d, c in Counter(kp_dom.values()).most_common()))
    print()
    for w in warns:
        print(f"  WARN  {w}")
    for f_ in fails:
        print(f"  FAIL  {f_}")
    print()
    if fails:
        print(f"✗ {len(fails)} 项不通过，不要提交")
        sys.exit(1)
    print(f"✓ 全部通过（{len(warns)} 条提醒）")


if __name__ == "__main__":
    main()
