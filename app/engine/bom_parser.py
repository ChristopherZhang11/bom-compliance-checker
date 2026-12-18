"""BOM Excel 解析器：解析层级树（结构级别 L0->L1->L2->L3）并自动识别客户、功率、机型特征。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import openpyxl

# 可选静态客户简称映射（默认留空，运行时自动从数据库客户词表动态加载）
CUSTOMER_SUFFIX_MAP: dict[str, str] = {}


@dataclass
class BomNode:
    row: int
    level: int
    part_no: str
    desc: str
    version: str
    ref_des: str
    qty: Any
    unit: str
    alt_group: str
    is_main: str
    model: str
    brand: str = ""
    parent_row: int | None = None
    ancestors: list[str] = field(default_factory=list)
    ancestor_models: list[str] = field(default_factory=list)
    ancestor_descs: list[str] = field(default_factory=list)

    @property
    def parent_summary(self) -> str:
        if not self.ancestors:
            return "整机顶层"
        return " > ".join(self.ancestors[-2:])


@dataclass
class BomDocument:
    filename: str
    sheet_name: str
    root_part_no: str
    root_desc: str
    root_model: str
    total_rows: int
    nodes: list[BomNode]
    features: dict[str, Any]
    header_row: int = 1


def _extract_features(desc: str, model: str, extra_codes: dict[str, str] | None = None) -> dict[str, Any]:
    text = f"{desc} {model}"
    cmap = dict(CUSTOMER_SUFFIX_MAP)
    if extra_codes:
        for code, name in extra_codes.items():
            c = code.strip().upper()
            if c:
                cmap[c] = c
            if name:
                cmap[name.strip()] = c
    # 1. Customer code: trailing ,XX or -XX (dynamically matches DB customer codes)
    cust_code = None
    alpha_codes = sorted({k for k in cmap if re.fullmatch(r"[A-Z0-9]{2,6}", k)}, key=len, reverse=True)
    if alpha_codes:
        pat = r"[,，\-_\s](" + "|".join(re.escape(c) for c in alpha_codes) + r")\s*$"
        m_cust = re.search(pat, desc.strip(), re.I)
        if m_cust:
            cust_code = cmap.get(m_cust.group(1).upper())
    if not cust_code:
        for k, v in cmap.items():
            if not k.isascii() and len(k) >= 2 and k in desc:
                cust_code = v
                break

    # 2. Power MW: 从物料描述或整机型号中自动识别功率（如 5.0MW / 10MW / 5000kW）
    power_mw = None
    power_source = ""
    desc_mw = None
    m_mw = re.search(r"(\d+(?:\.\d+)?)\s*MW", desc, re.I)
    if m_mw:
        desc_mw = float(m_mw.group(1))
    if desc_mw is not None:
        power_mw = desc_mw
        power_source = f"物料描述 {m_mw.group(0)}"
    if power_mw is None:
        m_mw_any = re.search(r"(\d+(?:\.\d+)?)\s*MW", text, re.I)
        if m_mw_any:
            power_mw = float(m_mw_any.group(1))
            power_source = f"物料描述 {m_mw_any.group(0)}"
    if power_mw is None:
        m_kw = re.search(r"(\d{3,5})\s*kW", text, re.I)
        if m_kw:
            power_mw = round(float(m_kw.group(1)) / 1000.0, 2)
            power_source = f"物料描述 {m_kw.group(0)}"

    # 3. Cooling
    cooling = None
    if "水冷" in text or "液冷" in text:
        cooling = "水冷"
    elif "风冷" in text:
        cooling = "风冷"

    # 4. Levels
    levels = None
    if "三电平" in text or "3电平" in text:
        levels = 3
    elif "两电平" in text or "二电平" in text or "2电平" in text:
        levels = 2

    # 5. Site (海上 / 陆上)
    site = None
    if "海上" in text or "海机" in text:
        site = "海上"
    elif "陆上" in text or "陆机" in text:
        site = "陆上"

    # 6. Topology
    topology = None
    if "双馈" in text or "DF" in model.upper():
        topology = "双馈"
    elif "全功率" in text:
        topology = "全功率"

    return {
        "customer_code": cust_code,
        "power_mw": power_mw,
        "power_source": power_source,
        "cooling": cooling,
        "levels": levels,
        "site": site,
        "topology": topology,
        "root_model": model,
        "root_desc": desc,
    }


def _find_header_cols(ws) -> tuple[int, dict[str, int]]:
    """自动定位表头行及各列索引（兼容多级 BOM 表、招投标配置清单与采购 AVL 表格）。"""
    aliases = {
        "level": ["结构级别", "层级", "级别", "层次", "level"],
        "part_no": ["编号", "物料编码", "物料号", "料号", "子件编码", "设备编号", "sku", "part_no", "item_id", "序号"],
        "desc": ["物料描述", "物料名称", "名称及规格", "描述", "规格描述", "设备名称", "货物名称", "产品名称", "分项名称", "采购品名", "品名", "item", "item name", "description", "desc"],
        "version": ["业务版本", "版本", "version"],
        "ref_des": ["位号", "设计位号", "ref"],
        "qty": ["用量", "数量", "单机用量", "采购数量", "投标数量", "qty"],
        "unit": ["单位", "unit"],
        "alt_group": ["替代组", "替代"],
        "is_main": ["是否主料", "主料"],
        "brand": ["品牌", "厂家", "生产厂家", "供应商", "制造商", "投标品牌", "推荐品牌", "中标品牌", "brand", "vendor", "supplier", "manufacturer"],
        "model": ["厂家型号", "规格型号", "型号", "制造商型号", "品牌型号", "投标型号", "设备型号", "配置型号", "推荐型号", "model", "spec"],
    }
    for r in range(1, min(10, ws.max_row + 1)):
        row_vals = [str(ws.cell(r, c).value or "").strip() for c in range(1, ws.max_column + 1)]
        col_map: dict[str, int] = {}
        for key, names in aliases.items():
            for idx, val in enumerate(row_vals, 1):
                if val in names or any(n.lower() == val.lower() for n in names):
                    col_map[key] = idx
                    break
        if "desc" in col_map and any(k in col_map for k in ("model", "brand", "part_no")):
            return r, col_map
    # Fallback to standard 13-col ERP BOM layout
    return 1, {
        "level": 1, "part_no": 2, "desc": 3, "version": 4,
        "ref_des": 5, "qty": 6, "unit": 7, "alt_group": 8,
        "is_main": 9, "model": 13,
    }


def parse_bom(filepath: str | Path, extra_codes: dict[str, str] | None = None) -> BomDocument:
    path = Path(filepath)
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.active
    header_row, cmap = _find_header_cols(ws)

    def cell(r: int, key: str) -> str:
        c = cmap.get(key)
        if not c:
            return ""
        v = ws.cell(r, c).value
        return "" if v is None else str(v).strip()

    nodes: list[BomNode] = []
    has_level_col = "level" in cmap
    # stack holds (level, row, short_desc, model, full_desc)
    stack: list[tuple[int, int, str, str, str]] = []
    root_pn, root_desc, root_model = "", "", ""

    for r in range(header_row + 1, ws.max_row + 1):
        desc = cell(r, "desc")
        pn = cell(r, "part_no")
        model = cell(r, "model")
        brand = cell(r, "brand")
        if not desc and not pn and not model and not brand:
            continue

        lvl_raw = cell(r, "level")
        m_lvl = re.search(r"\d+", lvl_raw)
        lvl = int(m_lvl.group()) if m_lvl else 1

        if (lvl == 0 and not root_pn) or (has_level_col and r == header_row + 1 and not root_pn):
            root_pn, root_desc, root_model = pn, desc, model

        while stack and stack[-1][0] >= lvl:
            stack.pop()

        parent_row = stack[-1][1] if stack else None
        ancestors = [s[2] for s in stack if s[0] > 0]
        anc_models = [s[3] for s in stack if s[0] > 0 and s[3] and s[3] != "/"]
        anc_descs = [s[4] for s in stack if s[0] > 0 and s[4]]

        qty_c = cmap.get("qty")
        qty_val = ws.cell(r, qty_c).value if qty_c else None

        node = BomNode(
            row=r,
            level=lvl,
            part_no=pn,
            desc=desc,
            version=cell(r, "version"),
            ref_des=cell(r, "ref_des"),
            qty=qty_val,
            unit=cell(r, "unit"),
            alt_group=cell(r, "alt_group"),
            is_main=cell(r, "is_main"),
            model=model,
            brand=brand,
            parent_row=parent_row,
            ancestors=ancestors,
            ancestor_models=anc_models,
            ancestor_descs=anc_descs,
        )
        nodes.append(node)

        short_label = desc.split(",")[0]
        if len(desc.split(",")) >= 2:
            short_label = ",".join(desc.split(",")[:2])
        if model and model != "/":
            short_label = f"{short_label}[{model}]"
        stack.append((lvl, r, short_label[:55], model, desc))

    if not root_desc:
        root_desc = path.stem

    features = _extract_features(root_desc, root_model, extra_codes=extra_codes)
    return BomDocument(
        filename=path.name,
        sheet_name=ws.title,
        root_part_no=root_pn,
        root_desc=root_desc,
        root_model=root_model,
        total_rows=ws.max_row,
        nodes=nodes,
        features=features,
        header_row=header_row,
    )
