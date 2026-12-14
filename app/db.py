"""SQLite 数据库层：支持单客户多协议（独立版本管理）、单客户多项目、项目级强制指定与 AI 接口配置。"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
REPORT_DIR = DATA_DIR / "reports"
DB_PATH = DATA_DIR / "bomcheck_v2.db"
SESSION_COOKIE_MAX_AGE = 10 * 365 * 24 * 3600  # 永久在线（服务端永不过期，Cookie 长期保持并自动续期）
VALID_ROLES = ("admin", "proj_mgr", "pm")
ROLE_LABELS = {
    "admin": "系统管理员",
    "proj_mgr": "项目经理",
    "pm": "产品经理",
}


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def hash_pwd(pwd: str) -> str:
    return hashlib.sha256(("bomcheck_v2_salt:" + pwd).encode("utf-8")).hexdigest()


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    conn = get_conn()
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        username TEXT PRIMARY KEY,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL,           -- 'admin' | 'proj_mgr' | 'pm'
        display_name TEXT NOT NULL,
        is_active INTEGER NOT NULL DEFAULT 1,
        customer_ids_json TEXT NOT NULL DEFAULT '["*"]',
        created_at TEXT NOT NULL DEFAULT ''
    );

    CREATE TABLE IF NOT EXISTS sessions (
        sid TEXT PRIMARY KEY,
        username TEXT NOT NULL,
        created_at TEXT NOT NULL,
        expires_at INTEGER NOT NULL   -- 0 表示永久有效，仅在主动退出/停用/删号/改密时失效
    );

    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS customers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        created_at TEXT NOT NULL
    );

    -- 多协议支持：每个客户可同时拥有多份生效协议（如平台A协议、平台B协议、通用白名单）
    -- 同一 agreement_key 发布新版本时，仅使同一 agreement_key 的旧版本失效，不影响其他平台协议！
    CREATE TABLE IF NOT EXISTS agreements (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        customer_id INTEGER NOT NULL REFERENCES customers(id),
        agreement_key TEXT NOT NULL,      -- 例如 'CA-DEMO-01' / 'CA-WHITELIST'
        name TEXT NOT NULL,
        agreement_type TEXT NOT NULL,     -- 'protocol' (机型技术协议, Tier2) | 'whitelist' (客户通用白名单, Tier1)
        version TEXT NOT NULL,
        is_active INTEGER NOT NULL DEFAULT 1,
        source_file TEXT DEFAULT '',
        scope_json TEXT NOT NULL DEFAULT '[]',
        rules_json TEXT NOT NULL DEFAULT '[]',
        notes TEXT DEFAULT '',
        created_by TEXT DEFAULT 'system',
        created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS projects (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        customer_id INTEGER NOT NULL REFERENCES customers(id),
        name TEXT NOT NULL,
        machine_code TEXT DEFAULT '',     -- 可空，若填则优先按此机型校核
        agreement_ids_json TEXT NOT NULL DEFAULT '[]',
        notes TEXT DEFAULT '',
        created_by TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        UNIQUE(customer_id, name)
    );

    -- 项目级强制指定（Tier3 最高优先级，覆盖技术协议与客户白名单）
    CREATE TABLE IF NOT EXISTS project_overrides (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        category TEXT NOT NULL,
        allowed_models_json TEXT NOT NULL DEFAULT '[]',
        allowed_brands_json TEXT NOT NULL DEFAULT '[]',
        conditional_brands_json TEXT NOT NULL DEFAULT '[]',
        source_note TEXT NOT NULL DEFAULT '',
        effective_date TEXT DEFAULT '',
        notes TEXT DEFAULT '',
        created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS check_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        customer_id INTEGER REFERENCES customers(id),
        project_id INTEGER REFERENCES projects(id),
        bom_filename TEXT NOT NULL,
        root_part_no TEXT DEFAULT '',
        root_model TEXT DEFAULT '',
        machine_codes TEXT DEFAULT '',
        can_archive INTEGER NOT NULL DEFAULT 0,
        fail_count INTEGER NOT NULL DEFAULT 0,
        cond_count INTEGER NOT NULL DEFAULT 0,
        review_count INTEGER NOT NULL DEFAULT 0,
        pass_count INTEGER NOT NULL DEFAULT 0,
        result_json TEXT NOT NULL,
        report_file TEXT DEFAULT '',
        matched_agreement_ids_json TEXT NOT NULL DEFAULT '[]',
        created_by TEXT NOT NULL DEFAULT '',
        created_by_name TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    );
    """)
    # 兼容老库：平滑补充新增字段
    u_cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
    if "is_active" not in u_cols:
        conn.execute("ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1")
    if "customer_ids_json" not in u_cols:
        conn.execute("ALTER TABLE users ADD COLUMN customer_ids_json TEXT NOT NULL DEFAULT '[\"*\"]'")
    if "created_at" not in u_cols:
        conn.execute("ALTER TABLE users ADD COLUMN created_at TEXT NOT NULL DEFAULT ''")
    p_cols = {r["name"] for r in conn.execute("PRAGMA table_info(projects)").fetchall()}
    if "created_by" not in p_cols:
        conn.execute("ALTER TABLE projects ADD COLUMN created_by TEXT NOT NULL DEFAULT ''")
    h_cols = {r["name"] for r in conn.execute("PRAGMA table_info(check_history)").fetchall()}
    if "created_by" not in h_cols:
        conn.execute("ALTER TABLE check_history ADD COLUMN created_by TEXT NOT NULL DEFAULT ''")
    if "created_by_name" not in h_cols:
        conn.execute("ALTER TABLE check_history ADD COLUMN created_by_name TEXT NOT NULL DEFAULT ''")
    if "matched_agreement_ids_json" not in h_cols:
        conn.execute("ALTER TABLE check_history ADD COLUMN matched_agreement_ids_json TEXT NOT NULL DEFAULT '[]'")
    conn.commit()
    conn.close()


