"""导出带原表标红高亮与「协议要求 vs BOM 校核」一一对应汇总页的归档 Excel 报告。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

FILL_RED = PatternFill("solid", fgColor="FFE4E6")
FILL_AMBER = PatternFill("solid", fgColor="FEF3C7")
FILL_GREEN = PatternFill("solid", fgColor="ECFDF5")
FILL_GREY = PatternFill("solid", fgColor="F1F5F9")
FILL_HDR = PatternFill("solid", fgColor="1E293B")
FILL_HDR_REQ = PatternFill("solid", fgColor="0F172A")
FILL_SUBHDR = PatternFill("solid", fgColor="E2E8F0")

FONT_HDR = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
FONT_SUBHDR = Font(name="Microsoft YaHei", size=10, bold=True, color="1E293B")
FONT_RED = Font(name="Microsoft YaHei", size=10, bold=True, color="B91C1C")
FONT_AMBER = Font(name="Microsoft YaHei", size=10, bold=True, color="B45309")
FONT_GREEN = Font(name="Microsoft YaHei", size=10, bold=False, color="047857")
FONT_GREY = Font(name="Microsoft YaHei", size=10, bold=False, color="64748B")
FONT_NORM = Font(name="Microsoft YaHei", size=10, color="1E293B")

THIN = Side(style="thin", color="CBD5E1")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def _verdict_style(v: str) -> tuple[PatternFill, Font]:
    if v == "FAIL_REMOVE":
        return FILL_RED, FONT_RED
    if v in ("PASS_COND", "REVIEW"):
        return FILL_AMBER, FONT_AMBER
    if v == "PASS":
        return FILL_GREEN, FONT_GREEN
    return FILL_GREY, FONT_GREY


def export_marked_excel(
    bom_path: str | Path,
    check_result: dict[str, Any],
    out_path: str | Path,
    meta: dict[str, str],
) -> Path:
    wb = openpyxl.load_workbook(bom_path)
    ws = wb.active

    # 1. 原 BOM 表右侧追加 4 列标红/标黄/标绿
    sev_rank = {"FAIL_REMOVE": 0, "PASS_COND": 1, "REVIEW": 2, "PASS": 3, "EXEMPT": 4, "UNMATCHED": 5}
    row_findings: dict[int, list[dict[str, Any]]] = {}
    for f in check_result.get("findings", []):
        r = f.get("row")
        if r is not None:
            row_findings.setdefault(int(r), []).append(f)

    base_col = ws.max_column + 1
    hdr_row = int(check_result.get("header_row") or 1)
    extra_headers = ["校核结论", "器件类别", "需剔除/异常说明", "判定依据（协议/项目指定）"]
    for i, h in enumerate(extra_headers):
        c = ws.cell(hdr_row, base_col + i, h)
        c.fill = FILL_HDR
        c.font = FONT_HDR
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = BORDER

    for r, flist in row_findings.items():
        flist.sort(key=lambda x: sev_rank.get(x["verdict"], 9))
        top = flist[0]
        v = top["verdict"]
        fill, font = _verdict_style(v)

        if v in ("FAIL_REMOVE", "PASS_COND", "REVIEW"):
            for col in range(1, base_col):
                cell = ws.cell(r, col)
                cell.fill = fill
                if v == "FAIL_REMOVE":
                    cell.font = FONT_RED

        vals = [
            top["verdict_label"],
            " / ".join(dict.fromkeys(x["category"] for x in flist)),
            "；".join(x["message"] for x in flist),
            "；".join(dict.fromkeys(x["source_label"] for x in flist)),
        ]
        for i, val in enumerate(vals):
            cell = ws.cell(r, base_col + i, val)
            cell.fill = fill
            cell.font = font if i == 0 else FONT_NORM
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            cell.border = BORDER

    ws.column_dimensions[openpyxl.utils.get_column_letter(base_col)].width = 18
    ws.column_dimensions[openpyxl.utils.get_column_letter(base_col + 1)].width = 16
    ws.column_dimensions[openpyxl.utils.get_column_letter(base_col + 2)].width = 48
    ws.column_dimensions[openpyxl.utils.get_column_letter(base_col + 3)].width = 36

    # 2. 置顶「校核汇总」Sheet：左侧 3 列「协议/项目要求」(器件描述 | 厂家 | 型号)，右侧「BOM 校核结果」（不写父级），一一对应输出
    ws_sum = wb.create_sheet("校核汇总", 0)
    counts = check_result["counts"]
    can_arch = "可归档（无不合格项）" if check_result["can_archive"] else f"不可归档（发现 {counts['FAIL_REMOVE']} 项不合格需剔除）"
    if not check_result["can_archive"] and check_result.get("archive_block_reason"):
        can_arch = str(check_result["archive_block_reason"])
    info_rows = [
        ("BOM 文件", check_result["bom_filename"]),
        ("整机编码 / 型号", f"{check_result['root_part_no']} / {check_result['root_model']}"),
        ("客户 / 项目", f"{meta.get('customer_name', '')} / {meta.get('project_name', '')}"),
        ("机型识别", check_result["machine_reason"]),
        ("归档结论", can_arch),
        (
            "统计汇总",
            f"不合格(需剔除): {counts['FAIL_REMOVE']}  |  需甲方确认: {counts['PASS_COND']}  |  需人工复核: {counts['REVIEW']}"
            f"  |  合格: {counts['PASS']}  |  不做校验: {counts.get('EXEMPT', 0)}  |  未检出: {counts.get('UNMATCHED', 0)}",
        ),
    ]
    for w in (check_result.get("scope_warnings") or []):
        info_rows.append(("校核范围提示", str(w)))

    param_sum = (check_result.get("param_check") or {}).get("summary") or {}
    if param_sum.get("TOTAL"):
        info_rows.append((
            "参数比对（参考·不影响归档）",
            f"一致 {param_sum.get('MATCH', 0)}  ·  不符 {param_sum.get('MISMATCH', 0)}  ·  部分一致 {param_sum.get('PARTIAL', 0)}"
            f"  ·  BOM未标参数 {param_sum.get('UNVERIFIABLE', 0)}  ·  未找到器件 {param_sum.get('NO_DEVICE', 0)}",
        ))

    for idx, (k, v) in enumerate(info_rows, 1):
        ck = ws_sum.cell(idx, 1, k)
        ws_sum.merge_cells(start_row=idx, start_column=2, end_row=idx, end_column=11)
        cv = ws_sum.cell(idx, 2, v)
        ck.font = Font(name="Microsoft YaHei", size=10, bold=True, color="1E293B")
        cv.font = FONT_RED if (k == "归档结论" and not check_result["can_archive"]) else FONT_NORM
        for c_i in range(1, 12):
            ws_sum.cell(idx, c_i).border = BORDER

    # 两级分组表头（对齐图2示意图：序号 + 左侧 协议/项目要求[器件描述|厂家|型号] + 右侧 BOM校核结果）
    grp_r = len(info_rows) + 2
    sub_r = grp_r + 1

    ws_sum.merge_cells(start_row=grp_r, start_column=1, end_row=sub_r, end_column=1)
    ws_sum.merge_cells(start_row=grp_r, start_column=2, end_row=grp_r, end_column=4)
    ws_sum.merge_cells(start_row=grp_r, start_column=5, end_row=grp_r, end_column=11)
    c_seq = ws_sum.cell(grp_r, 1, "序号")
    c_req_grp = ws_sum.cell(grp_r, 2, "协议/项目要求")
    c_bom_grp = ws_sum.cell(grp_r, 5, "BOM 校核结果（与协议规则一一对应）")
    for c_i in range(1, 12):
        cell = ws_sum.cell(grp_r, c_i)
        cell.fill = FILL_SUBHDR if c_i == 1 else (FILL_HDR_REQ if c_i <= 4 else FILL_HDR)
        cell.font = FONT_SUBHDR if c_i == 1 else FONT_HDR
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = BORDER
    c_seq.value = "序号"
    c_req_grp.value = "协议/项目要求"
    c_bom_grp.value = "BOM 校核结果（与协议规则一一对应）"
    ws_sum.row_dimensions[grp_r].height = 24

    sub_headers = [
        "器件描述", "厂家", "型号",
        "校核结论", "BOM行号", "BOM物料编码", "BOM物料描述", "BOM厂家型号", "需剔除/异常说明", "判定依据",
    ]
    for c_idx, h in enumerate(sub_headers, 2):
        cell = ws_sum.cell(sub_r, c_idx, h)
        cell.fill = FILL_SUBHDR
        cell.font = FONT_SUBHDR
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = BORDER
    ws_sum.row_dimensions[sub_r].height = 22

    findings = check_result.get("findings", [])
    cur_r = sub_r + 1
    seq_no = 0
    # 按规则序号分组，使左侧 3 列（器件描述/厂家/型号）在同规则命中多行时纵向合并对齐
    i = 0
    while i < len(findings):
        f0 = findings[i]
        r_key = (f0.get("rule_index"), f0.get("req_category") or f0.get("category"))
        j = i + 1
        while j < len(findings):
            fj = findings[j]
            if (fj.get("rule_index"), fj.get("req_category") or fj.get("category")) != r_key:
                break
            j += 1

        group = findings[i:j]
        start_row = cur_r
        end_row = cur_r + len(group) - 1

        req_cat = f0.get("req_category") or f0.get("category") or ""
        req_brands = "\n".join(f0.get("req_brands") or []) or "—"
        req_models = "\n".join(f0.get("req_models") or []) or "（仅限厂家）"

        for f in group:
            v = f["verdict"]
            fill, font = _verdict_style(v)
            seq_no += 1
            row_vals = [
                seq_no,
                req_cat,
                req_brands,
                req_models,
                f["verdict_label"],
                f"第 {f['row']} 行" if f.get("row") is not None else "—",
                f.get("part_no") or "—",
                f.get("desc") or "—",
                f.get("bom_model") or "—",
                f.get("message") or "",
                f.get("source_label") or "",
            ]
            for c_idx, val in enumerate(row_vals, 1):
                cell = ws_sum.cell(cur_r, c_idx, val)
                cell.border = BORDER
                if c_idx == 1:
                    cell.alignment = Alignment(horizontal="center", vertical="center")
                    cell.font = FONT_NORM
                elif c_idx <= 4:
                    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                    cell.font = Font(name="Microsoft YaHei", size=10, bold=(c_idx == 2), color="1E293B")
                else:
                    cell.alignment = Alignment(horizontal="center" if c_idx in (5, 6) else "left", vertical="center", wrap_text=True)
                    cell.fill = fill if (v != "PASS" or c_idx == 5) else PatternFill()
                    cell.font = font if c_idx == 5 else (FONT_GREY if v in ("EXEMPT", "UNMATCHED") else FONT_NORM)
            cur_r += 1

        if end_row > start_row:
            for c_idx in (2, 3, 4):
                ws_sum.merge_cells(start_row=start_row, start_column=c_idx, end_row=end_row, end_column=c_idx)

        i = j

    widths = [6, 18, 18, 28, 18, 11, 15, 34, 32, 44, 34]
    for idx_w, w in enumerate(widths, 1):
        ws_sum.column_dimensions[openpyxl.utils.get_column_letter(idx_w)].width = w
    ws_sum.freeze_panes = f"E{sub_r + 1}"

    # 3. 「参数比对」Sheet（影子模式：协议仅电气参数的规则 vs BOM 实际参数，仅供参考，不影响归档结论）
    param = check_result.get("param_check") or {}
    p_items = param.get("items") or []
    if p_items:
        ws_p = wb.create_sheet("参数比对(参考)")
        title = ws_p.cell(1, 1, "参数比对（影子模式·仅参考，不参与归档判定）")
        title.font = Font(name="Microsoft YaHei", size=12, bold=True, color="1E293B")
        ws_p.merge_cells(start_row=1, start_column=1, end_row=1, end_column=7)
        s = param.get("summary") or {}
        note = ws_p.cell(
            2, 1,
            f"共 {s.get('TOTAL', len(p_items))} 项：参数一致 {s.get('MATCH', 0)} · 参数不符 {s.get('MISMATCH', 0)}"
            f" · 部分一致 {s.get('PARTIAL', 0)} · BOM未标参数 {s.get('UNVERIFIABLE', 0)} · 未找到器件 {s.get('NO_DEVICE', 0)}",
        )
        note.font = FONT_GREY
        ws_p.merge_cells(start_row=2, start_column=1, end_row=2, end_column=7)

        p_headers = ["器件（协议叫法）", "协议要求参数", "协议数量", "BOM 行号", "BOM 物料描述", "BOM 厂家型号", "比对结果"]
        hr = 4
        for c_idx, h in enumerate(p_headers, 1):
            cell = ws_p.cell(hr, c_idx, h)
            cell.fill = FILL_HDR
            cell.font = FONT_HDR
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = BORDER
        ws_p.row_dimensions[hr].height = 22

        p_fill = {"MATCH": (FILL_GREEN, FONT_GREEN), "MISMATCH": (FILL_RED, FONT_RED),
                  "PARTIAL": (FILL_AMBER, FONT_AMBER), "UNVERIFIABLE": (FILL_GREY, FONT_GREY)}
        pr = hr + 1
        for it in p_items:
            cands = it.get("candidates") or []
            show = cands if cands else [None]
            start_row = pr
            for cand in show:
                fill, font = p_fill.get(it.get("status"), (FILL_GREY, FONT_GREY))
                verdict_txt = f"{it.get('status_label') or ''}：{it.get('reason') or ''}" if cand is None or cand is show[0] else (cand.get("status_label") or "")
                vals = [
                    it.get("category") or "",
                    it.get("spec_params") or "",
                    it.get("qty_spec") or "—",
                    f"第 {cand['row']} 行" if cand else "—",
                    (cand or {}).get("desc") or "—",
                    (cand or {}).get("model") or "—",
                    verdict_txt,
                ]
                for c_idx, val in enumerate(vals, 1):
                    cell = ws_p.cell(pr, c_idx, val)
                    cell.border = BORDER
                    cell.alignment = Alignment(horizontal="center" if c_idx in (2, 3, 4) else "left", vertical="center", wrap_text=True)
                    cell.font = FONT_NORM
                    if c_idx in (1, 7):
                        cell.fill = fill
                        cell.font = font
                pr += 1
            if pr - 1 > start_row:
                for c_idx in (1, 2, 3):
                    ws_p.merge_cells(start_row=start_row, start_column=c_idx, end_row=pr - 1, end_column=c_idx)

        p_widths = [20, 32, 9, 10, 52, 30, 60]
        for idx_w, w in enumerate(p_widths, 1):
            ws_p.column_dimensions[openpyxl.utils.get_column_letter(idx_w)].width = w
        ws_p.freeze_panes = f"A{hr + 1}"

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out
