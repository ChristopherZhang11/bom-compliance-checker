"""ERP 物料主数据索引（物料编码 + 名称 + 厂家型号 -> 厂家简称 / ERP 分类）。

用于“仅针对厂家/品牌校核”以及品牌补全场景：
1. 优先按 (物料编码/主码, 厂家型号) 精准定位厂家简称（支持同编码下多厂家的精准拆分）。
2. 当 BOM 厂家型号为空或“/”时，可直接按物料编码匹配对应厂家简称。
3. 支持通过物料编码查询 ERP 分类名称（如 260602->IGBT、130805->断路器、130305->中间继电器），
   辅助未在硬编码定位表中的通用器件大类实现精准定位，且不与原有型号校核逻辑冲突。
"""

from __future__ import annotations

import csv
import io
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import openpyxl

from .matching import canon_brand, infer_brand, normalize_model

CATALOG_PATH = Path(__file__).resolve().parent.parent / "data" / "material_catalog.csv"
CATALOG_BACKUP_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "catalog_backups"
CSV_FIELDS = ["cat_code", "cat_name", "cat_name_en", "part_no", "desc", "model", "brand", "brand_zh", "brand_en"]

# 无歧义的 ERP 4 位物料编码前缀 -> 大类名称（兜底未收录进 CSV 的新编码）
ERP_PREFIX4_CATEGORY: dict[str, tuple[str, str]] = {
    "1301": ("130101", "熔断器"),
    "1303": ("130305", "中间继电器"),
    "1304": ("130401", "接触器"),
    "1306": ("130601", "微型断路器"),
    "1307": ("130702", "防雷器"),
    "1308": ("130805", "断路器"),
    "1309": ("130902", "隔离开关"),
    "1312": ("131202", "风扇"),
    "1322": ("1322", "UPS"),
    "2521": ("252101", "开关电源"),
    "2606": ("260602", "IGBT"),
    "2902": ("2902", "机械温控开关"),
    "2904": ("2904", "PT电压互感器"),
}

# 附件/非本体排除词（避免误把成套电缆、安装支架、套件、单板等当作本体器件；不误杀带“电缆长度/线缆300mm”的风扇本体）
ACCESSORY_EXCLUDE_KWS = (
    "成套电缆", "电源电缆", "控制电缆", "信号电缆", "反馈电缆", "电缆组件", "连接线缆",
    "套件", "支架", "标签", "标牌", "绝缘膜", "绝缘板", "绝缘件",
    "底座", "铜排", "母排", "网罩", "滤网", "橡胶", "制成板", "成品板", "委外成品板",
    "驱动板", "辅助板", "检测板", "控制板", "接口板", "转接板", "单板",
    "风扇组件", "风机组件", "制造模块/组件", "插座", "电池包", "塑胶件", "金属件", "钣金件",
)

