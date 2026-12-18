"""幂等初始化示例数据：脱敏演示客户、示例技术协议、示例项目与默认演示账号。

注意：生产环境部署后请立即在「客户与资料库 -> 账号与权限管理」中修改默认管理员密码与注册口令。
"""

from __future__ import annotations

import json

from .db import get_conn, hash_pwd, init_db, now_str

DEMO_CUSTOMERS = [
    ("CA", "客户A（BOM校核示例）"),
    ("CB", "客户B（招投标与采购AVL示例）"),
]

DEMO_BID_RULES = [
    {
        "category": "储能变流器",
        "applies_models": [],
        "allowed_models": ["PCS-2500K-HV", "BCS2500K-B-HUD"],
        "allowed_brands": ["阳光电源", "科华", "上能电气"],
        "conditional_brands": [],
        "source_clause": "招标规范 ★3.2.1",
    },
    {
        "category": "工业交换机",
        "applies_models": [],
        "allowed_models": [],
        "allowed_brands": ["华为", "东土科技", "赫斯曼", "MOXA"],
        "conditional_brands": [],
        "source_clause": "招标规范 3.4.2（仅限短名单品牌）",
    },
    {
        "category": "UPS",
        "applies_models": [],
        "allowed_models": [],
        "allowed_brands": ["伊顿", "施耐德", "华为", "科华"],
        "conditional_brands": ["科士达"],
        "source_clause": "招标规范 3.5.1 + 澄清答疑#2",
    },
    {
        "category": "主断路器",
        "applies_models": [],
        "allowed_models": ["MVS40N3", "MTZ2 40H", "Emax E4.2"],
        "allowed_brands": ["施耐德", "ABB"],
        "conditional_brands": [],
        "source_clause": "招标规范 4.1.1",
    },
]

DEMO_PROTOCOL_SCOPE = [
    {"model_code": "PLAT-A1", "power_mw": 5.0, "cooling": "风冷", "levels": 2, "site": "陆上"},
    {"model_code": "PLAT-A2", "power_mw": 10.0, "cooling": "水冷", "levels": 3, "site": "海上"},
]

DEMO_PROTOCOL_RULES = [
    {
        "category": "主断路器",
        "applies_models": ["PLAT-A1"],
        "allowed_models": ["ACB-4000A", "MVS40N3"],
        "allowed_brands": ["施耐德", "ABB"],
        "conditional_brands": [],
        "source_clause": "示例表 1.1",
    },
    {
        "category": "主断路器",
        "applies_models": ["PLAT-A2"],
        "allowed_models": ["ACB-6300A", "MVS63N3"],
        "allowed_brands": ["施耐德", "ABB"],
        "conditional_brands": [],
        "source_clause": "示例表 1.2",
    },
    {
        "category": "并网接触器",
        "applies_models": [],
        "allowed_models": ["CONT-2500A", "LC1F2600"],
        "allowed_brands": ["施耐德", "ABB"],
        "conditional_brands": [],
        "source_clause": "示例表 2.1",
    },
    {
        "category": "IGBT",
        "applies_models": [],
        "allowed_models": ["IGBT-1700V-600A", "FF600R17ME4"],
        "allowed_brands": ["英飞凌", "富士", "赛米控"],
        "conditional_brands": [],
        "source_clause": "示例表 3.1",
    },
    {
        "category": "开关电源",
        "applies_models": [],
        "allowed_models": ["SDR-120-24", "QUINT4-PS/1AC/24DC/5"],
        "allowed_brands": ["明纬", "菲尼克斯"],
        "conditional_brands": [],
        "source_clause": "示例表 4.1",
    },
    {
        "category": "风机/风扇",
        "applies_models": [],
        "allowed_models": ["R2E225-DEMO-01"],
        "allowed_brands": ["Ebmpapst"],
        "conditional_brands": [],
        "source_clause": "示例表 5.1",
    },
]