def parse_user_customer_ids(raw_json: str | None) -> tuple[bool, list[int]]:
    """解析产品经理负责客户配置，返回 (all_customers, customer_ids)。
    - '["*"]' 表示负责全部客户；
    - '[1, 2]' 表示仅负责指定客户 ID；
    - '[]' 表示暂未分配负责客户。
    """
    try:
        arr = json.loads(raw_json or '["*"]')
    except Exception:
        return True, []
    if not isinstance(arr, list):
        return True, []
    if "*" in arr:
        return True, []
    ids: list[int] = []
    for x in arr:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    return False, sorted(set(ids))


def create_session(username: str) -> str:
    """创建永久在线会话（expires_at=0 表示永不过期，除非主动退出或管理员停用）。"""
    sid = secrets.token_hex(24)
    conn = get_conn()
    conn.execute(
        "INSERT INTO sessions(sid, username, created_at, expires_at) VALUES(?, ?, ?, 0)",
        (sid, username, now_str()),
    )
    conn.commit()
    conn.close()
    return sid


def get_session_user(sid: str) -> dict[str, Any] | None:
    if not sid:
        return None
    now_ts = int(time.time())
    conn = get_conn()
    row = conn.execute(
        """SELECT u.username, u.role, u.display_name, u.is_active, u.customer_ids_json, s.expires_at
           FROM sessions s
           JOIN users u ON u.username = s.username
           WHERE s.sid = ?""",
        (sid,),
    ).fetchone()
    # expires_at == 0 表示永久在线；旧会话 >0 且已过期则清理
    if not row or (row["expires_at"] > 0 and row["expires_at"] < now_ts) or not row["is_active"]:
        if row:
            conn.execute("DELETE FROM sessions WHERE sid = ?", (sid,))
            conn.commit()
        conn.close()
        return None
    # 将老的 30 天会话平滑升级为永久在线
    if row["expires_at"] > 0:
        conn.execute("UPDATE sessions SET expires_at = 0 WHERE sid = ?", (sid,))
        conn.commit()
    conn.close()
    all_cust, cust_ids = parse_user_customer_ids(row["customer_ids_json"])
    return {
        "username": row["username"],
        "role": row["role"],
        "display_name": row["display_name"],
        "role_label": ROLE_LABELS.get(row["role"], row["role"]),
        "all_customers": True if row["role"] == "admin" else all_cust,
        "customer_ids": [] if row["role"] == "admin" else cust_ids,
    }


def delete_session(sid: str) -> None:
    if not sid:
        return
    conn = get_conn()
    conn.execute("DELETE FROM sessions WHERE sid = ?", (sid,))
    conn.commit()
    conn.close()


def delete_user_sessions(username: str) -> None:
    if not username:
        return
    conn = get_conn()
    conn.execute("DELETE FROM sessions WHERE username = ?", (username,))
    conn.commit()
    conn.close()


def get_settings() -> dict[str, str]:
    conn = get_conn()
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    conn.close()
    cfg = {r["key"]: r["value"] for r in rows}
    # 环境变量优先覆盖默认值
    defaults = {
        "deepseek_base_url": os.environ.get("DEEPSEEK_BASE_URL", ""),
        "deepseek_api_key": os.environ.get("DEEPSEEK_API_KEY", ""),
        "deepseek_model": os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"),
        "deepseek_timeout": os.environ.get("DEEPSEEK_TIMEOUT", "300"),
        "allow_proj_mgr_register": "1",
        "pm_register_code": os.environ.get("PM_REGISTER_CODE", "PM2026"),
    }
    for k, v in defaults.items():
        if k not in cfg:
            cfg[k] = v
    return cfg


def save_settings(updates: dict[str, Any]) -> dict[str, str]:
    conn = get_conn()
    allowed = (
        "deepseek_base_url",
        "deepseek_api_key",
        "deepseek_model",
        "deepseek_timeout",
        "allow_proj_mgr_register",
        "pm_register_code",
    )
    for k, v in updates.items():
        if k in allowed:
            conn.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (k, str(v).strip()),
            )
    conn.commit()
    conn.close()
    return get_settings()