# 协议器件类别名 <-> ERP 物料库名称（含英文别名）对应关系
CATEGORY_TO_ERP_NAMES: dict[str, set[str]] = {
    "IGBT": {"IGBT", "IGBT MODULE"},
    "主断路器": {"断路器", "CIRCUIT BREAKER / ACB / MCCB"},
    "断路器": {"断路器", "CIRCUIT BREAKER / ACB / MCCB"},
    "微型断路器": {"微型断路器", "MINIATURE CIRCUIT BREAKER / MCB"},
    "塑壳断路器": {"断路器", "CIRCUIT BREAKER / ACB / MCCB"},
    "隔离开关": {"隔离开关", "ISOLATOR / DISCONNECTOR / LOAD SWITCH"},
    "中间继电器": {"中间继电器", "INTERMEDIATE RELAY"},
    "并网接触器": {"接触器", "CONTACTOR"},
    "预充电接触器": {"接触器", "CONTACTOR"},
    "接触器": {"接触器", "CONTACTOR"},
    "熔断器": {"熔断器", "FUSE"},
    "防雷器": {"防雷器", "SURGE PROTECTION DEVICE / SPD"},
    "网侧防雷器": {"防雷器", "SURGE PROTECTION DEVICE / SPD"},
    "风机/风扇": {"风扇", "FAN / BLOWER"},
    "UPS": {"UPS", "UPS / UNINTERRUPTIBLE POWER SUPPLY"},
    "开关电源": {"开关电源", "SWITCHING POWER SUPPLY / SMPS"},
    "24VDC电源板": {"开关电源", "SWITCHING POWER SUPPLY / SMPS"},
    "15VDC电源模块": {"开关电源", "SWITCHING POWER SUPPLY / SMPS"},
    "直流电容": {"直流电容", "DC CAPACITOR / DC-LINK CAPACITOR"},
    "母线电容": {"直流电容", "DC CAPACITOR / DC-LINK CAPACITOR"},
    "交流电容": {"交流电容", "AC CAPACITOR / FILTER CAPACITOR"},
    "滤波电容": {"交流电容", "AC CAPACITOR / FILTER CAPACITOR"},
    "电抗器": {"电抗器", "REACTOR / INDUCTOR / CHOKE"},
    "网侧电抗": {"电抗器", "REACTOR / INDUCTOR / CHOKE"},
    "机侧电抗": {"电抗器", "REACTOR / INDUCTOR / CHOKE"},
    "三相变压器": {"三相变压器", "THREE-PHASE TRANSFORMER / AUXILIARY TRANSFORMER"},
    "辅助变压器": {"三相变压器", "THREE-PHASE TRANSFORMER / AUXILIARY TRANSFORMER"},
    "电流传感器": {"霍尔电流互感器", "HALL CURRENT SENSOR / CURRENT TRANSDUCER"},
    "霍尔电流互感器": {"霍尔电流互感器", "HALL CURRENT SENSOR / CURRENT TRANSDUCER"},
    "电流互感器": {"CT电流互感器", "CURRENT TRANSFORMER / CT"},
    "CT电流互感器": {"CT电流互感器", "CURRENT TRANSFORMER / CT"},
    "PT电压互感器": {"PT电压互感器", "VOLTAGE TRANSFORMER / POTENTIAL TRANSFORMER / PT"},
    "电压互感器": {"PT电压互感器", "VOLTAGE TRANSFORMER / POTENTIAL TRANSFORMER / PT"},
    "机械温控开关": {"机械温控开关", "MECHANICAL THERMOSTAT / TEMPERATURE SWITCH"},
    "温控开关": {"机械温控开关", "MECHANICAL THERMOSTAT / TEMPERATURE SWITCH"},
    "加热器": {"加热器", "HEATER"},
    "加热膜": {"加热膜", "HEATING FILM"},
    "CHOPPER泄放电阻": {"CHOPPER泄放电阻", "CHOPPER RESISTOR / BRAKING RESISTOR"},
    "Chopper电阻": {"CHOPPER泄放电阻", "CHOPPER RESISTOR / BRAKING RESISTOR"},
    "Du/Dt电阻、软启电阻、加热电阻": {"Du/Dt电阻、软启电阻、加热电阻", "DU/DT RESISTOR / PRE-CHARGE RESISTOR / HEATING RESISTOR"},
}


@dataclass(frozen=True)
class CatalogRow:
    cat_code: str
    cat_name: str
    cat_name_en: str
    part_no: str
    desc: str
    model: str
    norm_model: str
    brand_raw: str
    brand_zh: str
    brand_en: str
    brand_canon: str


