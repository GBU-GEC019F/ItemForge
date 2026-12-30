"""查阅模块。owner: C。

输入：spec（规格全文）、kb（run.py 从 data/ 读好的 {"formulas": [...], "knowledge": [...]})
输出：约束集 dict（字段见 AGENTS §4.2）

职责边界（架构 §4.2）：
  - 按领域检索知识点与公式
  - 生成约束集，包括解法工具白名单与黑名单 —— 这是防止 A3 用超纲工具的关键
  - 做前置依赖检查，确认所需知识学生已学

明确不做：不指定具体解题步骤，不说"这题应该用构造法"。
          方法层面的决策留给 A3，A2 只划定可行域。

不读写文件、不建目录、不调模型 —— 落盘只由 run.py 做。
"""
from __future__ import annotations

from typing import Any

from .contracts import ContractError

# 按领域给定的参数形式、条件形式、解法工具。
# 这些是"可行域"词表，不是解题指令：列出允许/禁止的工具类别，不规定用哪一个。
DOMAIN_PROFILE: dict[str, dict[str, Any]] = {
    "集合与逻辑": {
        "parameter_ranges": {"集合元素": "有限集或区间端点", "量词域": "给定全集 U"},
        "allowed_condition_forms": ["集合描述法", "列举法", "包含关系", "量词陈述"],
        "solution_tools_allowed": ["集合运算", "文氏图", "量词否定规则"],
        "solution_tools_banned": ["公理化集合论", "基数比较"],
    },
    "函数": {
        "parameter_ranges": {"x": "实数", "a": "非零实数", "区间": "给定闭区间或开区间"},
        "allowed_condition_forms": ["解析式", "单调性陈述", "奇偶性陈述", "函数值条件"],
        "solution_tools_allowed": ["单调性定义", "奇偶性定义", "图像分析", "换元"],
        "solution_tools_banned": ["洛必达法则", "泰勒展开", "实变函数工具"],
    },
    "三角函数": {
        "parameter_ranges": {"角度": "弧度", "omega": "正数", "相位": "实数", "边长": "正实数"},
        "allowed_condition_forms": ["三角恒等式", "角度范围", "周期条件", "边角关系"],
        "solution_tools_allowed": ["和差公式", "二倍角公式", "辅助角公式", "单位圆", "正弦定理", "余弦定理", "三角形面积公式"],
        "solution_tools_banned": ["复数指数形式", "傅里叶变换"],
    },
    "向量与复数": {
        "parameter_ranges": {"模长": "非负实数", "坐标": "实数", "辐角": "弧度"},
        "allowed_condition_forms": ["向量等式", "数量积条件", "复数代数形式"],
        "solution_tools_allowed": ["坐标法", "数量积"],
        "solution_tools_banned": ["复数三角形式的深入运用", "矩阵变换"],
    },
    "数列": {
        "parameter_ranges": {"n": "正整数", "a1": "实数", "公差公比": "实数"},
        "allowed_condition_forms": ["递推关系", "首项", "单调性陈述", "前 n 项和条件"],
        "solution_tools_allowed": ["构造辅助数列", "数学归纳法", "裂项相消", "递推展开"],
        "solution_tools_banned": ["特征方程", "母函数", "极限"],
    },
    "导数": {
        "parameter_ranges": {"x": "定义域内实数", "a": "实数", "区间": "给定区间"},
        "allowed_condition_forms": ["函数解析式", "导数符号条件", "极值点条件"],
        "solution_tools_allowed": ["求导法则", "单调性判定", "极值判别", "数形结合"],
        "solution_tools_banned": ["洛必达法则", "高阶泰勒展开", "偏导数"],
    },
    "解析几何": {
        "parameter_ranges": {"坐标": "实数", "a,b,c": "正数且满足曲线条件", "斜率": "实数或不存在"},
        "allowed_condition_forms": ["曲线方程", "点坐标", "位置关系", "距离条件"],
        "solution_tools_allowed": ["联立方程", "韦达定理", "弦长公式", "参数法"],
        "solution_tools_banned": ["射影几何", "二次曲线一般理论", "极坐标"],
    },
    "立体几何": {
        "parameter_ranges": {"长度": "正数", "角度": "0 到 pi", "体积": "正数"},
        "allowed_condition_forms": ["垂直关系", "平行关系", "长度条件", "二面角条件"],
        "solution_tools_allowed": ["空间向量", "法向量", "体积公式", "传统综合法"],
        "solution_tools_banned": ["张量", "微分几何", "坐标变换群"],
    },
    "概率": {
        "parameter_ranges": {"概率": "0 到 1", "次数": "非负整数", "取值": "随机变量可取值"},
        "allowed_condition_forms": ["概率值", "独立性陈述", "分布列", "条件概率"],
        "solution_tools_allowed": ["古典概型", "条件概率", "全概率公式", "二项分布"],
        "solution_tools_banned": ["测度论", "随机过程", "极限定理"],
    },
    "统计": {
        "parameter_ranges": {"样本量": "正整数", "均值方差": "实数或非负实数", "显著性": "0 到 1"},
        "allowed_condition_forms": ["样本数据", "分布参数", "列联表", "回归系数"],
        "solution_tools_allowed": ["样本统计量", "独立性检验", "线性回归", "频率估计"],
        "solution_tools_banned": ["贝叶斯推断", "假设检验的深入理论", "非参数统计"],
    },
    "计数原理": {
        "parameter_ranges": {"n,m": "非负整数且 m<=n", "类别数": "正整数"},
        "allowed_condition_forms": ["选取规则", "排列要求", "分组条件"],
        "solution_tools_allowed": ["分类加法", "分步乘法", "排列组合公式", "二项式定理"],
        "solution_tools_banned": ["生成函数", "递推关系的特征根法"],
    },
}

