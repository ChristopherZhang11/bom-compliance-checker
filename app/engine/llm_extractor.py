"""多格式文档读取（PDF / Word .docx & .doc / Excel .xlsx / 邮件纯文本）+ 公司内网 DeepSeek API 结构化抽取。"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

import openpyxl
from pypdf import PdfReader

from .checker import canonical_category
from .matching import split_alternatives

SYSTEM_PROMPT = """你是工业研发、招投标技术规范与供应链采购合规专家（精通 BOM 关键器件协议、标书★号品牌/型号偏离审查及合格供应商清单 AVL）。
请从用户提供的客户技术协议、招标文件技术规范书、采购验收规范、合格供应商清单（AVL）或变更邮件中，提取所有“关键物料/设备/器件的品牌/型号/参数约束要求”，严格输出 JSON，不要输出任何额外解释或 markdown 标记。

核心提取要求：
1. 必须完整覆盖以下四类场景，不得遗漏：
   - 【场景A：集中器件清单表】如表8-1、表2重要器件配置清单等（同时提取允许型号 allowed_models 与允许品牌 allowed_brands，以及表格下方备注中的限制条件，如“常捷母线电容、胜业滤波电容在使用前需甲方同意”写入 conditional_brands）。
   - 【场景B：仅限定品牌/厂家要求（含表格备注栏里的一句话、或通篇只有一句话的 Word/文本）】例如备注栏写“IGBT品牌：赛米控、富士、斯达、ABB、中车、英飞凌”，或全文只有一句“主断路器仅允许使用施耐德/良信” -> 必须提取为独立规则，allowed_models 填 []，allowed_brands 填所有允许品牌！绝对不能因为“没有具体型号”或“写在备注栏里”而漏提！
   - 【场景C：散落在长文档各章节的器件品牌/厂家要求】如采购验收规范中分散在各小节的分器件规格表（例如表8功率模组中的 IGBT厂商、表9主断路器中的生产厂家、表10并网接触器中的生产厂家、表11辅变高压侧开关中的生产厂家等） -> 必须逐一提取！
   - 【场景D：器件清单只给电气参数（无品牌、无型号）】如“表9.1 零部件信息”只有 序号/名称/数量/电气参数 四列（例如 主断路器 1140VAC/6300A/3P、定子接触器 1140VAC/2600A、网侧IGBT 1700V/600A、直流电容 1000Vdc,500uF、网侧熔断器 1250V/900A）。这类行最容易漏提，必须逐行输出为独立规则：rule_type 填 "param_only"，spec_params 填电气参数原文，qty 填数量，allowed_models 与 allowed_brands 都填 []，source_clause 填“表9.1 序号1 主断路器”，notes 填“协议仅规定电气参数，未指定品牌/型号”。绝不能因为“没有品牌型号”就把这些行丢掉——产品经理需要看到完整清单再决定补哪个型号。
2. 必须忽略无效/空白内容：
   - 严格忽略附录中空白待填写的确认模板表（只有“生产厂家/型号”字段名而未给出具体允许品牌或型号的表格不要输出规则）。
   - 除【场景D】要求的器件清单参数行外，散落在正文条款里的纯工艺/试验参数（寿命次数、通讯协议、防护等级、效率、噪声、试验项目等）不要输出规则。
   - 【场景D】只针对关键器件：功率主回路器件、开关电器、功率模块/IGBT、电容、电抗、熔断器/防雷器、传感器/互感器、UPS/电源、风扇、控制板卡等；结构件、紧固件、线束、标签、包装、随机备件包不要输出。
   - 同一器件若已给出品牌或型号，只输出一条 rule_type="brand_model" 的规则，不要再重复输出 param_only 行（参数可写进该规则的 notes）。
3. 合并单元格与字段区分注意（极其重要，切勿填错字段！）：
   - 跨行合并的器件名称（例如某器件下有多行不同厂家/型号）请合并到同一条规则的 allowed_models / allowed_brands 中。
   - ⚠️ applies_models **仅用于填写整机平台机型代号**（例如 PLAT-A1、PLAT-A2，必须与 scope 中的 model_code 对应；若全机型通用必须填 []）。**绝对禁止把器件型号（如 DEV-0502、PE 1000-40W2-10R 等）填入 applies_models！所有器件型号必须填入 allowed_models！**
4. 器件类别名称尽量使用标准名（切勿在类别名后附带括号说明）：
   主断路器、并网接触器、预充电接触器、辅变高压侧开关、微型断路器、塑壳断路器、隔离开关、中间继电器、网侧功率模块、机侧功率模块、IGBT、网侧IGBT、机侧IGBT、Chopper IGBT、Chopper组件、Chopper电阻、电流传感器、电流互感器、PT电压互感器、UPS、风机/风扇、网侧防雷器、网侧熔丝、软起熔断器、防雷器回路熔断器、滤波电容电流保护熔断器、滤波电容、母线电容、机侧RC吸收电容、机侧RC吸收电阻、24VDC电源板、15VDC电源模块、开关电源、辅助变压器、网侧电抗、机侧电抗、消防设备、电能表、核心控制板、检测板、接口板、继电器板、信号防雷板。
   注：当协议未区分网侧/机侧而统一限定 IGBT 品牌时，category 直接填 "IGBT"。

