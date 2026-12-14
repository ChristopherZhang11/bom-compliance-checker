"""影子模式参数校验：把协议里"仅电气参数"的约束，与 BOM 物料描述中的参数做比对。

设计原则（重要）：
- 本模块结果**只做参考展示**，绝不参与归档判定：不改动 counts、不影响 can_archive、不产生 CheckFinding。
- 目的是先把「协议要 1140VAC/6300A/3P，BOM 实际是什么」并排给产品经理看，积累一段时间的误报情况后，
  再决定是否让"不符"进入正式判定。
"""

from __future__ import annotations

import re
from typing import Any

from .bom_parser import BomDocument, BomNode
from .checker import EffectiveRule, _locate_nodes

# ---------------------------------------------------------------------------
# 参数识别
# ---------------------------------------------------------------------------

# (维度key, 中文名, 展示单位, 正则, 单位换算系数)。顺序敏感：功率要早于电压，避免 "3kVA" 被当成 "3kV"。
_DIMS: list[tuple[str, str, str, re.Pattern[str], dict[str, float]]] = [
    (
        "power", "功率", "W",
        re.compile(r"(?<![A-Za-z])(\d+(?:\.\d+)?)\s*(kVA|kvar|kW|W)(?![A-Za-z])", re.I),
        {"kva": 1000.0, "kvar": 1000.0, "kw": 1000.0, "w": 1.0},
    ),
    (
        "capacitance", "电容量", "uF",
        re.compile(r"(?<![A-Za-z])(\d+(?:\.\d+)?)\s*(uF|μF|µF|nF|mF|F)(?![A-Za-z0-9])", re.I),
        {"uf": 1.0, "μf": 1.0, "µf": 1.0, "nf": 0.001, "mf": 1000.0, "f": 1_000_000.0},
    ),
    (
        "inductance", "电感量", "mH",
        re.compile(r"(?<![A-Za-z])(\d+(?:\.\d+)?)\s*(mH|uH|μH|µH|H)(?![A-Za-z0-9])", re.I),
        {"mh": 1.0, "uh": 0.001, "μh": 0.001, "µh": 0.001, "h": 1000.0},
    ),
    (
        "resistance", "电阻", "Ω",
        re.compile(r"(?<![A-Za-z])(\d+(?:\.\d+)?)\s*(kΩ|Ω|kohm|ohm)(?![A-Za-z0-9])", re.I),
        {"kω": 1000.0, "ω": 1.0, "kohm": 1000.0, "ohm": 1.0},
    ),
    (
        "voltage", "电压", "V",
        re.compile(r"(?<![A-Za-z])(\d+(?:\.\d+)?)\s*(kV|V)(?:AC|DC|Vac|Vdc)?(?![A-Za-z0-9])", re.I),
        {"kv": 1000.0, "v": 1.0},
    ),
    (
        "current", "电流", "A",
        re.compile(r"(?<![A-Za-z])(\d+(?:\.\d+)?)\s*(kA|mA|A)\s*(?:rms|RMS|Rms|ac|AC|dc|DC|peak|PEAK)?(?![A-Za-z0-9])", re.I),
        {"ka": 1000.0, "ma": 0.001, "a": 1.0},
    ),
]

_RES_FACTORS = {"kω": 1000.0, "ω": 1.0, "kohm": 1000.0, "ohm": 1.0}

# 串联写法：0.10+0.10Ω（两颗 0.1Ω 串联＝0.2Ω）、0.1Ω+0.1Ω
_SERIES_RE = re.compile(
    r"(?<![A-Za-z0-9])(\d+(?:\.\d+)?)\s*(kΩ|Ω|kohm|ohm)?\s*[+＋]\s*(\d+(?:\.\d+)?)\s*(kΩ|Ω|kohm|ohm)(?![A-Za-z0-9])",
    re.I,
)

_POLES_RE = re.compile(r"(?<![A-Za-z0-9])(\d)\s*P(?![A-Za-z0-9])")
_RATIO_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[:：]\s*\d+(?:\.\d+)?\s*A")
_DIM_LABEL = {k: label for k, label, _u, _r, _m in _DIMS}
_DIM_LABEL["poles"] = "极数"
_DIM_UNIT = {k: unit for k, _l, unit, _r, _m in _DIMS}
_DIM_UNIT["poles"] = "P"
_DIM_ORDER = [k for k, *_ in _DIMS] + ["poles"]