class MaterialCatalog:
    def __init__(self, csv_path: Path = CATALOG_PATH) -> None:
        self.csv_path = csv_path
        self.rows: list[CatalogRow] = []
        self.by_exact_pno: dict[str, list[CatalogRow]] = {}
        self.by_base_pno: dict[str, list[CatalogRow]] = {}
        self.by_norm_model: dict[str, list[CatalogRow]] = {}
        self.all_brands_raw: set[str] = set()
        self.all_brands_canon: set[str] = set()
        self._load()

    @staticmethod
    def _base_pno(part_no: str) -> str:
        p = (part_no or "").strip().upper()
        # 常见 ERP 子码规则：8位以上数字 + 尾字母(A/B/C/D...)，例如 10010001A -> 10010001
        m = re.match(r"^(\d{8,})[A-Z]{1,2}$", p)
        return m.group(1) if m else p

    def _load(self) -> None:
        if not self.csv_path.exists():
            return
        with self.csv_path.open("r", encoding="utf-8-sig", newline="") as fp:
            reader = csv.DictReader(fp)
            for row in reader:
                pno = (row.get("part_no") or row.get("编号") or "").strip().upper()
                if not pno:
                    continue
                cat_code = (row.get("cat_code") or row.get("分类") or "").strip()
                cat_name = (row.get("cat_name") or row.get("名称") or "").strip()
                cat_name_en = (row.get("cat_name_en") or "").strip()
                desc = (row.get("desc") or row.get("物料描述") or "").strip()
                model = (row.get("model") or row.get("厂家型号") or "").strip()
                brand_raw = (row.get("brand") or row.get("厂家简称") or "").strip()
                brand_zh = (row.get("brand_zh") or brand_raw).strip()
                brand_en = (row.get("brand_en") or brand_raw).strip()
                brand_canon = canon_brand(brand_raw) or canon_brand(brand_zh) or canon_brand(brand_en)
                nm = normalize_model(model)
                item = CatalogRow(
                    cat_code=cat_code,
                    cat_name=cat_name,
                    cat_name_en=cat_name_en,
                    part_no=pno,
                    desc=desc,
                    model=model,
                    norm_model=nm,
                    brand_raw=brand_raw,
                    brand_zh=brand_zh,
                    brand_en=brand_en,
                    brand_canon=brand_canon,
                )
                self.rows.append(item)
                self.by_exact_pno.setdefault(pno, []).append(item)
                base = self._base_pno(pno)
                self.by_base_pno.setdefault(base, []).append(item)
                if nm and len(nm) >= 4:
                    self.by_norm_model.setdefault(nm, []).append(item)
                if brand_raw:
                    self.all_brands_raw.add(brand_raw)
                if brand_canon:
                    self.all_brands_canon.add(brand_canon)

    @staticmethod
    def _model_matches_row(norm_alt: str, row_norm: str) -> bool:
        if not norm_alt or not row_norm:
            return False
        if norm_alt == row_norm:
            return True
        if len(norm_alt) >= 5 and len(row_norm) >= 5:
            if norm_alt.startswith(row_norm) or row_norm.startswith(norm_alt):
                return True
        return False

    def lookup_part_category(self, part_no: str) -> tuple[str, str]:
        """按物料编码查询 ERP (分类号, 名称)，如 ('260602', 'IGBT')。"""
        p = (part_no or "").strip().upper()
        if not p:
            return "", ""
        hits = self.by_exact_pno.get(p) or self.by_base_pno.get(self._base_pno(p))
        if hits:
            return hits[0].cat_code, hits[0].cat_name
        if len(p) >= 4 and p[:4] in ERP_PREFIX4_CATEGORY:
            return ERP_PREFIX4_CATEGORY[p[:4]]
        return "", ""

    def lookup_brands(
        self,
        part_no: str,
        alt_model: str = "",
        bom_desc: str = "",
    ) -> tuple[list[str], str]:
        """综合物料编码、厂家型号与物料主数据解析规范厂家列表，返回 (brands, source_label)。

        优先级：
        1. 物料编码(含主/子码) + 厂家型号 精准匹配物料主数据
        2. 厂家型号为空时，直接按物料编码查物料主数据
        3. 物料编码在主数据中仅对应单一厂家（且型号前缀不冲突）
        4. 全局物料主数据按厂家型号精准匹配（按编码大类/描述消歧）
        5. 兜底走原型号前缀推断词库 infer_brand(alt_model)
        """
        p = (part_no or "").strip().upper()
        alt = (alt_model or "").strip()
        if alt == "/":
            alt = ""
        norm_alt = normalize_model(alt) if alt else ""

        pno_rows = self.by_exact_pno.get(p) or (self.by_base_pno.get(self._base_pno(p)) if p else None) or []

        # 1. 编码 + 型号精准匹配
        if pno_rows and norm_alt:
            exact_hits = [r for r in pno_rows if r.norm_model == norm_alt and r.brand_canon]
            if not exact_hits:
                exact_hits = [r for r in pno_rows if self._model_matches_row(norm_alt, r.norm_model) and r.brand_canon]
            if exact_hits:
                brands = list(dict.fromkeys(r.brand_canon for r in exact_hits))
                return brands, "物料编码+型号库"

        # 2. BOM 厂家型号为空时，按物料编码直接取主数据厂家
        if pno_rows and not norm_alt:
            brands = list(dict.fromkeys(r.brand_canon for r in pno_rows if r.brand_canon))
            if brands:
                return brands, "物料编码库"

        # 3. 编码唯一厂家（即使 BOM 型号写法有细微括号/后缀差异也能稳健命中）
        inferred = infer_brand(alt) if alt else ""
        if pno_rows:
            unique_brands = list(dict.fromkeys(r.brand_canon for r in pno_rows if r.brand_canon))
            if len(unique_brands) == 1:
                if not inferred or inferred == unique_brands[0]:
                    return unique_brands, "物料编码库"

        # 4. 全局物料库按规范化厂家型号精确匹配
        if norm_alt and norm_alt in self.by_norm_model:
            g_rows = [r for r in self.by_norm_model[norm_alt] if r.brand_canon]
            if g_rows:
                # 若能用编码大类消歧，优先同大类
                _, p_cat = self.lookup_part_category(p)
                if p_cat:
                    same_cat = [r for r in g_rows if r.cat_name == p_cat]
                    if same_cat:
                        g_rows = same_cat
                brands = list(dict.fromkeys(r.brand_canon for r in g_rows))
                return brands, "型号物料库"

        # 5. 兜底原型号前缀词库
        if inferred:
            return [inferred], "型号前缀推断"

        return [], ""

    def node_matches_erp_category(self, part_no: str, desc: str, category: str) -> bool:
        """通过物料编码的 ERP 大类名称（中英文、大小写无关）判断 BOM 行是否属于指定器件类别（排除线缆/套件/单板等附件）。"""
        d = desc or ""
        if any(ex in d for ex in ACCESSORY_EXCLUDE_KWS):
            return False
        _, erp_name = self.lookup_part_category(part_no)
        if not erp_name:
            return False
        p = (part_no or "").strip().upper()
        hits = self.by_exact_pno.get(p) or self.by_base_pno.get(self._base_pno(p)) or []
        erp_en = hits[0].cat_name_en.upper() if hits and hits[0].cat_name_en else ""
        erp_u = erp_name.upper()
        cat_u = (category or "").strip().upper()
        targets = CATEGORY_TO_ERP_NAMES.get(category)
        if targets:
            t_up = {t.upper() for t in targets}
            if erp_u in t_up or (erp_en and erp_en in t_up):
                return True
        if cat_u == erp_u or (erp_en and cat_u and cat_u in erp_en):
            return True
        return len(cat_u) >= 2 and (cat_u in erp_u or (erp_en and cat_u in erp_en))

    def stats(self) -> dict[str, Any]:
        mtime = ""
        if self.csv_path.exists():
            mtime = datetime.fromtimestamp(self.csv_path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        return {
            "rows": len(self.rows),
            "unique_part_nos": len(self.by_exact_pno),
            "unique_brands": len(self.all_brands_canon),
            "updated_at": mtime,
            "csv_path": str(self.csv_path),
        }

    def search(self, query: str = "", limit: int = 50) -> list[dict[str, str]]:
        q = (query or "").strip().upper()
        out: list[dict[str, str]] = []
        for r in self.rows:
            if q:
                blob = f"{r.part_no} {r.model} {r.brand_raw} {r.brand_zh} {r.brand_en} {r.cat_name} {r.desc}".upper()
                if q not in blob:
                    continue
            out.append({
                "cat_code": r.cat_code,
                "cat_name": r.cat_name,
                "cat_name_en": r.cat_name_en,
                "part_no": r.part_no,
                "desc": r.desc,
                "model": r.model,
                "brand": r.brand_raw,
                "brand_zh": r.brand_zh,
                "brand_en": r.brand_en,
            })
            if len(out) >= limit:
                break
        return out


# 表头别名映射：自动兼容 ERP 导出的中英文列名（编号/编码/物料编码、厂家/厂家简称/品牌、型号/厂家型号等）
_COL_ALIASES: dict[str, tuple[str, ...]] = {
    "part_no": ("part_no", "物料编码", "编码", "编号", "料号", "物料号", "存货编码", "itemcode", "partno", "code"),
    "model": ("model", "厂家型号", "规格型号", "器件型号", "型号", "制造商型号", "mfrpartno", "mpn"),
    "brand": ("brand", "厂家简称", "生产厂家", "制造商", "厂家", "品牌", "供应商", "manufacturer", "vendor"),
    "brand_zh": ("brand_zh", "中文品牌", "厂家中文", "中文简称"),
    "brand_en": ("brand_en", "英文品牌", "厂家英文", "英文简称"),
    "desc": ("desc", "物料描述", "描述", "品名规格", "物料说明", "description"),
    "cat_code": ("cat_code", "分类号", "分类编码", "类别编码", "分类", "大类编码"),
    "cat_name": ("cat_name", "分类名称", "物料名称", "器件类别", "大类", "名称", "category"),
    "cat_name_en": ("cat_name_en", "英文名称", "英文分类", "category_en"),
}


def _match_header_col(header: str) -> str | None:
    h = re.sub(r"[\s_\-（）()【】\[\]:：/]+", "", (header or "").strip()).lower()
    if not h:
        return None
    for field, aliases in _COL_ALIASES.items():
        for a in aliases:
            na = re.sub(r"[\s_\-（）()【】\[\]:：/]+", "", a).lower()
            if h == na:
                return field
    # 次级包含匹配（例如 "ERP物料编码"、"厂家简称(中)"）
    for field, aliases in _COL_ALIASES.items():
        for a in aliases:
            na = re.sub(r"[\s_\-（）()【】\[\]:：/]+", "", a).lower()
            if len(na) >= 2 and na in h:
                return field
    return None


def _normalize_import_row(raw: dict[str, Any], fallback_cat: str = "") -> dict[str, str] | None:
    pno = str(raw.get("part_no") or "").strip().upper()
    # 去掉 Excel 数字自动带出的 ".0"
    if re.fullmatch(r"\d+\.0", pno):
        pno = pno[:-2]
    if not pno:
        return None
    model = str(raw.get("model") or "").strip()
    brand = str(raw.get("brand") or "").strip()
    brand_zh = str(raw.get("brand_zh") or brand).strip()
    brand_en = str(raw.get("brand_en") or brand).strip()
    if not brand:
        brand = brand_zh or brand_en
    cat_code = str(raw.get("cat_code") or "").strip()
    if re.fullmatch(r"\d+\.0", cat_code):
        cat_code = cat_code[:-2]
    cat_name = str(raw.get("cat_name") or fallback_cat or "").strip()
    if not cat_code and len(pno) >= 4 and pno[:4] in ERP_PREFIX4_CATEGORY:
        cat_code, auto_name = ERP_PREFIX4_CATEGORY[pno[:4]]
        if not cat_name:
            cat_name = auto_name
    return {
        "cat_code": cat_code,
        "cat_name": cat_name,
        "cat_name_en": str(raw.get("cat_name_en") or "").strip(),
        "part_no": pno,
        "desc": str(raw.get("desc") or "").strip(),
        "model": model,
        "brand": brand,
        "brand_zh": brand_zh or brand,
        "brand_en": brand_en or brand,
    }


def parse_catalog_upload(filename: str, raw_bytes: bytes) -> tuple[list[dict[str, str]], list[str]]:
    """解析上传的物料主数据 Excel (.xlsx/.xlsm) 或 CSV (.csv)，返回 (rows, warnings)。"""
    ext = Path(filename or "").suffix.lower()
    rows: list[dict[str, str]] = []
    warnings: list[str] = []

    if ext in (".xlsx", ".xlsm"):
        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True, read_only=True)
        try:
            for ws in wb.worksheets:
                sheet_rows = list(ws.iter_rows(values_only=True))
                if not sheet_rows:
                    continue
                # 在前 10 行内自动定位表头行
                hdr_idx = -1
                col_map: dict[int, str] = {}
                for r_idx, r_vals in enumerate(sheet_rows[:10]):
                    cmap: dict[int, str] = {}
                    for c_idx, val in enumerate(r_vals):
                        if val is None:
                            continue
                        field = _match_header_col(str(val))
                        if field and field not in cmap.values():
                            cmap[c_idx] = field
                    if "part_no" in cmap.values() and ("brand" in cmap.values() or "model" in cmap.values()):
                        hdr_idx = r_idx
                        col_map = cmap
                        break
                if hdr_idx < 0:
                    warnings.append(f"工作表「{ws.title}」未识别到「编码 + 厂家/型号」表头，已跳过")
                    continue
                fallback_cat = ws.title.strip() if ws.title and not re.match(r"^Sheet\d*$", ws.title, re.I) else ""
                for r_vals in sheet_rows[hdr_idx + 1:]:
                    raw_obj: dict[str, Any] = {}
                    for c_idx, field in col_map.items():
                        if c_idx < len(r_vals) and r_vals[c_idx] is not None:
                            raw_obj[field] = r_vals[c_idx]
                    item = _normalize_import_row(raw_obj, fallback_cat=fallback_cat)
                    if item:
                        rows.append(item)
        finally:
            wb.close()
    elif ext == ".csv":
        text = None
        for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
            try:
                text = raw_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise ValueError("CSV 文件编码无法识别，请另存为 UTF-8 或 GBK 格式")
        reader = csv.reader(io.StringIO(text))
        all_rows = list(reader)
        hdr_idx = -1
        col_map = {}
        for r_idx, r_vals in enumerate(all_rows[:10]):
            cmap = {}
            for c_idx, val in enumerate(r_vals):
                field = _match_header_col(val)
                if field and field not in cmap.values():
                    cmap[c_idx] = field
            if "part_no" in cmap.values() and ("brand" in cmap.values() or "model" in cmap.values()):
                hdr_idx = r_idx
                col_map = cmap
                break
        if hdr_idx < 0:
            raise ValueError("CSV 未识别到「物料编码/编号」与「厂家/型号」表头列，请检查表头名称")
        for r_vals in all_rows[hdr_idx + 1:]:
            raw_obj = {}
            for c_idx, field in col_map.items():
                if c_idx < len(r_vals):
                    raw_obj[field] = r_vals[c_idx]
            item = _normalize_import_row(raw_obj)
            if item:
                rows.append(item)
    else:
        raise ValueError("仅支持 .xlsx、.xlsm 或 .csv 格式的物料主数据表")

    if not rows:
        raise ValueError("未从表格中读取到任何有效物料记录（需包含物料编码及厂家/型号列）")
    return rows, warnings