请严格按以下 JSON Schema 输出：
{
  "agreement_name": "协议名称或邮件主题（若单句文本无标题则概括为主题）",
  "version": "版本号（无则空字符串）",
  "scope": [
    {"model_code": "机型代号如PLAT-A1", "power_mw": 10.0, "cooling": "水冷", "levels": 3, "site": "海上"}
  ],
  "rules": [
    {
      "category": "标准器件类别",
      "rule_type": "brand_model",
      "applies_models": [],
      "allowed_models": ["型号1（仅限品牌时为空数组[]）"],
      "allowed_brands": ["品牌1", "品牌2"],
      "conditional_brands": ["需甲方同意的品牌"],
      "spec_params": "电气参数原文（仅 param_only 规则填写，其他规则留空字符串）",
      "qty": "数量（仅 param_only 规则填写，其他规则留空字符串）",
      "source_clause": "表8-1 序号1.1 或 表9.1 序号1 主断路器 或 表2备注 或 原文条款",
      "notes": "备注（如有国产样机认证等前提条件请简述）"
    }
  ]
}

rule_type 取值说明：
- "brand_model"：给出了具体允许型号或允许品牌（绝大多数规则都是这一类，参与 BOM 自动判定）。
- "param_only"：协议只给了电气参数与数量，没有任何品牌或型号（如场景D）。这类规则不参与 BOM 型号判定，仅作为清单展示，供产品经理在校对页补齐品牌/型号后转为正式规则。"""

EMAIL_OVERRIDE_PROMPT = """你是研发 BOM、招投标规范与供应链采购合规专家。
用户提供了一段客户项目邮件/沟通记录/澄清函/变更通知，请提取其中对特定项目物料或招标设备的“强制指定”或“品牌/型号/供应商限定”要求。
严格输出 JSON 数组，不要输出多余文字：
[
  {
    "category": "标准器件类别（如 主断路器、并网接触器、辅变高压侧开关、IGBT、网侧IGBT、机侧IGBT、Chopper IGBT、母线电容 等）",
    "allowed_models": ["若邮件指定了具体型号则填，否则为空数组"],
    "allowed_brands": ["若邮件指定了品牌则填"],
    "conditional_brands": [],
    "source_note": "提炼邮件/沟通来源简述",
    "notes": "原文关键要求摘要"
  }
]"""

# 用于长文档（100+ 页 PDF / 长 Word）通篇散落品牌条款的精准召回词表
KNOWN_BRAND_TOKENS = (
    "施耐德", "良信", "常熟", "ABB", "英飞凌", "富士", "中车", "赛米控", "斯达", "日立",
    "法拉", "江海", "胜业", "常捷", "EPCOS", "Electronicon", "LEM", "莱姆",
    "Bussmann", "巴斯曼", "中熔", "好利来", "Hollyland", "铭熔", "茗熔", "熔熠",
    "伊顿", "科华", "科士达", "菲尼克斯", "Phoenix", "DEHN", "金力", "PTG",
    "明纬", "金升阳", "Mornsun", "诺雅克", "西门子", "正泰", "艾弗洛", "施依洛",
    "Ebmpapst", "依必安派特", "泛仕达", "洛森", "河源雅达", "兴永明", "斯菲尔",
    "兆正", "永星", "鹰峰", "福德", "成威", "三星气龙", "魏德米勒", "宏发",
    "科旺", "云路特变", "金顺怡", "意兰可",
    "Schneider", "Nader", "Changshu", "Infineon", "Fuji", "CRRC", "Semikron",
    "Starpower", "Siemens", "Eaton", "Meanwell", "Weidmuller",
)

BRAND_RULE_MARKERS = (
    "生产厂家", "IGBT厂商", "IGBT品牌", "品牌：", "品牌:", "厂家：", "厂家:", "厂商：", "厂商:",
    "推荐品牌", "指定品牌", "限定品牌", "优选品牌", "首选品牌", "品牌要求", "厂家要求",
    "Brand", "Manufacturer", "甲方同意", "买方书面同意", "书面同意",
)

COMPONENT_KEYWORDS = (
    "IGBT", "断路器", "接触器", "开关", "功率模块", "功率模组", "Chopper", "熔丝", "熔断器",
    "电容", "风扇", "风机", "防雷", "浪涌", "UPS", "互感器", "传感器", "电源", "继电器",
    "电抗", "电感", "变压器", "电阻", "电能表", "控制板", "检测板", "接口板", "消防",
)


def _count_brand_hits(text: str) -> int:
    u = text.upper()
    hits = 0
    for tok in KNOWN_BRAND_TOKENS:
        tu = tok.upper()
        if tu.isascii() and len(tu) <= 4:
            if re.search(rf"(?<![A-Z0-9]){re.escape(tu)}(?![A-Z0-9])", u):
                hits += 1
        elif tu in u:
            hits += 1
    return hits


def _is_toc_page(text: str) -> bool:
    dot_lines = sum(1 for ln in text.splitlines() if re.search(r"(\.{5,}|…{3,}|。{4,})", ln))
    return dot_lines >= 4


def _is_blank_template_page(text: str, brand_hits: int) -> bool:
    """识别附录中的空白填写确认表（有生产厂家/型号表头，但没有给出任何具体品牌或型号代码）。"""
    compact = re.sub(r"\s+", "", text)
    if brand_hits > 0:
        return False
    # 如果包含型号代码（如 NDW3- / 2MBI / C6MW / RS306 等），则不是空白模板
    if re.search(r"\b[A-Z]{2,5}\d{2,}[A-Z0-9\-/]*\b", text):
        # 排除文档编号本身（如 DFD1427589 / ECN014205 / CE-GF-01 / GB/T / IEC）
        cleaned = re.sub(r"\b(?:DFD|ECN|IEC|ISO|GB|EN|UL|CE|IP|THDV|THDI|LVRT|HVRT|SCADA|MODBUS|PROFIBUS|CANOPEN)[A-Z0-9\-/]*\b", "", text, flags=re.I)
        if re.search(r"\b[A-Z]{2,5}\d{2,}[A-Z0-9\-/]*\b", cleaned):
            return False
    if any(k in compact for k in ("附录A", "附录B", "AppendixA", "AppendixB", "表A.", "确认表", "偏差表")):
        return True
    if ("生产厂家" in compact or "Manufacturer" in text) and ("型号" in compact or "Model" in text):
        # 只有字段名没有值，判定为空白模板页
        return True
    return False


def _extract_page_text_clean(page: Any) -> str:
    """优先使用 pypdf layout 模式抽取文本，消除 WPS/Word 打印版 PDF 字符间多余空格并保留表格列分隔。"""
    raw = ""
    try:
        raw = page.extract_text(extraction_mode="layout") or ""
    except Exception:
        raw = ""
    if not raw.strip():
        raw = page.extract_text() or ""
    lines: list[str] = []
    for line in raw.splitlines():
        s = line.strip()
        if not s:
            continue
        # 将连续 3 个及以上空格压缩为列分隔符 " | "，既保留表格结构又大幅节省 token
        s = re.sub(r" {3,}", " | ", s)
        lines.append(s)
    return "\n".join(lines)


def extract_text_from_pdf(filepath: str | Path, max_chars: int = 45000) -> tuple[str, dict[str, Any]]:
    """读取 PDF 文字，兼顾两类文档：
    1. 集中器件清单型（常见技术协议）：完整保留产品清单、IGBT 章节与跨页主要器件清单；
    2. 散落通篇型（百页级采购验收规范）：全书逐页扫描，自动召回任何页内含“生产厂家/品牌/厂商 + 具体品牌名”
       或“多品牌并列 + 器件名”的散落要求页，同时过滤目录页与空白附录确认表，按原页码升序输出。
    """
    reader = PdfReader(str(filepath))
    total_pages = len(reader.pages)
    page_texts: list[tuple[int, str]] = []
    for idx, page in enumerate(reader.pages, 1):
        txt = _extract_page_text_clean(page)
        if txt:
            page_texts.append((idx, txt))

    tier1a_pages: set[int] = set()  # 封面 + 集中器件清单及其连续跨页 + 供货范围/功率模块IGBT
    tier1b_pages: set[int] = set()  # 通篇散落的品牌/厂家限定条款页
    tier2_pages: set[int] = set()   # 其他相关补充页
    skip_pages: set[int] = set()    # 目录页、空白模板页

    table_start_kws = ["主要器件清单", "重要器件配置清单", "表8.1", "表8-1", "表7.1", "表7-1", "主要部件清单", "关键器件清单", "关重件清单", "主要设备清单", "推荐品牌表", "短名单", "合格供应商"]
    table_stop_kws = ["器件寿命清单", "表8.2", "表8-2", "第9章", "9.包装", "9.运输", "9.验收", "9.试验"]
    scope_kws = ["供货范围", "产品清单", "表2.1", "表2-1", "适用机型", "招标范围", "项目概况"]
    igbt_kws = ["网侧功率模块", "机侧功率模块", "表4.3", "表4-3", "表4.4", "表4-4", "表4.5", "表4-5", "IGBT型号", "IGBT厂商", "IGBT品牌", "甲方同意"]
    key_kws = [
        "器件清单", "部件清单", "设备清单", "配置清单", "推荐品牌", "短名单", "合格供应商", "星号条款", "★", "IGBT", "断路器", "接触器", "供货范围", "产品清单",
        "功率模块", "Chopper", "熔丝", "熔断器", "电容", "风扇", "防雷", "UPS", "交换机", "储能", "逆变器", "甲方同意", "备品备件", "品牌", "生产厂家", "供应商"
    ]

    for pos, (idx, txt) in enumerate(page_texts):
        compact = re.sub(r"\s+", "", txt)
        brand_hits = _count_brand_hits(txt)
        is_toc = _is_toc_page(txt)
        is_blank = _is_blank_template_page(txt, brand_hits)

        if idx <= 2:
            tier1a_pages.add(idx)

        if is_toc:
            skip_pages.add(idx)
            continue

        if any(k in compact for k in table_start_kws):
            tier1a_pages.add(idx)
            # 跨页器件表通常连续 2~8 页，完整向后纳入直到下一节（如 8.2 器件寿命清单）
            for off in range(1, 9):
                if pos + off >= len(page_texts):
                    break
                nxt_idx, nxt_txt = page_texts[pos + off]
                nxt_compact = re.sub(r"\s+", "", nxt_txt)
                if _is_toc_page(nxt_txt):
                    break
                tier1a_pages.add(nxt_idx)
                if any(sk in nxt_compact for sk in table_stop_kws):
                    break

        if any(k in compact for k in scope_kws):
            tier1a_pages.add(idx)
            if pos + 1 < len(page_texts) and not _is_toc_page(page_texts[pos + 1][1]):
                tier1a_pages.add(page_texts[pos + 1][0])

        if any(k in compact for k in igbt_kws) or ("IGBT" in compact and ("模块" in compact or "型号" in compact or "厂商" in compact or "品牌" in compact)):
            if not is_blank:
                tier1a_pages.add(idx)

        # Tier 1B：全书任意页散落的品牌/厂家限定（例如百页级规范中分散在各章节的分器件表）
        has_marker = any(m in compact or m in txt for m in BRAND_RULE_MARKERS)
        has_comp = any(c in compact or c in txt for c in COMPONENT_KEYWORDS)
        if not is_blank and (
            (has_marker and brand_hits >= 1)
            or (brand_hits >= 2 and has_comp)
            or ("甲方同意" in compact)
            or ("买方书面同意" in compact and has_comp)
            or ("器件同一性" in compact)
        ):
            tier1b_pages.add(idx)
        elif is_blank:
            skip_pages.add(idx)
        elif any(k in compact for k in key_kws):
            tier2_pages.add(idx)

    # 按优先级预算字数，但最终输出严格按原始页码升序排列，避免跨页表格错位
    chosen: dict[int, str] = {}
    cur_len = 0
    tier1_all = tier1a_pages | tier1b_pages
    for idx, txt in page_texts:
        if idx in tier1_all:
            chunk = f"--- 第 {idx} 页 ---\n{txt}"
            if cur_len + len(chunk) <= max_chars:
                chosen[idx] = chunk
                cur_len += len(chunk)

    # 若文档为超长 PDF（>40页）且已通过 Tier1 精准召回散落规则页，则仅补充高信号页，不塞入大量无关测试/包装噪音页
    scattered_mode = (total_pages > 40) and bool(tier1b_pages) and not any(
        any(k in re.sub(r"\s+", "", txt) for k in table_start_kws)
        for idx, txt in page_texts if idx in chosen
    )

    if not scattered_mode:
        for idx, txt in page_texts:
            if idx in chosen or idx in skip_pages or idx not in tier2_pages:
                continue
            chunk = f"--- 第 {idx} 页 ---\n{txt}"
            if cur_len + len(chunk) <= max_chars:
                chosen[idx] = chunk
                cur_len += len(chunk)

        if cur_len < max_chars * 0.6:
            for idx, txt in page_texts:
                if idx in chosen or idx in skip_pages:
                    continue
                chunk = f"--- 第 {idx} 页 ---\n{txt}"
                if cur_len + len(chunk) > max_chars:
                    break
                chosen[idx] = chunk
                cur_len += len(chunk)

    ordered = [chosen[i] for i in sorted(chosen.keys())]
    return "\n\n".join(ordered), {
        "total_pages": total_pages,
        "selected_pages": len(ordered),
        "tier1_pages": sorted(tier1_all),
        "chars": cur_len,
    }


def _select_word_blocks(blocks: list[tuple[str, str]], max_chars: int) -> str:
    """对长 Word 文档按段/表格优先级筛选，保证器件清单与散落品牌/备注句不被截断且显著提速；短文档（含单句 Word）全量保留。"""
    full = "\n".join(b[1] for b in blocks)
    if len(full) <= min(max_chars, 18000):
        return full

    # 长文档优先聚焦开头信息 + 所有器件清单/含品牌或型号约束的表格与条款，大幅减少无关章节耗时
    budget = min(max_chars, 24000)
    chosen_idx: set[int] = set()
    cur_len = 0

    # 先保留开头标题/前 15 段
    for i, (kind, txt) in enumerate(blocks[:15]):
        if cur_len + len(txt) + 1 <= budget:
            chosen_idx.add(i)
            cur_len += len(txt) + 1

    # 第一优先级：含重要器件清单、品牌/厂家/型号约束、备注的表格与段落（以及表格前后各 2 段标题/备注）
    high_idx: set[int] = set()
    for i, (kind, txt) in enumerate(blocks):
        compact = re.sub(r"\s+", "", txt)
        brand_hits = _count_brand_hits(txt)
        has_marker = any(m in compact or m in txt for m in BRAND_RULE_MARKERS)
        has_table_kw = any(k in compact for k in ("重要器件", "主要器件", "器件清单", "配置清单", "关重件", "IGBT品牌", "IGBT厂商"))
        if has_table_kw or (has_marker and brand_hits >= 1) or brand_hits >= 2:
            for j in range(max(0, i - 2), min(len(blocks), i + 3)):
                high_idx.add(j)

    for i in sorted(high_idx):
        if i in chosen_idx:
            continue
        txt = blocks[i][1]
        if cur_len + len(txt) + 1 <= budget:
            chosen_idx.add(i)
            cur_len += len(txt) + 1

    # 若高优先级命中极少，则补充含器件关键词的段落/表格
    if cur_len < 6000:
        for i, (kind, txt) in enumerate(blocks):
            if i in chosen_idx:
                continue
            if any(k in txt for k in COMPONENT_KEYWORDS):
                if cur_len + len(txt) + 1 <= budget:
                    chosen_idx.add(i)
                    cur_len += len(txt) + 1

    return "\n".join(blocks[i][1] for i in sorted(chosen_idx))


def extract_text_from_docx(filepath: str | Path, max_chars: int = 45000) -> tuple[str, dict[str, Any]]:
    """使用 Python 标准库读取 .docx 正文与全部表格（无需额外安装 python-docx），支持单句 Word 与长协议智能筛选。"""
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    blocks: list[tuple[str, str]] = []
    table_count = 0
    with zipfile.ZipFile(filepath) as zf:
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    body = root.find("w:body", ns)
    if body is not None:
        for child in body:
            tag = child.tag.split("}")[-1]
            if tag == "p":
                txt = "".join(t.text or "" for t in child.findall(".//w:t", ns)).strip()
                if txt:
                    blocks.append(("p", txt))
            elif tag == "tbl":
                table_count += 1
                rows_txt = []
                for tr in child.findall(".//w:tr", ns):
                    cells = []
                    for tc in tr.findall(".//w:tc", ns):
                        ct = "".join(t.text or "" for t in tc.findall(".//w:t", ns)).strip()
                        cells.append(re.sub(r"\s+", " ", ct))
                    if any(cells):
                        rows_txt.append(" | ".join(cells))
                if rows_txt:
                    blocks.append(("tbl", f"[表格 {table_count}]\n" + "\n".join(rows_txt)))
    text = _select_word_blocks(blocks, max_chars=max_chars)
    return text, {"tables": table_count, "blocks": len(blocks), "chars": len(text)}


def extract_text_from_doc(filepath: str | Path, max_chars: int = 45000) -> tuple[str, dict[str, Any]]:
    """读取老版 Word 二进制 .doc 文件：
    - 若实际为改了后缀的 .docx (ZIP 头)，直接按 .docx 解析；
    - 若为 OLE2 二进制 .doc，在 Windows 上自动调用本机 Word / WPS COM 静默转临时 .docx 后无损解析正文与全部表格。
    """
    p = Path(filepath).resolve()
    with p.open("rb") as fp:
        hdr = fp.read(8)
    if hdr.startswith(b"PK\x03\x04"):
        return extract_text_from_docx(p, max_chars=max_chars)
    if not hdr.startswith(b"\xd0\xcf\x11\xe0"):
        txt = p.read_text(encoding="utf-8", errors="ignore")
        return txt[:max_chars], {"chars": len(txt), "mode": "text_fallback"}

    if os.name != "nt":
        raise RuntimeError("当前运行环境不支持直接解析旧版 .doc 二进制文件，请另存为 .docx 或 PDF 后上传。")

    tmp_dir = tempfile.mkdtemp(prefix="bomcheck_doc_")
    out_docx = Path(tmp_dir) / "converted.docx"
    ps_script = (
        "$src = $env:BOMCHECK_DOC_SRC; "
        "$dst = $env:BOMCHECK_DOC_DST; "
        "$ok = $false; "
        "foreach ($prog in @('Word.Application', 'KWPS.Application', 'WPS.Application')) { "
        "  $app = $null; "
        "  try { "
        "    $app = New-Object -ComObject $prog; "
        "    $app.Visible = $false; "
        "    $app.DisplayAlerts = 0; "
        "    $doc = $app.Documents.Open($src, $false, $true); "
        "    $doc.SaveAs2($dst, 16); "
        "    $doc.Close($false); "
        "    $app.Quit(); "
        "    $ok = $true; break; "
        "  } catch { "
        "    try { if ($app) { $app.Quit() } } catch {} "
        "  } "
        "} "
        "if (-not $ok) { exit 2 }"
    )
    env = os.environ.copy()
    env["BOMCHECK_DOC_SRC"] = str(p)
    env["BOMCHECK_DOC_DST"] = str(out_docx)
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
        )
        if proc.returncode != 0 or not out_docx.exists():
            raise RuntimeError("本机未检测到可用的 Word/WPS 组件来解析旧版 .doc 文件，请先在 Word 中另存为 .docx 后上传。")
        text, meta = extract_text_from_docx(out_docx, max_chars=max_chars)
        meta["converted_from_doc"] = True
        return text, meta
    finally:
        try:
            out_docx.unlink(missing_ok=True)
            Path(tmp_dir).rmdir()
        except Exception:
            pass


def extract_text_from_xlsx(filepath: str | Path, max_chars: int = 45000) -> tuple[str, dict[str, Any]]:
    wb = openpyxl.load_workbook(filepath, data_only=True)
    parts: list[str] = []
    for name in wb.sheetnames:
        ws = wb[name]
        rows_txt = []
        for r in range(1, min(ws.max_row + 1, 300)):
            vals = [str(ws.cell(r, c).value or "").strip() for c in range(1, min(ws.max_column + 1, 20))]
            if any(vals):
                rows_txt.append(" | ".join(vals))
        if rows_txt:
            parts.append(f"[Sheet: {name}]\n" + "\n".join(rows_txt))
    text = "\n\n".join(parts)[:max_chars]
    return text, {"sheets": len(wb.sheetnames), "chars": len(text)}


def extract_document_text(filepath: str | Path) -> tuple[str, dict[str, Any]]:
    ext = Path(filepath).suffix.lower()
    if ext == ".pdf":
        return extract_text_from_pdf(filepath)
    if ext == ".docx":
        return extract_text_from_docx(filepath)
    if ext == ".doc":
        return extract_text_from_doc(filepath)
    if ext in (".xlsx", ".xlsm"):
        return extract_text_from_xlsx(filepath)
    txt = Path(filepath).read_text(encoding="utf-8", errors="ignore")
    return txt[:28000], {"chars": len(txt)}


def parse_structured_excel_offline(filepath: str | Path) -> list[dict[str, Any]]:
    """离线兜底：如果上传的是标准器件清单 Excel（含 物料名称/类别、型号、品牌 列），无需 API 也能直接解析。"""
    wb = openpyxl.load_workbook(filepath, data_only=True)
    ws = wb.active
    header_row = None
    col_map: dict[str, int] = {}
    for r in range(1, min(15, ws.max_row + 1)):
        vals = [str(ws.cell(r, c).value or "").strip() for c in range(1, min(ws.max_column + 1, 15))]
        for idx, v in enumerate(vals, 1):
            if any(k in v for k in ["器件名称", "物料名称", "类别", "器件类别"]):
                col_map["name"] = idx
            elif any(k in v for k in ["型号", "规格型号", "物料型号", "允许型号"]):
                col_map["model"] = idx
            elif any(k in v for k in ["厂家", "品牌", "供应商", "允许品牌"]):
                col_map["brand"] = idx
            elif any(k in v for k in ["机型", "适用机型"]):
                col_map["scope"] = idx
        if "name" in col_map and ("model" in col_map or "brand" in col_map):
            header_row = r
            break
    if not header_row:
        return []

    rules: list[dict[str, Any]] = []
    last_model, last_brand = "", ""
    for r in range(header_row + 1, ws.max_row + 1):
        name = str(ws.cell(r, col_map["name"]).value or "").strip()
        if not name:
            continue
        model = str(ws.cell(r, col_map["model"]).value or "").strip() if "model" in col_map else ""
        brand = str(ws.cell(r, col_map["brand"]).value or "").strip() if "brand" in col_map else ""
        scope_str = str(ws.cell(r, col_map["scope"]).value or "").strip() if "scope" in col_map else ""
        # 处理合并单元格向下填充
        if not model and not brand and (last_model or last_brand) and ("MW" in name.upper() or scope_str):
            model, brand = last_model, last_brand
        elif model or brand:
            last_model, last_brand = model, brand
        cat = canonical_category(re.split(r"[-—–(（]", name)[0].strip())
        applies = [s.strip() for s in re.split(r"[,，、;；/\s]+", scope_str) if s.strip()] if scope_str else []
        rules.append({
            "category": cat,
            "applies_models": applies,
            "allowed_models": split_alternatives(model),
            "allowed_brands": split_alternatives(brand),
            "conditional_brands": [],
            "source_clause": f"Excel第{r}行({name})",
            "notes": "",
        })
    return rules


def _clean_json_text(raw: str) -> str:
    s = (raw or "").strip()
    s = re.sub(r"<think>.*?</think>", "", s, flags=re.S | re.I).strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.I)
    s = re.sub(r"\s*```$", "", s)
    return s.strip()


def _parse_llm_json(content: str) -> dict[str, Any] | list[Any]:
    cleaned = _clean_json_text(content)
    if not cleaned:
        raise RuntimeError("DeepSeek 返回内容为空，请重试或检查模型配置")
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # 容错提取最外层 {...} 或 [...]
        for left, right in [("{", "}"), ("[", "]")]:
            i = cleaned.find(left)
            j = cleaned.rfind(right)
            if i != -1 and j > i:
                try:
                    return json.loads(cleaned[i : j + 1])
                except json.JSONDecodeError:
                    pass
        raise RuntimeError(f"DeepSeek 返回结果不是有效 JSON：{cleaned[:200]}")


def _read_openai_response(resp: Any) -> tuple[str, str, str]:
    """同时兼容 SSE 流式响应 (text/event-stream) 与标准 JSON 响应，返回 (content, reasoning, model)。"""
    ctype = (resp.headers.get("Content-Type") or "").lower()
    if "text/event-stream" in ctype:
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        model_name = ""
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="ignore").strip()
            if not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                obj = json.loads(data_str)
            except Exception:
                continue
            if not model_name and obj.get("model"):
                model_name = obj["model"]
            choices = obj.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            if delta.get("content"):
                content_parts.append(delta["content"])
            if delta.get("reasoning") or delta.get("reasoning_content"):
                reasoning_parts.append(delta.get("reasoning") or delta.get("reasoning_content") or "")
        return "".join(content_parts), "".join(reasoning_parts), model_name

    body = json.loads(resp.read().decode("utf-8"))
    choices = body.get("choices") or []
    msg = (choices[0].get("message") or {}) if choices else {}
    return (
        msg.get("content") or "",
        msg.get("reasoning") or msg.get("reasoning_content") or "",
        body.get("model") or "",
    )


def call_deepseek_api(
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_content: str,
    timeout: int = 300,
) -> dict[str, Any] | list[Any]:
    """调用公司内部部署的 DeepSeek（OpenAI 兼容接口 /v1/chat/completions，默认启用流式防止网关读超时）。"""
    url = base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        if url.endswith("/v1"):
            url = url + "/chat/completions"
        else:
            url = url + "/v1/chat/completions"

    payload = {
        "model": model or "deepseek-chat",
        "temperature": 0.1,
        "stream": True,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content, _, _ = _read_openai_response(resp)
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")[:300]
        raise RuntimeError(f"DeepSeek API 返回错误 HTTP {e.code}: {err_body}")
    except Exception as e:
        raise RuntimeError(f"无法连接 DeepSeek API ({url}): {e}")

    return _parse_llm_json(content)


def test_deepseek_connection(
    base_url: str,
    api_key: str,
    model: str,
    timeout: int = 60,
) -> dict[str, Any]:
    """轻量级连通性测试：优先调用 /v1/models 毫秒级校验网络/证书/密钥与模型名，不支持时再回退流式首包探测。"""
    base = base_url.rstrip("/")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    # 1. 优先用 GET /v1/models（无需等推理模型排队，通常 < 0.2s 返回，同时校验 API Key 鉴权）
    models_url = base[:-len("/chat/completions")] + "/models" if base.endswith("/chat/completions") else (
        base + "/models" if base.endswith("/v1") else base + "/v1/models"
    )
    try:
        m_req = urllib.request.Request(models_url, headers=headers, method="GET")
        with urllib.request.urlopen(m_req, timeout=min(timeout, 15)) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
            body = json.loads(raw) if raw.strip().startswith("{") else {}
            data_list = body.get("data") if isinstance(body, dict) else None
            if isinstance(data_list, list):
                ids = [str(x.get("id") or "") for x in data_list if isinstance(x, dict) and x.get("id")]
                if model and ids and model not in ids:
                    raise RuntimeError(f"网关已连通，但未找到模型「{model}」（可用模型：{', '.join(ids[:8])}）")
                return {
                    "status": "ok",
                    "model": model or (ids[0] if ids else ""),
                    "reply": "ok",
                }
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            err_body = e.read().decode("utf-8", errors="ignore")[:300]
            raise RuntimeError(f"API Key 鉴权失败 HTTP {e.code}: {err_body}")
        # 404/405 等不支持 /models 的网关，继续回退到 /chat/completions
    except RuntimeError:
        raise
    except Exception:
        # 其余异常继续回退到 /chat/completions 以返回准确诊断
        pass

    # 2. 回退：流式请求 /chat/completions，收到首个有效数据块立即返回，不等整段推理结束
    url = base
    if not url.endswith("/chat/completions"):
        if url.endswith("/v1"):
            url = url + "/chat/completions"
        else:
            url = url + "/v1/chat/completions"

    payload = {
        "model": model or "deepseek-chat",
        "messages": [{"role": "user", "content": "hello"}],
        "max_tokens": 8,
        "stream": True,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/event-stream" in ctype:
                resp_model = ""
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="ignore").strip()
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                    except Exception:
                        continue
                    resp_model = chunk.get("model") or resp_model
                    if chunk.get("choices") or resp_model:
                        break
                return {"status": "ok", "model": resp_model or model, "reply": "ok"}
            content, reasoning, resp_model = _read_openai_response(resp)
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")[:300]
        raise RuntimeError(f"DeepSeek API 返回错误 HTTP {e.code}: {err_body}")
    except Exception as e:
        raise RuntimeError(f"无法连接 DeepSeek API ({url}): {e}")

    return {
        "status": "ok",
        "model": resp_model or model,
        "reply": (content or reasoning or "ok")[:80],
    }


def _clean_rule_list(vals: Any) -> list[str]:
    if not vals:
        return []
    if isinstance(vals, str):
        vals = split_alternatives(vals)
    out: list[str] = []
    skip = {"", "/", "-", "—", "无", "不限", "未指定", "无要求", "N/A", "NA", "NONE", "NULL"}
    for v in vals:
        s = str(v or "").strip()
        if s and s.upper() not in skip and s not in out:
            out.append(s)
    return out


def _clean_spec_params(val: Any) -> str:
    """电气参数文本归一化：去掉占位符（/ - — 无 等），其余原样保留。"""
    s = str(val or "").strip()
    if s.strip("/-—－_.。 ") == "":
        return ""
    if s.upper() in {"无", "N/A", "NA", "NONE", "NULL", "未指定", "无要求", "不适用"}:
        return ""
    return s


def _clause_seq_key(clause: str) -> str:
    """从来源条款中提取“表号#序号”（如 表9.1 序号24 -> 9.1#24），用于仅参数规则与正式规则的重复判定。"""
    s = str(clause or "")
    seq = re.search(r"序号\s*([0-9]+(?:\.[0-9]+)?)", s)
    if not seq:
        return ""
    tbl = re.search(r"表\s*([0-9]+(?:\.[0-9]+)?)", s)
    return f"{(tbl.group(1) if tbl else '')}#{seq.group(1)}"