def extract_params(text: str) -> dict[str, list[float]]:
    """从一段文本（协议参数列 / BOM 物料描述+型号）中提取各维度数值，统一换算到基准单位。"""
    s = str(text or "")
    out: dict[str, list[float]] = {}
    if not s.strip():
        return out
    for key, _label, _unit, pattern, factors in _DIMS:
        for m in pattern.finditer(s):
            try:
                num = float(m.group(1))
            except (TypeError, ValueError):
                continue
            factor = factors.get(str(m.group(2)).lower())
            if factor is None:
                continue
            val = round(num * factor, 6)
            bucket = out.setdefault(key, [])
            if val not in bucket:
                bucket.append(val)
    for m in _POLES_RE.finditer(s):
        try:
            val = float(int(m.group(1)))
        except (TypeError, ValueError):
            continue
        bucket = out.setdefault("poles", [])
        if val not in bucket:
            bucket.append(val)
    # 串联电阻：0.10+0.10Ω 视为 0.2Ω（两颗串联），避免被当成单颗 0.1Ω 判"电阻不符"
    for m in _SERIES_RE.finditer(s):
        try:
            n1 = float(m.group(1))
            n2 = float(m.group(3))
        except (TypeError, ValueError):
            continue
        f1 = _RES_FACTORS.get(str(m.group(2) or m.group(4)).lower(), 1.0)
        f2 = _RES_FACTORS.get(str(m.group(4)).lower(), 1.0)
        val = round(n1 * f1 + n2 * f2, 6)
        bucket = out.setdefault("resistance", [])
        if val not in bucket:
            bucket.append(val)
    return out


def _fmt_dim(key: str, values: list[float]) -> str:
    unit = _DIM_UNIT.get(key, "")
    parts = []
    for v in values:
        if key == "poles":
            parts.append(f"{int(v)}P")
            continue
        txt = f"{v:.6g}"
        parts.append(f"{txt}{unit}")
    return " / ".join(parts) or "—"


def _close(a: float, b: float) -> bool:
    """参数数值比较：允许 0.5% 相对误差（防止 6300A 与 6300.0A 之类写法差异误判）。"""
    return abs(a - b) <= max(0.01, 0.005 * max(abs(a), abs(b)))


# ---------------------------------------------------------------------------
# 比对
# ---------------------------------------------------------------------------

_STATUS_LABEL = {
    "MATCH": "参数一致",
    "MISMATCH": "参数不符",
    "PARTIAL": "部分一致",
    "UNVERIFIABLE": "BOM 未标参数",
    "NO_SPEC": "协议无可识别参数",
    "NO_DEVICE": "BOM 未找到该器件",
}
# 候选行展示优先级：越靠前越"值得看"
_STATUS_RANK = {"MATCH": 0, "PARTIAL": 1, "MISMATCH": 2, "UNVERIFIABLE": 3, "NO_SPEC": 4}


def compare_params(spec_text: str, bom_text: str) -> dict[str, Any]:
    """协议参数 vs BOM 参数。返回 {status, status_label, reason, dims:[...]}。"""
    # 变比写法（如电流互感器 "6300:1A"）只取一次侧，避免把二次侧 1A 当成要校核的电流
    spec_text = _RATIO_RE.sub(r"\1A", str(spec_text or ""))
    spec = extract_params(spec_text)
    if not spec:
        return {"status": "NO_SPEC", "status_label": _STATUS_LABEL["NO_SPEC"], "reason": "协议这条规则里的参数无法解析成电压/电流/功率等数值", "dims": []}
    bom = extract_params(bom_text)

    dims: list[dict[str, Any]] = []
    bad: list[str] = []
    missing: list[str] = []
    ok: list[str] = []
    for key in _DIM_ORDER:
        spec_vals = spec.get(key)
        if not spec_vals:
            continue
        bom_vals = bom.get(key) or []
        entry: dict[str, Any] = {
            "dim": key,
            "label": _DIM_LABEL.get(key, key),
            "spec": _fmt_dim(key, spec_vals),
        }
        if not bom_vals:
            entry["state"] = "missing"
            entry["bom"] = ""
            missing.append(key)
            dims.append(entry)
            continue
        entry["bom"] = _fmt_dim(key, bom_vals)
        if any(_close(sv, bv) for sv in spec_vals for bv in bom_vals):
            entry["state"] = "ok"
            ok.append(key)
        else:
            entry["state"] = "bad"
            bad.append(key)
        dims.append(entry)

    if bad:
        status = "MISMATCH"
        parts = []
        for d in dims:
            if d["state"] == "bad":
                parts.append(f"{d['label']}不符（协议 {d['spec']}，BOM {d['bom']}）")
            elif d["state"] == "ok":
                parts.append(f"{d['label']}一致（{d['spec']}）")
        reason = "；".join(parts)
    elif missing and not ok:
        status = "UNVERIFIABLE"
        reason = "BOM 物料描述里没有可识别参数（" + "、".join(_DIM_LABEL.get(k, k) for k in missing) + "）"
    elif missing:
        status = "PARTIAL"
        reason = "一致项：" + "、".join(_DIM_LABEL.get(k, k) for k in ok) + "；BOM 未标注：" + "、".join(_DIM_LABEL.get(k, k) for k in missing)
    else:
        status = "MATCH"
        reason = "全部参数一致（" + "、".join(f"{_DIM_LABEL.get(k, k)}" for k in ok) + "）"
    return {"status": status, "status_label": _STATUS_LABEL[status], "reason": reason, "dims": dims}