DEFAULT_PROFILE: dict[str, Any] = {
    "parameter_ranges": {"参数": "按题面给定的实数范围"},
    "allowed_condition_forms": ["显式条件", "数值条件", "关系条件"],
    "solution_tools_allowed": ["代数变形", "基本初等函数工具"],
    "solution_tools_banned": ["超纲工具", "大学数学工具"],
}

# 这些工具出现在 spec 的禁用模板里时，也要进 banned，防止 A3 换皮使用
BAN_HINTS = ("特征方程", "母函数", "极限", "洛必达", "泰勒", "生成函数", "测度", "矩阵")


def _closure(roots: list[str], knowledge: dict[str, dict[str, Any]]) -> list[str]:
    """先修闭包：K 需要 P，P 又有自己的先修，全部递归收进来。"""
    seen: set[str] = set()
    stack = list(roots)
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        node = knowledge.get(cur)
        if node:
            stack.extend(node.get("prerequisites") or [])
    return sorted(seen)


def build_constraints(spec: dict[str, Any], kb: dict[str, Any]) -> dict[str, Any]:
    knowledge = {k["kp_id"]: k for k in kb.get("knowledge", [])}
    formulas = {f["formula_id"]: f for f in kb.get("formulas", [])}

    kps = list(spec.get("knowledge_points") or [])
    missing = [kp for kp in kps if kp not in knowledge]
    if missing:
        # 规格错要让人看见，不给默认值兜底
        raise ContractError(f"知识点不在 knowledge.json 里：{missing}")

    required = list(spec.get("required_formulas") or [])
    gap = [f for f in required if f not in formulas]
    if gap:
        raise ContractError(f"required_formulas 不在 formulas.json 里：{gap}")

    # 规格点名的公式 + 这些知识点自带的公式，去重后作为允许集
    derived = {f for kp in kps for f in (knowledge[kp].get("formulas") or [])}
    allowed = list(dict.fromkeys(required + sorted(derived - set(required))))

    # 领域词表：spec.domain 可以有多个，按出现顺序合并
    domains = list(spec.get("domain") or [])
    profiles = [DOMAIN_PROFILE.get(d, DEFAULT_PROFILE) for d in domains] or [DEFAULT_PROFILE]

    def merged(key: str) -> Any:
        out: Any = {}
        for p in profiles:
            part = p[key]
            if isinstance(part, dict):
                out.update(part)
            elif isinstance(part, list):
                out = list(dict.fromkeys((out if isinstance(out, list) else []) + part))
        return out

    # 先修闭包 + 超纲检查：看知识点的 in_scope，不看公式在不在池里
    prereq = _closure(kps, knowledge)
    unlearned = [p for p in prereq if not knowledge.get(p, {}).get("in_scope", False)]

    banned_tools = list(merged("solution_tools_banned"))
    forbidden = list(spec.get("forbidden_patterns") or [])
    # 规格里显式禁用某工具时，也推进黑名单，防止 A3 换皮使用
    for text in forbidden:
        for hint in BAN_HINTS:
            if hint in text and hint not in banned_tools:
                banned_tools.append(hint)

    # 给 A3 的可读信息：spec 与 allowed_formulas 里只有编号，模型看不到「考什么」，
    # 换知识点后提示词几乎没差别，就会一直出同一类题。
    kp_detail = [
        {
            "kp_id": kp,
            "name": knowledge[kp].get("name", ""),
            "domain": knowledge[kp].get("domain", ""),
            "chapter": knowledge[kp].get("chapter", ""),
        }
        for kp in kps
    ]
    formula_detail = [
        {
            "formula_id": fid,
            "name": formulas.get(fid, {}).get("name", ""),
            "latex": formulas.get(fid, {}).get("latex", ""),
        }
        for fid in allowed
    ]

    return {
        "spec_id": spec.get("spec_id"),
        "allowed_formulas": allowed,
        "knowledge_points": kp_detail,
        "allowed_formulas_detail": formula_detail,
        "parameter_ranges": merged("parameter_ranges"),
        "allowed_condition_forms": merged("allowed_condition_forms"),
        "forbidden_templates": forbidden,
        "prerequisite_check": {
            "required": prereq,
            "learned": not unlearned,
            "unlearned": unlearned,   # 超纲时把具体知识点暴露出来，便于 A5 归因
        },
        "solution_tools_allowed": merged("solution_tools_allowed"),
        "solution_tools_banned": banned_tools,
        "domain": domains,
    }