def extract_rules_with_deepseek(
    text: str,
    api_cfg: dict[str, str],
    mode: str = "agreement",
) -> dict[str, Any]:
    """使用公司内网 DeepSeek API 抽取技术协议规则（mode='agreement'）或项目邮件强制指定（mode='override'）。"""
    base_url = (api_cfg.get("deepseek_base_url") or "").strip()
    api_key = (api_cfg.get("deepseek_api_key") or "").strip()
    model = (api_cfg.get("deepseek_model") or "deepseek-chat").strip()
    timeout = max(int(api_cfg.get("deepseek_timeout") or 300), 300)

    if not base_url:
        raise RuntimeError("尚未配置公司内网 DeepSeek API 地址，请先在右上角「AI 接口设置」中填写。")

    if mode == "override":
        items = call_deepseek_api(base_url, api_key, model, EMAIL_OVERRIDE_PROMPT, text, timeout=timeout)
        if not isinstance(items, list):
            items = items.get("items", []) if isinstance(items, dict) else []
        cleaned_items: list[dict[str, Any]] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            it["category"] = canonical_category(it.get("category", ""))
            it["allowed_models"] = _clean_rule_list(it.get("allowed_models"))
            it["allowed_brands"] = _clean_rule_list(it.get("allowed_brands"))
            it["conditional_brands"] = _clean_rule_list(it.get("conditional_brands"))
            if it["category"] and (it["allowed_models"] or it["allowed_brands"] or it["conditional_brands"]):
                cleaned_items.append(it)
        return {"overrides": cleaned_items}

    data = call_deepseek_api(base_url, api_key, model, SYSTEM_PROMPT, text, timeout=timeout)
    if not isinstance(data, dict):
        raise RuntimeError("DeepSeek 返回格式异常（非 JSON 对象）")
    scope_codes = {
        str(s.get("model_code") or "").strip().upper()
        for s in (data.get("scope") or [])
        if isinstance(s, dict) and str(s.get("model_code") or "").strip()
    }
    cleaned_rules: list[dict[str, Any]] = []
    param_only_rules: list[dict[str, Any]] = []
    formal_keys: set[tuple[str, str]] = set()
    for r in data.get("rules", []):
        if not isinstance(r, dict):
            continue
        r["category"] = canonical_category(r.get("category", ""))
        r["allowed_models"] = _clean_rule_list(r.get("allowed_models"))
        r["allowed_brands"] = _clean_rule_list(r.get("allowed_brands"))
        r["conditional_brands"] = _clean_rule_list(r.get("conditional_brands"))
        r["applies_models"] = _clean_rule_list(r.get("applies_models"))
        r["spec_params"] = str(r.get("spec_params") or "").strip()
        r["qty"] = str(r.get("qty") or "").strip()
        # 纠偏：防止模型漂移把器件型号误填入 applies_models 而导致 allowed_models 为空
        if not r["allowed_models"] and r["applies_models"]:
            if scope_codes:
                not_in_scope = [m for m in r["applies_models"] if m.upper() not in scope_codes]
                if not_in_scope and len(not_in_scope) == len(r["applies_models"]):
                    r["allowed_models"] = r["applies_models"]
                    r["applies_models"] = []
            else:
                # 协议未区分多机型（scope 为空），applies_models 里若不是整机平台短代号（如 PLAT-A1），则必为错位的器件型号
                looks_like_machine = all(re.fullmatch(r"(?:[A-Z]{2,6}-?[A-Z0-9]{2,6})", m.upper()) for m in r["applies_models"])
                if not looks_like_machine:
                    r["allowed_models"] = r["applies_models"]
                    r["applies_models"] = []
        # 规则类型判定：param_only = 仅电气参数约束（无品牌无型号），不参与 BOM 型号判定，仅供产品经理补齐
        rtype = str(r.get("rule_type") or "").strip().lower()
        has_formal = bool(r["allowed_models"] or r["allowed_brands"] or r["conditional_brands"])
        if has_formal:
            rtype = "brand_model"          # 模型若把型号写进 param_only，按正式规则处理
        elif rtype != "param_only":
            rtype = "param_only" if r["spec_params"] else ""
        r["rule_type"] = rtype or "brand_model"
        if not r["category"]:
            continue
        if rtype == "param_only":
            r["spec_params"] = _clean_spec_params(r["spec_params"])
            if not (r["spec_params"] or r["qty"]):
                continue
            if not (r.get("notes") or "").strip():
                r["notes"] = (
                    "协议器件清单中未给出该器件的品牌/型号或参数要求（清单内为占位符）"
                    if not r["spec_params"]
                    else "协议仅规定电气参数，未指定品牌/型号；如需按型号管控，请在本行补填允许型号/品牌"
                )
            param_only_rules.append(r)
            continue
        if has_formal:
            cleaned_rules.append(r)
            formal_keys.add((r["category"], _clause_seq_key(r.get("source_clause", ""))))
    # 仅参数规则去重：同一器件（类别+表格序号）已有品牌/型号规则时不再重复展示
    for r in param_only_rules:
        key = (r["category"], _clause_seq_key(r.get("source_clause", "")))
        if key[1] and key in formal_keys:
            continue
        cleaned_rules.append(r)
    data["rules"] = cleaned_rules
    data["param_only_count"] = sum(1 for r in cleaned_rules if r.get("rule_type") == "param_only")
    data["rule_count"] = len(cleaned_rules)
    return data