# ---------------------------------------------------------------------------
# 器件定位（影子模式专用：比正式判定宽松，只求定位到"最像"的行）
# ---------------------------------------------------------------------------

_LOCATE_ALIASES: dict[str, tuple[str, ...]] = {
    "主断路器": ("主断路器", "框架断路器", "塑壳断路器", "断路器"),
    "并网接触器": ("并网接触器", "定子接触器", "接触器"),
    "预充电接触器": ("预充电接触器", "接触器"),
    "网侧IGBT": ("IGBT模块", "IGBT"),
    "机侧IGBT": ("IGBT模块", "IGBT"),
    "Chopper IGBT": ("IGBT模块", "IGBT"),
    "母线电容": ("母线电容", "支撑电容", "电容"),
    "滤波电容": ("滤波电容", "交流电容", "电容"),
    "网侧熔丝": ("熔断器", "熔丝"),
    "配电熔断器": ("熔断器", "熔丝"),
    "软起熔断器": ("熔断器", "熔丝"),
    "网侧防雷器": ("防雷器",),
    "防雷器": ("防雷器",),
    "交换机": ("交换机",),
    "UPS": ("不间断电源", "UPS", "电源"),
    "24VDC电源板": ("电源板", "开关电源"),
    "15VDC电源模块": ("电源板", "驱动电源", "开关电源"),
    "风机/风扇": ("风扇",),
    "网侧电抗": ("电抗器", "电感"),
    "机侧电抗": ("电抗器", "电感"),
    "电流传感器": ("电流传感器", "传感器"),
    "电流互感器": ("电流互感器", "互感器"),
    "网侧功率模块": ("功率模块",),
    "机侧功率模块": ("功率模块",),
}

_EXCLUDE_DESC = ("铜排", "横梁", "套件", "线缆", "电缆", "螺钉", "绝缘膜", "支架", "标签", "紧固件", "包装", "密封圈", "管路")


def _alias_nodes(doc: BomDocument, category: str) -> list[BomNode]:
    """按类别别名宽松反查（排除结构件/线缆等无关行）。影子模式专用。"""
    aliases = _LOCATE_ALIASES.get(category, (category,))
    out: list[BomNode] = []
    for n in doc.nodes:
        if n.level <= 0:
            continue
        desc_u = (n.desc or "").upper()
        if any(k.upper() in desc_u for k in _EXCLUDE_DESC):
            continue
        if not any(a.upper() in desc_u for a in aliases):
            continue
        out.append(n)
    return out


def _locate_for_param(doc: BomDocument, category: str, allowed_models: list[str] | None, source_name: str) -> list[BomNode]:
    """先走正式判定用的定位逻辑；定位不到时按别名宽松反查（会排除结构件/线缆等无关行）。"""
    rule = EffectiveRule(
        category=category,
        allowed_models=list(allowed_models or []),
        allowed_brands=[],
        conditional_brands=[],
        applies_models=[],
        priority_tier=2,
        priority_label="",
        source_name=source_name,
    )
    hits = [n for n in _locate_nodes(doc, rule) if n.level > 0]
    if not hits:
        hits = _alias_nodes(doc, category)

    # 机侧/网侧偏好：类别带方向词时，优先保留自身或父级描述里带同方向的行
    for side in ("机侧", "网侧"):
        if side in category and len(hits) > 1:
            same = [n for n in hits if side in _node_side_text(n)]
            if same:
                hits = same
    return hits