def ensure_seed() -> None:
    init_db()
    conn = get_conn()
    ts = now_str()

    # 1. 默认演示账号（首次部署后请及时修改密码）
    for uname, pwd, role, dname in [
        ("admin", "admin123", "admin", "系统管理员"),
        ("pm_demo", "demo1234", "pm", "示例产品经理"),
    ]:
        conn.execute(
            "INSERT OR IGNORE INTO users(username, password_hash, role, display_name) VALUES(?, ?, ?, ?)",
            (uname, hash_pwd(pwd), role, dname),
        )

    # 2. 示例客户（仅在客户表为空时初始化，避免覆盖用户自建数据）
    cust_cnt = conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
    if cust_cnt == 0:
        for code, name in DEMO_CUSTOMERS:
            conn.execute(
                "INSERT OR IGNORE INTO customers(code, name, created_at) VALUES(?, ?, ?)",
                (code, name, ts),
            )

        ca_row = conn.execute("SELECT id FROM customers WHERE code='CA'").fetchone()
        if ca_row:
            ca_id = ca_row["id"]
            cur = conn.execute(
                """INSERT INTO agreements
                   (customer_id, agreement_key, name, agreement_type, version, is_active, source_file, scope_json, rules_json, notes, created_by, created_at)
                   VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, 'system', ?)""",
                (
                    ca_id,
                    "CA-DEMO-01",
                    "客户A 通用平台关键器件技术协议（脱敏示例）",
                    "protocol",
                    "v1.0",
                    "",
                    json.dumps(DEMO_PROTOCOL_SCOPE, ensure_ascii=False),
                    json.dumps(DEMO_PROTOCOL_RULES, ensure_ascii=False),
                    "演示协议，展示多机型范围与多品牌/型号规则结构，可自由修改或删除。",
                    ts,
                ),
            )
            ag_id = cur.lastrowid

            p_cur = conn.execute(
                """INSERT OR IGNORE INTO projects(customer_id, name, machine_code, agreement_ids_json, notes, created_by, created_at)
                   VALUES(?, ?, ?, ?, ?, 'system', ?)""",
                (
                    ca_id,
                    "客户A PLAT-A1 示例项目（含 Tier3 强制指定演示）",
                    "PLAT-A1",
                    json.dumps([ag_id]),
                    "用于演示：项目级强制指定（Tier 3）优先于技术协议（Tier 2）生效",
                    ts,
                ),
            )
            demo_pid = p_cur.lastrowid
            if demo_pid:
                conn.execute(
                    """INSERT INTO project_overrides
                       (project_id, category, allowed_models_json, allowed_brands_json, conditional_brands_json, source_note, effective_date, notes, created_at)
                       VALUES (?, ?, ?, ?, '[]', ?, ?, ?, ?)""",
                    (
                        demo_pid,
                        "主断路器",
                        json.dumps(["MVS40N3"], ensure_ascii=False),
                        json.dumps(["施耐德"], ensure_ascii=False),
                        "示例项目变更单：该项目主断路器单一指定施耐德 MVS40N3",
                        "2026-01-01",
                        "优先级高于技术协议（Tier 2）",
                        ts,
                    ),
                )

        cb_row = conn.execute("SELECT id FROM customers WHERE code='CB'").fetchone()
        if cb_row:
            cb_id = cb_row["id"]
            cur_b = conn.execute(
                """INSERT INTO agreements
                   (customer_id, agreement_key, name, agreement_type, version, is_active, source_file, scope_json, rules_json, notes, created_by, created_at)
                   VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, 'system', ?)""",
                (
                    cb_id,
                    "CB-BID-01",
                    "客户B 储能电站招标规范与采购AVL要求（示例）",
                    "protocol",
                    "v1.0",
                    "",
                    "[]",
                    json.dumps(DEMO_BID_RULES, ensure_ascii=False),
                    "演示通用投标配置清单/采购AVL清单审计（直接识别表格中的「品牌/供应商」与「型号」列）。",
                    ts,
                ),
            )
            ag_b_id = cur_b.lastrowid
            conn.execute(
                """INSERT OR IGNORE INTO projects(customer_id, name, machine_code, agreement_ids_json, notes, created_by, created_at)
                   VALUES(?, ?, ?, ?, ?, 'system', ?)""",
                (
                    cb_id,
                    "客户B 招标配置偏离与AVL采购审计示例",
                    "",
                    json.dumps([ag_b_id]),
                    "用于演示上传含「设备名称 / 投标品牌 / 投标型号」的扁平招标或采购清单（拖入 examples/sample_bid_checklist.xlsx）",
                    ts,
                ),
            )

    conn.commit()
    conn.close()


def reset_password(username: str, new_pwd: str) -> bool:
    conn = get_conn()
    cur = conn.execute("UPDATE users SET password_hash=? WHERE username=?", (hash_pwd(new_pwd), username))
    conn.commit()
    conn.close()
    return cur.rowcount > 0