def update_material_catalog(
    incoming_rows: list[dict[str, Any]],
    mode: str = "merge",
    csv_path: Path = CATALOG_PATH,
) -> dict[str, Any]:
    """热更新物料主数据库 CSV 并立即刷新内存索引（无需重启服务 / 无需 IT 重新部署）。

    mode:
      - 'merge'（默认）：按 (part_no, norm_model, brand) 增量合并，保留老数据并补充/更新新条目
      - 'replace'：全量替换（更新前自动备份旧版 CSV 到 data/catalog_backups/）
    """
    norm_incoming: list[dict[str, str]] = []
    for r in incoming_rows:
        if not isinstance(r, dict):
            continue
        # 兼容中文键名（便于外部 API 直接推 JSON）
        mapped: dict[str, Any] = {}
        for k, v in r.items():
            f = _match_header_col(str(k)) or k
            mapped[f] = v
        item = _normalize_import_row(mapped)
        if item:
            norm_incoming.append(item)

    if not norm_incoming:
        raise ValueError("导入数据为空或缺少有效物料编码")

    # 1. 自动备份旧版 CSV
    backup_name = ""
    if csv_path.exists():
        CATALOG_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        backup_name = f"material_catalog_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        shutil.copy2(csv_path, CATALOG_BACKUP_DIR / backup_name)

    def _row_key(item: dict[str, str]) -> tuple[str, str, str]:
        return (
            item["part_no"].upper(),
            (item.get("model") or "").strip().upper(),
            (item.get("brand") or "").strip().upper(),
        )

    existing_map: dict[tuple[str, str, str], dict[str, str]] = {}
    ordered_keys: list[tuple[str, str, str]] = []
    before_count = 0

    if mode != "replace" and csv_path.exists():
        with csv_path.open("r", encoding="utf-8-sig", newline="") as fp:
            for row in csv.DictReader(fp):
                item = _normalize_import_row(row)
                if not item:
                    continue
                before_count += 1
                k = _row_key(item)
                if k not in existing_map:
                    ordered_keys.append(k)
                existing_map[k] = item
    elif csv_path.exists():
        with csv_path.open("r", encoding="utf-8-sig", newline="") as fp:
            before_count = sum(1 for _ in csv.DictReader(fp))

    added = 0
    updated = 0
    for item in norm_incoming:
        k = _row_key(item)
        if k in existing_map:
            old = existing_map[k]
            merged = dict(old)
            for f in CSV_FIELDS:
                if item.get(f):
                    merged[f] = item[f]
            if merged != old:
                existing_map[k] = merged
                updated += 1
        else:
            existing_map[k] = item
            ordered_keys.append(k)
            added += 1

    # 2. 原子写入新 CSV（先写临时文件再替换，避免并发读到半截文件）
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = csv_path.with_suffix(".csv.tmp")
    with tmp_path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for k in ordered_keys:
            writer.writerow({f: existing_map[k].get(f, "") for f in CSV_FIELDS})
    tmp_path.replace(csv_path)

    # 3. 立即热重载内存索引
    cat = reload_material_catalog()
    return {
        "mode": "replace" if mode == "replace" else "merge",
        "before_rows": before_count,
        "incoming_rows": len(norm_incoming),
        "added": added,
        "updated": updated,
        "backup_file": backup_name,
        "stats": cat.stats(),
    }


_CATALOG_SINGLETON: MaterialCatalog | None = None


def get_material_catalog() -> MaterialCatalog:
    global _CATALOG_SINGLETON
    if _CATALOG_SINGLETON is None:
        _CATALOG_SINGLETON = MaterialCatalog()
    return _CATALOG_SINGLETON


def reload_material_catalog() -> MaterialCatalog:
    global _CATALOG_SINGLETON
    _CATALOG_SINGLETON = MaterialCatalog()
    return _CATALOG_SINGLETON