def _node_side_text(node: BomNode) -> str:
    parts = [node.desc or "", node.model or ""]
    parts.extend(node.ancestor_descs or [])
    parts.extend(node.ancestor_models or [])
    return " ".join(parts)


# ---------------------------------------------------------------------------
# 对外主入口
# ---------------------------------------------------------------------------

def build_param_check(
    doc: BomDocument,
    param_rules: list[dict[str, Any]],
    machine_codes: list[str] | None = None,
    max_candidates: int = 3,
) -> dict[str, Any]:
    """对协议中"仅参数"规则逐条与 BOM 比对。返回 {summary, items}，仅用于展示。"""
    codes = [c.upper() for c in (machine_codes or []) if c]
    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    for r in param_rules:
        if not isinstance(r, dict):
            continue
        spec_params = str(r.get("spec_params") or "").strip()
        if not spec_params:
            continue
        applies = [str(x).upper() for x in (r.get("applies_models") or []) if str(x).strip()]
        if applies and codes and not any(c in applies for c in codes):
            continue
        category = str(r.get("category") or "").strip()
        key = (category, spec_params)
        if key in seen:
            continue
        seen.add(key)

        source_name = str(r.get("_source_name") or "")
        nodes = _locate_for_param(doc, category, r.get("allowed_models") or [], source_name)

        def _score(rows: list[BomNode]) -> list[tuple[int, dict[str, Any]]]:
            out: list[tuple[int, dict[str, Any]]] = []
            for n in rows:
                cmp_res = compare_params(spec_params, f"{n.desc or ''} {n.model or ''}")
                out.append((_STATUS_RANK.get(cmp_res["status"], 9), {
                    "row": n.row,
                    "part_no": n.part_no,
                    "desc": n.desc or "",
                    "model": n.model or "",
                    "qty": n.qty,
                    "status": cmp_res["status"],
                    "status_label": cmp_res["status_label"],
                    "reason": cmp_res["reason"],
                }))
            return out

        # 打分：先全部算一遍，再选出"最像"的行优先展示（避免把明显不相干的行放在第一行）
        scored = _score(nodes)
        # 正式定位命中的行里没有一个"参数一致"时，扩大范围按别名反查一遍：
        # 器件确实在 BOM 里、只是被类别排除词（如"风扇组件"、"熔断器"泛类）挡在门外的情况，
        # 影子模式宁可多找几行让人看，也不要凭空报"参数不符"。
        if not scored or min(r for r, _c in scored) > _STATUS_RANK["MATCH"]:
            known = {n.row for n in nodes}
            extra = [n for n in _alias_nodes(doc, category) if n.row not in known]
            if extra:
                scored.extend(_score(extra))
        scored.sort(key=lambda x: (x[0], x[1]["row"]))
        candidates = [c for _r, c in scored[:max_candidates]]

        if not candidates:
            if compare_params(spec_params, "")["status"] == "NO_SPEC":
                status = "NO_SPEC"
                status_label = _STATUS_LABEL["NO_SPEC"]
                reason = "这条协议规则里的参数无法解析成电压/电流/功率等数值，暂不比对"
            else:
                status, status_label = "NO_DEVICE", _STATUS_LABEL["NO_DEVICE"]
                reason = "BOM 中未定位到该器件（名称可能与协议不同，需人工确认）"
        else:
            best = candidates[0]
            status, status_label, reason = best["status"], best["status_label"], best["reason"]

        items.append({
            "category": category,
            "spec_params": spec_params,
            "qty_spec": str(r.get("qty") or ""),
            "source_clause": str(r.get("source_clause") or ""),
            "source_name": source_name,
            "status": status,
            "status_label": status_label,
            "reason": reason,
            "candidates": candidates,
        })

    summary = {"TOTAL": len(items)}
    for st in ("MATCH", "PARTIAL", "MISMATCH", "UNVERIFIABLE", "NO_SPEC", "NO_DEVICE"):
        summary[st] = sum(1 for it in items if it["status"] == st)
    return {"summary": summary, "items": items}
