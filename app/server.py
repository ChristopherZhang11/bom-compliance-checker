"""BOM 校核系统 v2.0 —— 零外部 Web 框架依赖的轻量内网 HTTP 服务。"""

from __future__ import annotations

import base64
import json
import os
import re
import secrets
import socket
import sys
import tempfile
import time
import urllib.parse
from datetime import datetime
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .db import (
    REPORT_DIR,
    ROLE_LABELS,
    SESSION_COOKIE_MAX_AGE,
    UPLOAD_DIR,
    VALID_ROLES,
    create_session,
    delete_session,
    delete_user_sessions,
    get_conn,
    get_session_user,
    get_settings,
    hash_pwd,
    now_str,
    parse_user_customer_ids,
    save_settings,
)
from .engine.bom_parser import parse_bom
from .engine.checker import canonical_category, match_machine_codes, resolve_effective_rules, run_check
from .engine.llm_extractor import (
    call_deepseek_api,
    extract_document_text,
    extract_rules_with_deepseek,
    parse_structured_excel_offline,
    test_deepseek_connection,
)
from .engine.param_check import build_param_check
from .engine.material_catalog import (
    CATALOG_PATH,
    get_material_catalog,
    parse_catalog_upload,
    update_material_catalog,
)
from .engine.report import export_marked_excel
from .seeddata import ensure_seed

WEB_DIR = Path(__file__).resolve().parent / "web"


def _can_download_report(user: dict[str, Any] | None, owner_username: str | None) -> bool:
    """核心权限原则：仅系统管理员与对应项目经理本人可下载校核后的 BOM 报告。"""
    if not user:
        return False
    role = user.get("role")
    if role == "admin":
        return True
    if role == "proj_mgr":
        return bool(owner_username) and owner_username == user.get("username")
    return False


def _parse_int_list(raw_json: str | None) -> list[int]:
    try:
        arr = json.loads(raw_json or "[]")
        if not isinstance(arr, list):
            return []
        return [int(x) for x in arr if str(x).isdigit()]
    except Exception:
        return []


def _pm_owned_scope(conn: Any, username: str) -> tuple[set[int], set[int]]:
    """返回产品经理本人上传的协议 ID 集合与关联项目 ID 集合（本人创建或绑定了本人协议）。"""
    ag_rows = conn.execute("SELECT id FROM agreements WHERE created_by=?", (username,)).fetchall()
    owned_ag_ids = {int(r["id"]) for r in ag_rows}
    owned_proj_ids: set[int] = set()
    for p in conn.execute("SELECT id, created_by, agreement_ids_json FROM projects").fetchall():
        p_ags = set(_parse_int_list(p["agreement_ids_json"]))
        if (p["created_by"] or "") == username or (p_ags & owned_ag_ids):
            owned_proj_ids.add(int(p["id"]))
    return owned_ag_ids, owned_proj_ids


def _history_matches_pm(h_row: Any, owned_ag_ids: set[int], owned_proj_ids: set[int]) -> bool:
    """判断 BOM 校核记录是否与该产品经理上传的协议匹配校核过。"""
    if not owned_ag_ids and not owned_proj_ids:
        return False
    raw_matched = h_row["matched_agreement_ids_json"] if "matched_agreement_ids_json" in h_row.keys() else "[]"
    matched_ids = set(_parse_int_list(raw_matched))
    if matched_ids:
        return bool(matched_ids & owned_ag_ids)
    # 兼容升级前的历史记录：仅匹配绑定了本人协议或本人创建的项目
    pid = h_row["project_id"]
    return pid is not None and int(pid) in owned_proj_ids


def _session_cookie_header(sid: str) -> str:
    return f"bomcheck_sid={sid}; Path=/; Max-Age={SESSION_COOKIE_MAX_AGE}; HttpOnly; SameSite=Lax"


def _safe_filename(name: str) -> str:
    base = Path(name or "upload.bin").name
    return re.sub(r'[\\/:*?"<>|]+', "_", base)


class BomCheckHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        print(f"[{datetime.now().strftime('%H:%M:%S')}] {self.address_string()} {fmt % args}")

    def _current_user(self) -> dict[str, Any] | None:
        raw_cookie = self.headers.get("Cookie", "")
        if not raw_cookie:
            return None
        c = cookies.SimpleCookie()
        c.load(raw_cookie)
        if "bomcheck_sid" in c:
            return get_session_user(c["bomcheck_sid"].value)
        return None

    def _send_json(self, data: Any, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path, content_type: str, download_name: str | None = None) -> None:
        if not path.exists() or not path.is_file():
            self._send_json({"error": "文件不存在"}, 404)
            return
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if download_name:
            encoded = urllib.parse.quote(download_name)
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{encoded}")
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def _require_auth(self) -> dict[str, Any] | None:
        user = self._current_user()
        if not user:
            self._send_json({"error": "请先登录"}, 401)
            return None
        return user

    def _require_roles(self, roles: tuple[str, ...], msg: str = "当前账号无权执行此操作") -> dict[str, Any] | None:
        user = self._require_auth()
        if not user:
            return None
        if user.get("role") not in roles:
            self._send_json({"error": msg}, 403)
            return None
        return user

    def _require_admin(self) -> dict[str, Any] | None:
        return self._require_roles(("admin",), "仅系统管理员可访问此功能")

    def _require_pm_or_admin(self) -> dict[str, Any] | None:
        return self._require_roles(("admin", "pm"), "仅产品经理或系统管理员可操作协议、项目与规则")

    def _require_checker(self) -> dict[str, Any] | None:
        return self._require_roles(("admin", "proj_mgr"), "请使用项目经理或系统管理员账号登录后进行 BOM 校核")

    def _db_customer_codes(self) -> dict[str, str]:
        conn = get_conn()
        rows = conn.execute("SELECT code, name FROM customers").fetchall()
        conn.close()
        return {r["code"]: r["name"] for r in rows}

    # ---------- GET ----------
    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            self._send_file(WEB_DIR / "index.html", "text/html; charset=utf-8")
            return
        if path == "/api/bootstrap":
            self._handle_bootstrap()
            return
        if path == "/api/history":
            if not self._require_auth():
                return
            self._handle_history()
            return
        if re.fullmatch(r"/api/history/\d+", path):
            if not self._require_auth():
                return
            hid = int(path.split("/")[3])
            self._handle_history_detail(hid)
            return
        if path == "/api/agreements":
            if not self._require_pm_or_admin():
                return
            self._handle_list_agreements(qs)
            return
        if path == "/api/users":
            if not self._require_admin():
                return
            self._handle_list_users()
            return
        if path == "/api/material_catalog":
            if not self._require_pm_or_admin():
                return
            self._handle_material_catalog_query(qs)
            return
        if path == "/api/material_catalog/export":
            if not self._require_pm_or_admin():
                return
            dl_name = f"物料主数据库_{datetime.now().strftime('%Y%m%d')}.csv"
            self._send_file(CATALOG_PATH, "text/csv; charset=utf-8", download_name=dl_name)
            return
        if path.startswith("/api/projects/") and path.endswith("/overrides"):
            pid = int(path.split("/")[3])
            self._handle_list_overrides(pid)
            return
        if re.fullmatch(r"/api/projects/\d+/effective_rules", path):
            pid = int(path.split("/")[3])
            self._handle_project_effective_rules(pid)
            return
        if path == "/api/settings":
            if not self._require_admin():
                return
            cfg = get_settings()
            # 脱敏返回 key（不把明文密钥下发给前端）
            masked = dict(cfg)
            raw_key = masked.pop("deepseek_api_key", "")
            if raw_key:
                masked["deepseek_api_key_masked"] = (raw_key[:4] + "****" + raw_key[-4:]) if len(raw_key) > 8 else "****"
                masked["has_api_key"] = True
            else:
                masked["deepseek_api_key_masked"] = ""
                masked["has_api_key"] = False
            self._send_json(masked)
            return
        if path.startswith("/api/reports/"):
            fname = urllib.parse.unquote(path[len("/api/reports/"):])
            self._handle_download_report(fname)
            return

        self._send_json({"error": "Not Found"}, 404)

    # ---------- POST ----------
    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            if path == "/api/login":
                self._handle_login()
            elif path == "/api/register":
                self._handle_register()
            elif path == "/api/logout":
                self._handle_logout()
            elif path == "/api/me/password":
                if not self._require_auth():
                    return
                self._handle_change_password()
            elif path == "/api/bom/preview":
                if not self._require_checker():
                    return
                self._handle_bom_preview()
            elif path == "/api/bom/check":
                if not self._require_checker():
                    return
                self._handle_bom_check()
            elif path == "/api/extract/document":
                if not self._require_pm_or_admin():
                    return
                self._handle_extract_document()
            elif path == "/api/customers":
                if not self._require_admin():
                    return
                self._handle_create_customer()
            elif path == "/api/users":
                if not self._require_admin():
                    return
                self._handle_create_users()
            elif path == "/api/material_catalog/import":
                if not self._require_pm_or_admin():
                    return
                self._handle_material_catalog_import()
            elif path == "/api/agreements/upload_publish":
                if not self._require_pm_or_admin():
                    return
                self._handle_upload_publish()
            elif path == "/api/agreements":
                if not self._require_pm_or_admin():
                    return
                self._handle_create_agreement()
            elif path == "/api/projects":
                if not self._require_pm_or_admin():
                    return
                self._handle_create_project()
            elif path.startswith("/api/projects/") and path.endswith("/overrides"):
                if not self._require_pm_or_admin():
                    return
                pid = int(path.split("/")[3])
                self._handle_add_override(pid)
            elif path == "/api/settings":
                if not self._require_admin():
                    return
                data = self._read_json()
                save_settings(data)
                self._send_json({"ok": True})
            elif path == "/api/settings/test":
                if not self._require_admin():
                    return
                self._handle_test_deepseek()
            else:
                self._send_json({"error": "Not Found"}, 404)
        except Exception as e:
            self._send_json({"error": str(e)}, 400)

    # ---------- PUT ----------
    def do_PUT(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if re.fullmatch(r"/api/customers/\d+", path):
                if not self._require_admin():
                    return
                cid = int(path.split("/")[3])
                self._handle_update_customer(cid)
                return
            if re.fullmatch(r"/api/projects/\d+", path):
                if not self._require_pm_or_admin():
                    return
                pid = int(path.split("/")[3])
                self._handle_update_project(pid)
                return
            if re.fullmatch(r"/api/agreements/\d+/rules", path):
                if not self._require_pm_or_admin():
                    return
                aid = int(path.split("/")[3])
                self._handle_update_agreement_rules(aid)
                return
            if path.startswith("/api/users/") and len(path.split("/")) == 4:
                if not self._require_admin():
                    return
                uname = urllib.parse.unquote(path.split("/")[3])
                self._handle_update_user(uname)
                return
            self._send_json({"error": "Not Found"}, 404)
        except Exception as e:
            self._send_json({"error": str(e)}, 400)

    # ---------- DELETE ----------
    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if re.fullmatch(r"/api/overrides/\d+", path):
                user = self._require_pm_or_admin()
                if not user:
                    return
                oid = int(path.split("/")[3])
                conn = get_conn()
                ov_row = conn.execute("SELECT project_id FROM project_overrides WHERE id=?", (oid,)).fetchone()
                if ov_row and user.get("role") == "pm":
                    _, owned_pids = _pm_owned_scope(conn, user["username"])
                    if ov_row["project_id"] not in owned_pids:
                        conn.close()
                        self._send_json({"error": "仅可操作您本人协议关联的项目强制指定"}, 403)
                        return
                conn.execute("DELETE FROM project_overrides WHERE id=?", (oid,))
                conn.commit()
                conn.close()
                self._send_json({"ok": True})
                return
            if re.fullmatch(r"/api/customers/\d+", path):
                if not self._require_admin():
                    return
                cid = int(path.split("/")[3])
                self._handle_delete_customer(cid)
                return
            if re.fullmatch(r"/api/projects/\d+", path):
                if not self._require_pm_or_admin():
                    return
                pid = int(path.split("/")[3])
                self._handle_delete_project(pid)
                return
            if re.fullmatch(r"/api/agreements/\d+", path):
                if not self._require_pm_or_admin():
                    return
                aid = int(path.split("/")[3])
                self._handle_delete_agreement(aid)
                return
            if path.startswith("/api/users/") and len(path.split("/")) == 4:
                if not self._require_admin():
                    return
                uname = urllib.parse.unquote(path.split("/")[3])
                self._handle_delete_user(uname)
                return
            self._send_json({"error": "Not Found"}, 404)
        except Exception as e:
            self._send_json({"error": str(e)}, 400)

    # ---------- Handlers ----------
    def _handle_login(self) -> None:
        data = self._read_json()
        uname = (data.get("username") or "").strip()
        pwd = data.get("password") or ""
        conn = get_conn()
        row = conn.execute("SELECT * FROM users WHERE username=?", (uname,)).fetchone()
        conn.close()
        if not row or row["password_hash"] != hash_pwd(pwd):
            self._send_json({"error": "用户名或密码错误"}, 401)
            return
        if not row["is_active"]:
            self._send_json({"error": "该账号已被系统管理员停用"}, 403)
            return
        sid = create_session(row["username"])
        all_cust, cust_ids = parse_user_customer_ids(row["customer_ids_json"])
        user_info = {
            "username": row["username"],
            "role": row["role"],
            "display_name": row["display_name"],
            "role_label": ROLE_LABELS.get(row["role"], row["role"]),
            "all_customers": True if row["role"] == "admin" else all_cust,
            "customer_ids": [] if row["role"] == "admin" else cust_ids,
        }
        self._send_json(
            {"ok": True, "user": user_info},
            extra_headers={"Set-Cookie": _session_cookie_header(sid)},
        )

    def _handle_register(self) -> None:
        """工号自助注册：项目经理免口令直接注册，产品经理凭管理员设定的内部口令注册（严禁注册管理员）。"""
        cfg = get_settings()
        data = self._read_json()
        role = (data.get("role") or "proj_mgr").strip()
        if role not in ("proj_mgr", "pm"):
            self._send_json({"error": "不支持注册该角色"}, 400)
            return
        if role == "proj_mgr":
            if cfg.get("allow_proj_mgr_register", "1") != "1":
                self._send_json({"error": "管理员已关闭项目经理自助注册，请联系系统管理员开通账号"}, 403)
                return
        else:
            pm_code = (cfg.get("pm_register_code") or "").strip()
            if not pm_code:
                self._send_json({"error": "管理员未开启产品经理口令注册，请联系系统管理员开通账号"}, 403)
                return
            in_code = (data.get("invite_code") or "").strip()
            if in_code != pm_code:
                self._send_json({"error": "产品经理注册口令错误，请联系管理员获取正确口令"}, 403)
                return

        uname = (data.get("username") or "").strip()
        dname = (data.get("display_name") or "").strip()
        pwd = data.get("password") or ""
        if not re.fullmatch(r"[A-Za-z0-9_.-]{2,32}", uname):
            self._send_json({"error": "工号格式不正确：需为 2~32 位字母或数字（如 EMP001）"}, 400)
            return
        if not re.fullmatch(r"[\u4e00-\u9fa5·]{2,12}", dname):
            self._send_json({"error": "真实姓名必须为 2~12 个中文汉字（如：张三）"}, 400)
            return
        if len(pwd) < 4:
            self._send_json({"error": "密码长度至少 4 位"}, 400)
            return
        conn = get_conn()
        exist = conn.execute("SELECT username FROM users WHERE LOWER(username)=LOWER(?)", (uname,)).fetchone()
        if exist:
            conn.close()
            self._send_json({"error": f"工号「{uname}」已注册，请直接登录"}, 400)
            return
        conn.execute(
            "INSERT INTO users(username, password_hash, role, display_name, is_active, created_at) VALUES(?, ?, ?, ?, 1, ?)",
            (uname, hash_pwd(pwd), role, dname, now_str()),
        )
        conn.commit()
        conn.close()
        sid = create_session(uname)
        user_info = {
            "username": uname,
            "role": role,
            "display_name": dname,
            "role_label": ROLE_LABELS[role],
        }
        self._send_json(
            {"ok": True, "user": user_info},
            extra_headers={"Set-Cookie": _session_cookie_header(sid)},
        )

    def _handle_logout(self) -> None:
        raw_cookie = self.headers.get("Cookie", "")
        c = cookies.SimpleCookie()
        c.load(raw_cookie)
        if "bomcheck_sid" in c:
            delete_session(c["bomcheck_sid"].value)
        self._send_json(
            {"ok": True},
            extra_headers={"Set-Cookie": "bomcheck_sid=; Path=/; Max-Age=0"},
        )

    def _handle_change_password(self) -> None:
        user = self._current_user()
        if not user:
            self._send_json({"error": "请先登录"}, 401)
            return
        data = self._read_json()
        old_pwd = data.get("old_password") or ""
        new_pwd = data.get("new_password") or ""
        if len(new_pwd) < 4:
            self._send_json({"error": "新密码长度至少 4 位"}, 400)
            return
        conn = get_conn()
        row = conn.execute("SELECT password_hash FROM users WHERE username=?", (user["username"],)).fetchone()
        if not row or row["password_hash"] != hash_pwd(old_pwd):
            conn.close()
            self._send_json({"error": "原密码错误"}, 400)
            return
        conn.execute("UPDATE users SET password_hash=? WHERE username=?", (hash_pwd(new_pwd), user["username"]))
        conn.commit()
        conn.close()
        self._send_json({"ok": True})

    def _handle_download_report(self, fname: str) -> None:
        """核心权限拦截：非管理员和对应项目经理本人一律禁止下载校核后的 BOM 报告。"""
        user = self._require_auth()
        if not user:
            return
        safe = _safe_filename(fname)
        role = user.get("role")
        if role == "pm":
            self._send_json({"error": "产品经理无权下载校核后的 BOM 报告（仅系统管理员与对应项目经理可下载）"}, 403)
            return
        if role == "admin":
            self._send_file(
                REPORT_DIR / safe,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                download_name=safe,
            )
            return
        if role == "proj_mgr":
            conn = get_conn()
            row = conn.execute(
                "SELECT created_by FROM check_history WHERE report_file=? ORDER BY id DESC LIMIT 1",
                (safe,),
            ).fetchone()
            conn.close()
            if not row or not _can_download_report(user, row["created_by"]):
                self._send_json({"error": "无权下载他人的 BOM 校核报告（仅系统管理员与对应项目经理本人可下载）"}, 403)
                return
            self._send_file(
                REPORT_DIR / safe,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                download_name=safe,
            )
            return
        self._send_json({"error": "无权下载 BOM 校核报告"}, 403)

    def _handle_list_users(self) -> None:
        conn = get_conn()
        rows = conn.execute(
            """SELECT u.username, u.role, u.display_name, u.is_active, u.created_at,
                      (SELECT COUNT(*) FROM check_history h WHERE h.created_by = u.username) AS check_count,
                      (SELECT COUNT(*) FROM agreements a WHERE a.created_by = u.username) AS agreement_count
               FROM users u
               ORDER BY CASE u.role WHEN 'admin' THEN 0 WHEN 'pm' THEN 1 ELSE 2 END, u.username"""
        ).fetchall()
        conn.close()
        items = []
        for r in rows:
            d = dict(r)
            d["is_active"] = bool(d["is_active"])
            d["role_label"] = ROLE_LABELS.get(d["role"], d["role"])
            items.append(d)
        cfg = get_settings()
        self._send_json({
            "items": items,
            "allow_proj_mgr_register": cfg.get("allow_proj_mgr_register", "1") == "1",
            "pm_register_code": cfg.get("pm_register_code", ""),
        })

    def _handle_create_users(self) -> None:
        """管理员新增单个或批量账号（支持多行 '工号,姓名[,初始密码]'）。"""
        data = self._read_json()
        default_role = (data.get("role") or "proj_mgr").strip()
        if default_role not in VALID_ROLES:
            self._send_json({"error": "角色不合法"}, 400)
            return
        default_pwd = (data.get("default_password") or "").strip()

        to_create: list[tuple[str, str, str, str]] = []
        batch_text = (data.get("batch_text") or "").strip()
        if batch_text:
            if len(default_pwd) < 4:
                self._send_json({"error": "批量建号请填写至少 4 位的统一初始密码"}, 400)
                return
            for line in batch_text.splitlines():
                s = line.strip()
                if not s:
                    continue
                parts = [p.strip() for p in re.split(r"[,，\t\s]+", s) if p.strip()]
                if len(parts) < 2:
                    self._send_json({"error": f"格式错误「{s}」：每行请按「工号,姓名」填写（可选第3列初始密码）"}, 400)
                    return
                uname, dname = parts[0], parts[1]
                pwd = parts[2] if len(parts) >= 3 else default_pwd
                to_create.append((uname, dname, default_role, pwd))
        else:
            uname = (data.get("username") or "").strip()
            dname = (data.get("display_name") or "").strip()
            pwd = data.get("password") or ""
            to_create.append((uname, dname, default_role, pwd))

        if not to_create:
            self._send_json({"error": "请填写要创建的账号信息"}, 400)
            return

        created: list[str] = []
        skipped: list[str] = []
        conn = get_conn()
        ts = now_str()
        for uname, dname, role, pwd in to_create:
            if not re.fullmatch(r"[A-Za-z0-9_.-]{2,32}", uname):
                conn.close()
                self._send_json({"error": f"工号「{uname}」不合法：需 2~32 位字母/数字"}, 400)
                return
            if not dname:
                conn.close()
                self._send_json({"error": f"工号「{uname}」缺少姓名"}, 400)
                return
            if len(pwd) < 4:
                conn.close()
                self._send_json({"error": f"工号「{uname}」密码至少 4 位"}, 400)
                return
            exist = conn.execute("SELECT username FROM users WHERE LOWER(username)=LOWER(?)", (uname,)).fetchone()
            if exist:
                if not batch_text:
                    conn.close()
                    self._send_json({"error": f"工号「{uname}」已存在"}, 400)
                    return
                skipped.append(uname)
                continue
            conn.execute(
                "INSERT INTO users(username, password_hash, role, display_name, is_active, created_at) VALUES(?, ?, ?, ?, 1, ?)",
                (uname, hash_pwd(pwd), role, dname, ts),
            )
            created.append(uname)
        conn.commit()
        conn.close()
        self._send_json({"ok": True, "created": created, "skipped": skipped})

    def _handle_update_user(self, username: str) -> None:
        cur_admin = self._current_user()
        data = self._read_json()
        conn = get_conn()
        row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if not row:
            conn.close()
            self._send_json({"error": "账号不存在"}, 404)
            return

        new_dname = (data.get("display_name") if data.get("display_name") is not None else row["display_name"]).strip()
        new_role = (data.get("role") if data.get("role") is not None else row["role"]).strip()
        new_active = int(bool(data["is_active"])) if "is_active" in data else int(row["is_active"])
        new_pwd = (data.get("password") or "").strip()

        if not new_dname:
            conn.close()
            self._send_json({"error": "姓名不能为空"}, 400)
            return
        if new_role not in VALID_ROLES:
            conn.close()
            self._send_json({"error": "角色不合法"}, 400)
            return
        if cur_admin and username == cur_admin["username"] and (not new_active or new_role != "admin"):
            conn.close()
            self._send_json({"error": "不能停用或降级当前正在登录的管理员账号"}, 400)
            return
        if new_pwd and len(new_pwd) < 4:
            conn.close()
            self._send_json({"error": "重置密码长度至少 4 位"}, 400)
            return

        if new_pwd:
            conn.execute(
                "UPDATE users SET display_name=?, role=?, is_active=?, password_hash=? WHERE username=?",
                (new_dname, new_role, new_active, hash_pwd(new_pwd), username),
            )
        else:
            conn.execute(
                "UPDATE users SET display_name=?, role=?, is_active=? WHERE username=?",
                (new_dname, new_role, new_active, username),
            )
        conn.commit()
        conn.close()
        if not new_active or new_pwd or new_role != row["role"]:
            delete_user_sessions(username)
        self._send_json({"ok": True})

    def _handle_delete_user(self, username: str) -> None:
        cur_admin = self._current_user()
        if username == "admin" or (cur_admin and username == cur_admin["username"]):
            self._send_json({"error": "不能删除系统默认管理员或当前登录账号"}, 400)
            return
        conn = get_conn()
        cur = conn.execute("DELETE FROM users WHERE username=?", (username,))
        conn.commit()
        conn.close()
        if cur.rowcount == 0:
            self._send_json({"error": "账号不存在"}, 404)
            return
        delete_user_sessions(username)
        self._send_json({"ok": True})

    def _handle_material_catalog_query(self, qs: dict[str, list[str]]) -> None:
        q = (qs.get("q", [""])[0] or "").strip()
        try:
            limit = max(1, min(200, int(qs.get("limit", ["30"])[0] or "30")))
        except ValueError:
            limit = 30
        cat = get_material_catalog()
        self._send_json({
            "stats": cat.stats(),
            "items": cat.search(q, limit=limit),
        })

    def _handle_material_catalog_import(self) -> None:
        """在线热更新物料主数据库（支持上传 Excel/CSV 文件或直接推送 JSON rows 数组，立即生效无需重启）。"""
        data = self._read_json()
        mode = (data.get("mode") or "merge").strip().lower()
        if mode not in ("merge", "replace"):
            mode = "merge"

        warnings: list[str] = []
        if isinstance(data.get("rows"), list) and data["rows"]:
            incoming_rows = data["rows"]
        else:
            fname = (data.get("filename") or "").strip()
            b64 = data.get("content_base64") or ""
            if not fname or not b64:
                self._send_json({"error": "请上传包含「编码、厂家、型号」的 Excel(.xlsx/.xlsm) 或 CSV 文件，或传入 rows 数组"}, 400)
                return
            raw_bytes = base64.b64decode(b64)
            incoming_rows, warnings = parse_catalog_upload(fname, raw_bytes)

        summary = update_material_catalog(incoming_rows, mode=mode)
        summary["ok"] = True
        summary["warnings"] = warnings
        self._send_json(summary)

    def _handle_bootstrap(self) -> None:
        user = self._current_user()
        is_pm = bool(user and user.get("role") == "pm")
        conn = get_conn()
        customers = [dict(r) for r in conn.execute("SELECT id, code, name FROM customers ORDER BY id").fetchall()]
        owned_ag_ids, owned_proj_ids = _pm_owned_scope(conn, user["username"]) if is_pm else (set(), set())

        agreements = []
        for r in conn.execute(
            "SELECT id, customer_id, agreement_key, name, agreement_type, version, is_active, source_file, scope_json, rules_json, notes, created_by, created_at FROM agreements WHERE is_active=1 ORDER BY customer_id, agreement_type, id DESC"
        ).fetchall():
            if is_pm and r["id"] not in owned_ag_ids:
                continue
            d = dict(r)
            d["scope"] = json.loads(d.pop("scope_json") or "[]")
            rules = json.loads(d.pop("rules_json") or "[]")
            d["rule_count"] = len(rules)
            agreements.append(d)

        projects = []
        for r in conn.execute("SELECT * FROM projects ORDER BY customer_id, id DESC").fetchall():
            if is_pm and r["id"] not in owned_proj_ids:
                continue
            d = dict(r)
            d["agreement_ids"] = json.loads(d.pop("agreement_ids_json") or "[]")
            ov_cnt = conn.execute("SELECT COUNT(*) FROM project_overrides WHERE project_id=?", (d["id"],)).fetchone()[0]
            d["override_count"] = ov_cnt
            projects.append(d)
        conn.close()

        # 已登录状态下自动续期 Cookie，确保真正永久在线
        extra_headers = None
        if user:
            raw_cookie = self.headers.get("Cookie", "")
            c_obj = cookies.SimpleCookie()
            c_obj.load(raw_cookie)
            if "bomcheck_sid" in c_obj:
                extra_headers = {"Set-Cookie": _session_cookie_header(c_obj["bomcheck_sid"].value)}

        cfg = get_settings()
        self._send_json(
            {
                "user": user,
                "customers": customers,
                "agreements": agreements,
                "projects": projects,
                "deepseek_configured": bool(cfg.get("deepseek_base_url")),
                "allow_proj_mgr_register": cfg.get("allow_proj_mgr_register", "1") == "1",
                "pm_register_enabled": bool((cfg.get("pm_register_code") or "").strip()),
            },
            extra_headers=extra_headers,
        )

    def _save_base64_upload(self, filename: str, content_b64: str) -> Path:
        raw = base64.b64decode(content_b64)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out = UPLOAD_DIR / f"{stamp}_{_safe_filename(filename)}"
        out.write_bytes(raw)
        return out

    def _handle_bom_preview(self) -> None:
        """上传 BOM 后立即极速识别客户、机型与推荐项目（< 0.3s）。"""
        data = self._read_json()
        fname = data.get("filename") or "bom.xlsx"
        b64 = data.get("content_base64") or ""
        if not b64:
            self._send_json({"error": "文件内容为空"}, 400)
            return

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf:
            tf.write(base64.b64decode(b64))
            tmp_path = Path(tf.name)
        try:
            doc = parse_bom(tmp_path, extra_codes=self._db_customer_codes())
        finally:
            tmp_path.unlink(missing_ok=True)

        f = doc.features
        conn = get_conn()
        matched_cust = None
        if f.get("customer_code"):
            row = conn.execute("SELECT id, code, name FROM customers WHERE code=?", (f["customer_code"],)).fetchone()
            if row:
                matched_cust = dict(row)

        recommended_project = None
        detected_machines: list[str] = []
        machine_reason = ""

        if matched_cust:
            ags = conn.execute(
                "SELECT id, scope_json FROM agreements WHERE customer_id=? AND is_active=1",
                (matched_cust["id"],),
            ).fetchall()
            all_scopes = []
            for a in ags:
                all_scopes.extend(json.loads(a["scope_json"] or "[]"))
            detected_machines, machine_reason = match_machine_codes(doc, all_scopes)

            projs = [dict(r) for r in conn.execute("SELECT * FROM projects WHERE customer_id=? ORDER BY id", (matched_cust["id"],)).fetchall()]
            # 优先精确匹配 machine_code 且非演示项目
            for p in projs:
                if p.get("machine_code") in detected_machines and "演示" not in p["name"]:
                    recommended_project = p["id"]
                    break
            if not recommended_project and projs:
                for p in projs:
                    if p.get("machine_code") in detected_machines:
                        recommended_project = p["id"]
                        break
        conn.close()

        self._send_json({
            "filename": fname,
            "root_part_no": doc.root_part_no,
            "root_desc": doc.root_desc,
            "root_model": doc.root_model,
            "total_rows": doc.total_rows,
            "features": f,
            "matched_customer": matched_cust,
            "detected_machines": detected_machines,
            "machine_reason": machine_reason,
            "recommended_project_id": recommended_project,
        })

    def _handle_bom_check(self) -> None:
        data = self._read_json()
        fname = data.get("filename") or "bom.xlsx"
        b64 = data.get("content_base64") or ""
        customer_id = int(data.get("customer_id") or 0)
        project_id = int(data.get("project_id") or 0)
        if not b64 or not customer_id or not project_id:
            self._send_json({"error": "请上传 BOM 并选择客户与项目"}, 400)
            return

        saved_bom = self._save_base64_upload(fname, b64)
        doc = parse_bom(saved_bom, extra_codes=self._db_customer_codes())

        conn = get_conn()
        cust = conn.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone()
        proj = conn.execute("SELECT * FROM projects WHERE id=? AND customer_id=?", (project_id, customer_id)).fetchone()
        if not cust or not proj:
            conn.close()
            self._send_json({"error": "客户或项目不存在，请确认匹配关系"}, 400)
            return

        ag_ids = json.loads(proj["agreement_ids_json"] or "[]")
        if ag_ids:
            qmarks = ",".join("?" for _ in ag_ids)
            ags = conn.execute(f"SELECT * FROM agreements WHERE id IN ({qmarks})", ag_ids).fetchall()
        else:
            ags = conn.execute(
                "SELECT * FROM agreements WHERE customer_id=? AND is_active=1", (customer_id,)
            ).fetchall()

        ovs_raw = conn.execute("SELECT * FROM project_overrides WHERE project_id=? ORDER BY id", (project_id,)).fetchall()
        project_overrides = []
        for ov in ovs_raw:
            project_overrides.append({
                "category": ov["category"],
                "allowed_models": json.loads(ov["allowed_models_json"] or "[]"),
                "allowed_brands": json.loads(ov["allowed_brands_json"] or "[]"),
                "conditional_brands": json.loads(ov["conditional_brands_json"] or "[]"),
                "source_note": ov["source_note"],
                "effective_date": ov["effective_date"],
                "notes": ov["notes"],
            })

        # 没有生效协议/白名单时：只有项目强制指定也可以校核，但必须明确告知"校核范围不完整"且不给可归档结论
        scope_warnings: list[str] = []
        if not ags:
            if not project_overrides:
                conn.close()
                self._send_json({
                    "error": f"客户「{cust['name']}」尚未发布生效的技术协议/白名单，项目「{proj['name']}」也没有项目强制指定，无法校核。"
                             f"请先到「协议与项目管理」给「{cust['name']}」发布技术协议或白名单。"
                }, 400)
                return
            scope_warnings.append(
                f"客户「{cust['name']}」尚未发布生效的技术协议/白名单：本次仅按项目「{proj['name']}」的 "
                f"{len(project_overrides)} 条项目强制指定校核，该客户协议/白名单里的器件本次不受控，结论仅供临时参考。"
            )

        all_scopes: list[dict[str, Any]] = []
        ag_rules_list = []
        for a in ags:
            all_scopes.extend(json.loads(a["scope_json"] or "[]"))
            tier = 2 if a["agreement_type"] == "protocol" else 1
            tlabel = "机型技术协议" if tier == 2 else "客户通用白名单"
            ag_rules_list.append((f"{a['name']}({a['version']})", tier, tlabel, json.loads(a["rules_json"] or "[]")))

        machine_codes, machine_reason = match_machine_codes(doc, all_scopes, explicit_machine=proj["machine_code"] or None)
        eff_rules = resolve_effective_rules(ag_rules_list, project_overrides, machine_codes)
        result = run_check(doc, eff_rules, machine_codes, machine_reason)
        result["bom_filename"] = fname
        result["customer_name"] = cust["name"]
        result["project_name"] = proj["name"]
        result["override_count"] = len(project_overrides)
        if scope_warnings:
            result["can_archive"] = False
            result["scope_warnings"] = scope_warnings
            result["archive_block_reason"] = "不可归档：本次校核范围不完整（该客户未发布技术协议/白名单，仅按项目强制指定校核）"

        # 影子模式（C1 阶段一）：协议中"仅参数"规则与 BOM 物料参数比对。
        # 只作参考展示，不参与归档判定——不改 counts、不影响 can_archive。
        param_rules: list[dict[str, Any]] = []
        for a in ags:
            for r in json.loads(a["rules_json"] or "[]"):
                if not isinstance(r, dict) or r.get("rule_type") != "param_only":
                    continue
                if not str(r.get("spec_params") or "").strip():
                    continue
                rr = dict(r)
                rr["_source_name"] = f"{a['name']}({a['version']})"
                param_rules.append(rr)
        if param_rules:
            try:
                result["param_check"] = build_param_check(doc, param_rules, machine_codes)
            except Exception as exc:  # 影子功能异常绝不影响正式校核结果
                result["param_check"] = {"summary": {}, "items": [], "error": str(exc)}

        # 生成标红 Excel 归档报告
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        report_name = f"校核标红_{Path(fname).stem}_{stamp}.xlsx"
        report_path = REPORT_DIR / _safe_filename(report_name)
        export_marked_excel(
            saved_bom,
            result,
            report_path,
            meta={"customer_name": cust["name"], "project_name": proj["name"]},
        )
        result["report_url"] = f"/api/reports/{urllib.parse.quote(report_path.name)}"

        # 写入历史台账（记录校核归属项目经理 + 本次实际命中的协议 ID，供产品经理按协议精准关联）
        user = self._current_user() or {}
        owner_uname = user.get("username") or ""
        owner_dname = user.get("display_name") or owner_uname
        matched_ag_ids = [int(a["id"]) for a in ags]
        result["created_by"] = owner_uname
        result["created_by_name"] = owner_dname
        result["can_download"] = _can_download_report(user, owner_uname)

        ts = now_str()
        cur = conn.execute(
            """INSERT INTO check_history
               (customer_id, project_id, bom_filename, root_part_no, root_model, machine_codes, can_archive, fail_count, cond_count, review_count, pass_count, result_json, report_file, matched_agreement_ids_json, created_by, created_by_name, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                customer_id, project_id, fname, doc.root_part_no, doc.root_model,
                ",".join(machine_codes), 1 if result["can_archive"] else 0,
                result["counts"]["FAIL_REMOVE"], result["counts"]["PASS_COND"],
                result["counts"]["REVIEW"], result["counts"]["PASS"],
                json.dumps(result, ensure_ascii=False), report_path.name,
                json.dumps(matched_ag_ids), owner_uname, owner_dname, ts,
            ),
        )
        result["history_id"] = cur.lastrowid
        conn.commit()
        conn.close()
        self._send_json(result)

    def _handle_history(self) -> None:
        user = self._current_user()
        role = (user or {}).get("role")
        conn = get_conn()
        owned_ag_ids, owned_proj_ids = _pm_owned_scope(conn, user["username"]) if role == "pm" else (set(), set())
        if role == "proj_mgr":
            # 项目经理完全隔离：仅可看到并下载本人的 BOM 校核历史与结论
            rows = conn.execute(
                """SELECT h.id, h.customer_id, h.project_id, h.bom_filename, h.root_part_no, h.root_model, h.machine_codes,
                          h.can_archive, h.fail_count, h.cond_count, h.review_count, h.pass_count,
                          h.report_file, h.matched_agreement_ids_json, h.created_by, h.created_by_name, h.created_at,
                          c.name AS customer_name, p.name AS project_name
                   FROM check_history h
                   LEFT JOIN customers c ON c.id = h.customer_id
                   LEFT JOIN projects p ON p.id = h.project_id
                   WHERE h.created_by = ?
                   ORDER BY h.id DESC LIMIT 100""",
                (user["username"],),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT h.id, h.customer_id, h.project_id, h.bom_filename, h.root_part_no, h.root_model, h.machine_codes,
                          h.can_archive, h.fail_count, h.cond_count, h.review_count, h.pass_count,
                          h.report_file, h.matched_agreement_ids_json, h.created_by, h.created_by_name, h.created_at,
                          c.name AS customer_name, p.name AS project_name
                   FROM check_history h
                   LEFT JOIN customers c ON c.id = h.customer_id
                   LEFT JOIN projects p ON p.id = h.project_id
                   ORDER BY h.id DESC LIMIT 100"""
            ).fetchall()
        conn.close()
        items = []
        for r in rows:
            if role == "pm" and not _history_matches_pm(r, owned_ag_ids, owned_proj_ids):
                continue
            d = dict(r)
            d.pop("matched_agreement_ids_json", None)
            owner = d.get("created_by") or ""
            can_dl = _can_download_report(user, owner)
            d["is_owner"] = bool(user and owner and owner == user.get("username"))
            d["can_download"] = can_dl
            d["report_url"] = f"/api/reports/{urllib.parse.quote(d['report_file'])}" if (can_dl and d.get("report_file")) else ""
            d.pop("report_file", None)
            items.append(d)
        self._send_json({"items": items})

    def _handle_history_detail(self, history_id: int) -> None:
        user = self._current_user()
        role = (user or {}).get("role")
        conn = get_conn()
        row = conn.execute(
            """SELECT h.*, c.name AS customer_name, p.name AS project_name
               FROM check_history h
               LEFT JOIN customers c ON c.id = h.customer_id
               LEFT JOIN projects p ON p.id = h.project_id
               WHERE h.id=?""",
            (history_id,),
        ).fetchone()
        owned_ag_ids, owned_proj_ids = _pm_owned_scope(conn, user["username"]) if role == "pm" else (set(), set())
        conn.close()
        if not row:
            self._send_json({"error": "校核记录不存在"}, 404)
            return
        owner = row["created_by"] or ""
        if role == "proj_mgr" and owner != user.get("username"):
            self._send_json({"error": "仅可查看本人的 BOM 校核记录与结论"}, 403)
            return
        if role == "pm" and not _history_matches_pm(row, owned_ag_ids, owned_proj_ids):
            self._send_json({"error": "仅可查看与您上传协议匹配校核过的记录"}, 403)
            return
        can_dl = _can_download_report(user, owner)
        res = json.loads(row["result_json"] or "{}")
        res["history_id"] = row["id"]
        res["created_at"] = row["created_at"]
        res["created_by"] = owner
        res["created_by_name"] = row["created_by_name"] or owner or "历史记录"
        res["is_owner"] = bool(user and owner and owner == user.get("username"))
        res["can_download"] = can_dl
        res["customer_name"] = res.get("customer_name") or row["customer_name"] or ""
        res["project_name"] = res.get("project_name") or row["project_name"] or ""
        res["report_url"] = f"/api/reports/{urllib.parse.quote(row['report_file'])}" if (can_dl and row["report_file"]) else ""
        self._send_json(res)

    def _handle_extract_document(self) -> None:
        """产品经理上传 PDF/Word/Excel 或粘贴邮件文本 -> 调公司内网 DeepSeek API 结构化抽取（或离线解析标准 Excel）。"""
        data = self._read_json()
        mode = data.get("mode") or "agreement"   # 'agreement' | 'override'
        raw_text = (data.get("text") or "").strip()
        fname = data.get("filename") or ""
        b64 = data.get("content_base64") or ""

        saved_path = None
        doc_stats: dict[str, Any] = {}
        if b64 and fname:
            saved_path = self._save_base64_upload(fname, b64)
            # 若上传的是 JSON 直接返回
            if saved_path.suffix.lower() == ".json":
                obj = json.loads(saved_path.read_text(encoding="utf-8"))
                self._send_json({"source": "json", "extracted": obj, "stats": {"file": fname}})
                return
            raw_text, doc_stats = extract_document_text(saved_path)

        if not raw_text:
            self._send_json({"error": "未读取到任何文本内容（若为扫描版 PDF 请先 OCR 或提供 Word/Excel）"}, 400)
            return

        cfg = get_settings()
        if cfg.get("deepseek_base_url"):
            extracted = extract_rules_with_deepseek(raw_text, cfg, mode=mode)
            self._send_json({"source": "deepseek_api", "extracted": extracted, "stats": doc_stats})
            return

        # 未配置 DeepSeek API 时，若为 Excel 尝试离线表结构解析
        if saved_path and saved_path.suffix.lower() in (".xlsx", ".xlsm") and mode == "agreement":
            rules = parse_structured_excel_offline(saved_path)
            if rules:
                self._send_json({
                    "source": "excel_offline",
                    "extracted": {"agreement_name": Path(fname).stem, "version": "v1", "scope": [], "rules": rules},
                    "stats": doc_stats,
                })
                return

        self._send_json({
            "error": "尚未配置公司内网 DeepSeek API 地址，请先在「AI 接口设置」中填入公司 DeepSeek 地址与 Key，即可一键解析 PDF/Word/Excel/邮件正文。"
        }, 400)

    def _handle_list_agreements(self, qs: dict[str, list[str]]) -> None:
        user = self._current_user()
        is_pm = bool(user and user.get("role") == "pm")
        cid = qs.get("customer_id", [None])[0]
        conn = get_conn()
        if cid:
            if is_pm:
                rows = conn.execute(
                    """SELECT a.*, c.name AS customer_name FROM agreements a
                       JOIN customers c ON c.id = a.customer_id
                       WHERE a.customer_id=? AND a.created_by=? ORDER BY a.is_active DESC, a.id DESC""",
                    (int(cid), user["username"]),
                ).fetchall()
            else:
                rows = conn.execute(
                    """SELECT a.*, c.name AS customer_name FROM agreements a
                       JOIN customers c ON c.id = a.customer_id
                       WHERE a.customer_id=? ORDER BY a.is_active DESC, a.id DESC""",
                    (int(cid),),
                ).fetchall()
        else:
            if is_pm:
                rows = conn.execute(
                    """SELECT a.*, c.name AS customer_name FROM agreements a
                       JOIN customers c ON c.id = a.customer_id
                       WHERE a.created_by=?
                       ORDER BY a.customer_id, a.is_active DESC, a.id DESC""",
                    (user["username"],),
                ).fetchall()
            else:
                rows = conn.execute(
                    """SELECT a.*, c.name AS customer_name FROM agreements a
                       JOIN customers c ON c.id = a.customer_id
                       ORDER BY a.customer_id, a.is_active DESC, a.id DESC"""
                ).fetchall()

        # 关联项目与匹配校核过的记录：产品经理仅展示与自己上传的协议匹配校核过的 BOM 结果（且不可下载）
        proj_rows = conn.execute("SELECT id, customer_id, name, machine_code, agreement_ids_json, created_by FROM projects").fetchall()
        hist_rows = conn.execute(
            """SELECT h.id, h.customer_id, h.project_id, h.bom_filename, h.can_archive,
                      h.fail_count, h.cond_count, h.review_count, h.pass_count, h.report_file,
                      h.matched_agreement_ids_json, h.created_by, h.created_by_name, h.created_at,
                      p.name AS project_name
               FROM check_history h
               LEFT JOIN projects p ON p.id = h.project_id
               ORDER BY h.id DESC LIMIT 300"""
        ).fetchall()
        conn.close()

        # 同 (customer_id, agreement_key) 下的全部版本 ID 集合（产品经理仅含自己上传的版本）
        key_ag_ids: dict[tuple[int, str], set[int]] = {}
        for r in rows:
            key_ag_ids.setdefault((r["customer_id"], r["agreement_key"]), set()).add(r["id"])

        proj_by_ag: dict[int, list[dict[str, Any]]] = {}
        default_projs_by_cust: dict[int, list[dict[str, Any]]] = {}
        for p in proj_rows:
            aids = _parse_int_list(p["agreement_ids_json"])
            pinfo = {"id": p["id"], "name": p["name"], "machine_code": p["machine_code"] or "", "customer_id": p["customer_id"]}
            if aids:
                for aid in aids:
                    proj_by_ag.setdefault(aid, []).append(pinfo)
            else:
                default_projs_by_cust.setdefault(p["customer_id"], []).append(pinfo)

        # 按「实际命中的协议 ID」和「历史项目」建索引
        hist_by_ag: dict[int, list[dict[str, Any]]] = {}
        legacy_hist_by_proj: dict[int, list[dict[str, Any]]] = {}
        for h in hist_rows:
            owner = h["created_by"] or ""
            can_dl = _can_download_report(user, owner)
            hobj = {
                "id": h["id"],
                "project_id": h["project_id"],
                "project_name": h["project_name"] or "",
                "bom_filename": h["bom_filename"],
                "can_archive": bool(h["can_archive"]),
                "fail_count": h["fail_count"],
                "cond_count": h["cond_count"],
                "review_count": h["review_count"],
                "pass_count": h["pass_count"],
                "created_by": owner,
                "created_by_name": h["created_by_name"] or owner or "历史记录",
                "can_download": can_dl,
                "created_at": h["created_at"],
                "report_url": f"/api/reports/{urllib.parse.quote(h['report_file'])}" if (can_dl and h["report_file"]) else "",
            }
            matched_ids = _parse_int_list(h["matched_agreement_ids_json"])
            if matched_ids:
                for mid in matched_ids:
                    hist_by_ag.setdefault(mid, []).append(hobj)
            elif h["project_id"] is not None:
                legacy_hist_by_proj.setdefault(h["project_id"], []).append(hobj)

        out = []
        for r in rows:
            d = dict(r)
            d["scope"] = json.loads(d.pop("scope_json") or "[]")
            d["rules"] = json.loads(d.pop("rules_json") or "[]")
            same_key_ids = key_ag_ids.get((d["customer_id"], d["agreement_key"]), {d["id"]})
            d["version_count"] = len(same_key_ids)
            d["is_latest"] = bool(d["is_active"])

            # 收集绑定到本协议（或同标识历史版本）的项目
            bound_map: dict[int, dict[str, Any]] = {}
            for aid in same_key_ids:
                for pi in proj_by_ag.get(aid, []):
                    bound_map[pi["id"]] = pi
            if not bound_map and not is_pm:
                for pi in default_projs_by_cust.get(d["customer_id"], []):
                    bound_map[pi["id"]] = pi
            d["bound_projects"] = list(bound_map.values())

            # 精准汇总与本协议（及同标识历史版本）匹配校核过的记录
            check_map: dict[int, dict[str, Any]] = {}
            for aid in same_key_ids:
                for ho in hist_by_ag.get(aid, []):
                    check_map[ho["id"]] = ho
            for pid in bound_map.keys():
                for ho in legacy_hist_by_proj.get(pid, []):
                    check_map[ho["id"]] = ho
            checks = sorted(check_map.values(), key=lambda x: x["id"], reverse=True)
            d["recent_checks"] = checks[:8]
            d["latest_check"] = checks[0] if checks else None
            out.append(d)
        self._send_json({"items": out})

    def _handle_create_customer(self) -> None:
        data = self._read_json()
        name = (data.get("name") or "").strip()
        code = (data.get("code") or "").strip().upper()
        if not name or not code:
            self._send_json({"error": "请填写客户名称和客户代码（如 客户C / CC）"}, 400)
            return
        if not re.fullmatch(r"[A-Z0-9]{2,8}", code):
            self._send_json({"error": "客户代码应为 2~8 位大写字母或数字（如 CA、CB）"}, 400)
            return
        conn = get_conn()
        exist = conn.execute("SELECT id FROM customers WHERE code=? OR name=?", (code, name)).fetchone()
        if exist:
            conn.close()
            self._send_json({"error": f"客户名称或代码「{name}/{code}」已存在"}, 400)
            return
        cur = conn.execute(
            "INSERT INTO customers(code, name, created_at) VALUES(?, ?, ?)",
            (code, name, now_str()),
        )
        cid = cur.lastrowid
        conn.commit()
        conn.close()
        self._send_json({"ok": True, "customer": {"id": cid, "code": code, "name": name}})

    def _handle_update_customer(self, customer_id: int) -> None:
        data = self._read_json()
        name = (data.get("name") or "").strip()
        code = (data.get("code") or "").strip().upper()
        if not name or not code:
            self._send_json({"error": "请填写客户名称和客户代码（如 客户C / CC）"}, 400)
            return
        if not re.fullmatch(r"[A-Z0-9]{2,8}", code):
            self._send_json({"error": "客户代码应为 2~8 位大写字母或数字（如 CA、CB）"}, 400)
            return
        conn = get_conn()
        cur_row = conn.execute("SELECT id FROM customers WHERE id=?", (customer_id,)).fetchone()
        if not cur_row:
            conn.close()
            self._send_json({"error": "客户不存在"}, 404)
            return
        dup = conn.execute(
            "SELECT id FROM customers WHERE (code=? OR name=?) AND id<>?",
            (code, name, customer_id),
        ).fetchone()
        if dup:
            conn.close()
            self._send_json({"error": f"客户名称或代码「{name}/{code}」已被其他客户占用"}, 400)
            return
        conn.execute("UPDATE customers SET name=?, code=? WHERE id=?", (name, code, customer_id))
        conn.commit()
        conn.close()
        self._send_json({"ok": True, "customer": {"id": customer_id, "code": code, "name": name}})

    def _handle_delete_customer(self, customer_id: int) -> None:
        conn = get_conn()
        cur_row = conn.execute("SELECT id, name FROM customers WHERE id=?", (customer_id,)).fetchone()
        if not cur_row:
            conn.close()
            self._send_json({"error": "客户不存在"}, 404)
            return
        proj_cnt = conn.execute("SELECT COUNT(*) FROM projects WHERE customer_id=?", (customer_id,)).fetchone()[0]
        agr_cnt = conn.execute("SELECT COUNT(*) FROM agreements WHERE customer_id=?", (customer_id,)).fetchone()[0]
        if proj_cnt > 0 or agr_cnt > 0:
            conn.close()
            self._send_json(
                {"error": f"客户「{cur_row['name']}」下仍有 {proj_cnt} 个项目、{agr_cnt} 份协议，请先删除或移出关联项目与协议后再删除客户"},
                400,
            )
            return
        conn.execute("UPDATE check_history SET customer_id=NULL WHERE customer_id=?", (customer_id,))
        conn.execute("DELETE FROM customers WHERE id=?", (customer_id,))
        conn.commit()
        conn.close()
        self._send_json({"ok": True})

    def _handle_upload_publish(self) -> None:
        """产品经理绑定文件+归属信息后，点击「解析并发布」一步完成抽取与入库生效。"""
        user = self._current_user() or {"username": "pm"}
        data = self._read_json()
        customer_id = int(data.get("customer_id") or 0)
        doc_type = (data.get("doc_type") or "protocol").strip()   # 'protocol' | 'whitelist' | 'override'
        project_name = (data.get("project_name") or "").strip()
        version = (data.get("version") or "v1").strip()
        ag_key_in = (data.get("agreement_key") or "").strip()
        note = (data.get("note") or "").strip()
        paste_text = (data.get("text") or "").strip()
        fname = (data.get("filename") or "").strip()
        b64 = data.get("content_base64") or ""

        if not customer_id or not version:
            self._send_json({"error": "请先选择客户并填写版本号"}, 400)
            return
        if not project_name:
            self._send_json({"error": "请填写归属项目（强制指定与协议均必须绑定归属项目）"}, 400)
            return
        if not b64 and not paste_text:
            self._send_json({"error": "请先拖入协议文件或粘贴邮件正文"}, 400)
            return

        saved_path = None
        raw_text = paste_text
        if b64 and fname:
            saved_path = self._save_base64_upload(fname, b64)
            if saved_path.suffix.lower() == ".json":
                extracted = json.loads(saved_path.read_text(encoding="utf-8"))
                source_mode = "json"
            else:
                raw_text, _ = extract_document_text(saved_path)
                if paste_text:
                    raw_text = paste_text + "\n\n" + raw_text
                extracted = None
                source_mode = ""
        else:
            extracted = None
            source_mode = ""

        if extracted is None:
            cfg = get_settings()
            if cfg.get("deepseek_base_url"):
                mode = "override" if doc_type == "override" else "agreement"
                extracted = extract_rules_with_deepseek(raw_text, cfg, mode=mode)
                source_mode = "deepseek_api"
            elif saved_path and saved_path.suffix.lower() in (".xlsx", ".xlsm") and doc_type != "override":
                rules = parse_structured_excel_offline(saved_path)
                if not rules:
                    self._send_json({"error": "未在 Excel 中识别到标准器件清单列，请在管理员端配置 DeepSeek API 后重试"}, 400)
                    return
                extracted = {"agreement_name": Path(fname).stem, "version": version, "scope": [], "rules": rules}
                source_mode = "excel_offline"
            else:
                self._send_json({"error": "管理员尚未配置公司内网 DeepSeek API（URL/密钥/模型名称），无法自动解析 PDF/Word/邮件"}, 400)
                return

        conn = get_conn()
        ts = now_str()

        if doc_type == "override":
            if not project_name:
                conn.close()
                self._send_json({"error": "项目强制指定必须填写归属项目名称"}, 400)
                return
            proj = conn.execute("SELECT id FROM projects WHERE customer_id=? AND name=?", (customer_id, project_name)).fetchone()
            if not proj:
                cur = conn.execute(
                    "INSERT INTO projects(customer_id, name, machine_code, agreement_ids_json, notes, created_by, created_at) VALUES(?, ?, '', '[]', ?, ?, ?)",
                    (customer_id, project_name, note, user["username"], ts),
                )
                pid = cur.lastrowid
            else:
                pid = proj["id"]
            ovs = extracted.get("overrides") or extracted.get("items") or []
            for it in ovs:
                cat = (it.get("category") or "").strip()
                if not cat:
                    continue
                conn.execute(
                    """INSERT INTO project_overrides
                       (project_id, category, allowed_models_json, allowed_brands_json, conditional_brands_json, source_note, effective_date, notes, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        pid, cat,
                        json.dumps(it.get("allowed_models") or [], ensure_ascii=False),
                        json.dumps(it.get("allowed_brands") or [], ensure_ascii=False),
                        json.dumps(it.get("conditional_brands") or [], ensure_ascii=False),
                        it.get("source_note") or note or fname or f"版本 {version}",
                        datetime.now().strftime("%Y-%m-%d"),
                        it.get("notes") or "",
                        ts,
                    ),
                )
            conn.commit()
            conn.close()
            self._send_json({
                "ok": True,
                "mode": source_mode,
                "doc_type": "override",
                "count": len(ovs),
                "project_id": pid,
                "customer_id": customer_id,
                "overrides": ovs,
            })
            return

        # 协议或白名单入库发布（同 agreement_key 旧版自动失效，不影响其他平台协议）
        ag_name = (extracted.get("agreement_name") or (Path(fname).stem if fname else project_name) or "未命名协议").strip()
        ag_key = ag_key_in or re.sub(r"\s+", "_", ag_name)[:40]
        rules = extracted.get("rules") or []
        scope = extracted.get("scope") or []
        if not rules:
            conn.close()
            self._send_json({"error": "未能从文件中提取到有效器件规则，请确认文档是否含文字层或器件清单"}, 400)
            return

        if user.get("role") == "pm":
            conn.execute(
                "UPDATE agreements SET is_active=0 WHERE customer_id=? AND agreement_key=? AND created_by=?",
                (customer_id, ag_key, user["username"]),
            )
        else:
            conn.execute("UPDATE agreements SET is_active=0 WHERE customer_id=? AND agreement_key=?", (customer_id, ag_key))
        cur = conn.execute(
            """INSERT INTO agreements
               (customer_id, agreement_key, name, agreement_type, version, is_active, source_file, scope_json, rules_json, notes, created_by, created_at)
               VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)""",
            (
                customer_id, ag_key, ag_name, doc_type, version, fname,
                json.dumps(scope, ensure_ascii=False),
                json.dumps(rules, ensure_ascii=False),
                note, user["username"], ts,
            ),
        )
        new_ag_id = cur.lastrowid

        # 若填写了归属项目，自动建项目并绑定该协议
        bound_pid = None
        if project_name:
            proj = conn.execute("SELECT id, agreement_ids_json FROM projects WHERE customer_id=? AND name=?", (customer_id, project_name)).fetchone()
            if not proj:
                pcur = conn.execute(
                    "INSERT INTO projects(customer_id, name, machine_code, agreement_ids_json, notes, created_by, created_at) VALUES(?, ?, '', ?, ?, ?, ?)",
                    (customer_id, project_name, json.dumps([new_ag_id]), note, user["username"], ts),
                )
                bound_pid = pcur.lastrowid
            else:
                bound_pid = proj["id"]
                ids = json.loads(proj["agreement_ids_json"] or "[]")
                if new_ag_id not in ids:
                    ids.append(new_ag_id)
                conn.execute("UPDATE projects SET agreement_ids_json=? WHERE id=?", (json.dumps(ids), proj["id"]))

        conn.commit()
        conn.close()
        self._send_json({
            "ok": True,
            "mode": source_mode,
            "doc_type": doc_type,
            "agreement_id": new_ag_id,
            "agreement_name": ag_name,
            "version": version,
            "customer_id": customer_id,
            "project_id": bound_pid,
            "rule_count": len(rules),
            "param_only_count": sum(1 for r in rules if isinstance(r, dict) and r.get("rule_type") == "param_only"),
            "rules": rules,
        })

    def _handle_project_effective_rules(self, project_id: int) -> None:
        """返回某项目当前生效的全部规则（供主页直接展示及二次校对）。"""
        conn = get_conn()
        proj = conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        if not proj:
            conn.close()
            self._send_json({"error": "项目不存在"}, 404)
            return
        cust = conn.execute("SELECT id, code, name FROM customers WHERE id=?", (proj["customer_id"],)).fetchone()
        ag_ids = json.loads(proj["agreement_ids_json"] or "[]")
        if ag_ids:
            qmarks = ",".join("?" for _ in ag_ids)
            ags = conn.execute(f"SELECT * FROM agreements WHERE id IN ({qmarks}) ORDER BY agreement_type, id DESC", ag_ids).fetchall()
        else:
            ags = conn.execute(
                "SELECT * FROM agreements WHERE customer_id=? AND is_active=1 ORDER BY agreement_type, id DESC",
                (proj["customer_id"],),
            ).fetchall()

        ag_rules_list = []
        bound_agreements = []
        for a in ags:
            tier = 2 if a["agreement_type"] == "protocol" else 1
            tlabel = "机型技术协议" if tier == 2 else "客户通用白名单"
            rules = json.loads(a["rules_json"] or "[]")
            ag_rules_list.append((f"{a['name']}({a['version']})", tier, tlabel, rules))
            bound_agreements.append({
                "id": a["id"],
                "name": a["name"],
                "version": a["version"],
                "agreement_type": a["agreement_type"],
                "rule_count": len(rules),
                "rules": rules,
            })

        ovs_raw = conn.execute("SELECT * FROM project_overrides WHERE project_id=? ORDER BY id", (project_id,)).fetchall()
        project_overrides = []
        for ov in ovs_raw:
            project_overrides.append({
                "id": ov["id"],
                "category": ov["category"],
                "allowed_models": json.loads(ov["allowed_models_json"] or "[]"),
                "allowed_brands": json.loads(ov["allowed_brands_json"] or "[]"),
                "conditional_brands": json.loads(ov["conditional_brands_json"] or "[]"),
                "source_note": ov["source_note"],
                "effective_date": ov["effective_date"],
                "notes": ov["notes"],
            })
        conn.close()

        machine_codes = [proj["machine_code"]] if proj["machine_code"] else []
        eff_rules = resolve_effective_rules(ag_rules_list, project_overrides, machine_codes)
        self._send_json({
            "project": {
                "id": proj["id"],
                "name": proj["name"],
                "machine_code": proj["machine_code"] or "",
                "customer_id": proj["customer_id"],
                "customer_name": cust["name"] if cust else "",
            },
            "agreements": bound_agreements,
            "overrides": project_overrides,
            "effective_rules": [r.__dict__ for r in eff_rules],
        })

    def _handle_update_agreement_rules(self, agreement_id: int) -> None:
        """产品经理/管理员在线二次校对并保存协议规则明细。"""
        data = self._read_json()
        raw_rules = data.get("rules")
        if not isinstance(raw_rules, list):
            self._send_json({"error": "规则列表格式错误"}, 400)
            return
        cleaned: list[dict[str, Any]] = []
        for r in raw_rules:
            if not isinstance(r, dict):
                continue
            cat = canonical_category(str(r.get("category") or "").strip())
            if not cat:
                continue
            def _to_brand_list(val: Any) -> list[str]:
                if isinstance(val, list):
                    return [str(x).strip() for x in val if str(x).strip()]
                if isinstance(val, str):
                    return [x.strip() for x in re.split(r"[,，;；、/\n]+", val) if x.strip()]
                return []

            def _to_model_list(val: Any) -> list[str]:
                """拆分允许型号时保留型号内部的无空格斜杠（如 NDW3-4000HU/25/3/KM2、3000/0.5）。"""
                if isinstance(val, list):
                    return [str(x).strip() for x in val if str(x).strip()]
                if isinstance(val, str):
                    return [x.strip() for x in re.split(r"(?:\s+/\s+|[;；、\n]+)", val) if x.strip()]
                return []

            models = _to_model_list(r.get("allowed_models"))
            brands = _to_brand_list(r.get("allowed_brands"))
            conds = _to_brand_list(r.get("conditional_brands"))
            applies = _to_brand_list(r.get("applies_models"))
            spec_params = str(r.get("spec_params") or "").strip()
            qty = str(r.get("qty") or "").strip()
            rule_type = str(r.get("rule_type") or "").strip().lower()
            if models or brands or conds:
                rule_type = "brand_model"      # 有品牌/型号即为正式判定规则
            elif spec_params or qty:
                rule_type = "param_only"       # 仅电气参数，不参与 BOM 型号判定
            else:
                continue
            cleaned.append({
                "category": cat,
                "rule_type": rule_type,
                "applies_models": applies,
                "allowed_models": models,
                "allowed_brands": brands,
                "conditional_brands": conds,
                "spec_params": spec_params,
                "qty": qty,
                "source_clause": str(r.get("source_clause") or "").strip(),
                "notes": str(r.get("notes") or "").strip(),
            })
        if not cleaned:
            self._send_json({"error": "请至少保留 1 条有效规则"}, 400)
            return
        conn = get_conn()
        exist = conn.execute("SELECT id, created_by FROM agreements WHERE id=?", (agreement_id,)).fetchone()
        if not exist:
            conn.close()
            self._send_json({"error": "协议不存在"}, 404)
            return
        user = self._current_user()
        if user and user.get("role") == "pm" and (exist["created_by"] or "") != user.get("username"):
            conn.close()
            self._send_json({"error": "仅可编辑您本人上传的协议规则"}, 403)
            return
        conn.execute("UPDATE agreements SET rules_json=? WHERE id=?", (json.dumps(cleaned, ensure_ascii=False), agreement_id))
        conn.commit()
        conn.close()
        self._send_json({
            "ok": True,
            "id": agreement_id,
            "rule_count": len(cleaned),
            "param_only_count": sum(1 for r in cleaned if r.get("rule_type") == "param_only"),
            "rules": cleaned,
        })

    def _handle_create_agreement(self) -> None:
        user = self._current_user() or {"username": "pm"}
        data = self._read_json()
        customer_id = int(data.get("customer_id") or 0)
        name = (data.get("name") or "").strip()
        ag_key = (data.get("agreement_key") or "").strip() or re.sub(r"\s+", "_", name)[:40]
        ag_type = data.get("agreement_type") or "protocol"
        version = (data.get("version") or "v1").strip()
        scope = data.get("scope") or []
        rules = data.get("rules") or []
        source_file = data.get("source_file") or ""
        notes = data.get("notes") or ""

        if not customer_id or not name or not rules:
            self._send_json({"error": "请填写客户、协议名称且至少包含 1 条规则"}, 400)
            return

        conn = get_conn()
        # 仅把同一 customer_id + 同一 agreement_key 的旧版设为失效，不影响该客户其他平台的协议！
        if user.get("role") == "pm":
            conn.execute(
                "UPDATE agreements SET is_active=0 WHERE customer_id=? AND agreement_key=? AND created_by=?",
                (customer_id, ag_key, user["username"]),
            )
        else:
            conn.execute(
                "UPDATE agreements SET is_active=0 WHERE customer_id=? AND agreement_key=?",
                (customer_id, ag_key),
            )
        cur = conn.execute(
            """INSERT INTO agreements
               (customer_id, agreement_key, name, agreement_type, version, is_active, source_file, scope_json, rules_json, notes, created_by, created_at)
               VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)""",
            (
                customer_id, ag_key, name, ag_type, version, source_file,
                json.dumps(scope, ensure_ascii=False),
                json.dumps(rules, ensure_ascii=False),
                notes, user["username"], now_str(),
            ),
        )
        new_id = cur.lastrowid
        conn.commit()
        conn.close()
        self._send_json({"ok": True, "id": new_id})

    def _handle_create_project(self) -> None:
        user = self._current_user() or {}
        data = self._read_json()
        customer_id = int(data.get("customer_id") or 0)
        name = (data.get("name") or "").strip()
        machine_code = (data.get("machine_code") or "").strip()
        agreement_ids = [int(x) for x in (data.get("agreement_ids") or [])]
        notes = (data.get("notes") or "").strip()
        if not customer_id or not name:
            self._send_json({"error": "请填写客户与项目名称"}, 400)
            return

        conn = get_conn()
        conn.execute(
            """INSERT INTO projects(customer_id, name, machine_code, agreement_ids_json, notes, created_by, created_at)
               VALUES(?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(customer_id, name) DO UPDATE SET
                 machine_code=excluded.machine_code,
                 agreement_ids_json=excluded.agreement_ids_json,
                 notes=excluded.notes""",
            (customer_id, name, machine_code, json.dumps(agreement_ids), notes, user.get("username") or "", now_str()),
        )
        row = conn.execute("SELECT id FROM projects WHERE customer_id=? AND name=?", (customer_id, name)).fetchone()
        conn.commit()
        conn.close()
        self._send_json({"ok": True, "id": row["id"]})

    def _handle_update_project(self, project_id: int) -> None:
        data = self._read_json()
        customer_id = int(data.get("customer_id") or 0)
        name = (data.get("name") or "").strip()
        machine_code = (data.get("machine_code") or "").strip()
        agreement_ids = [int(x) for x in (data.get("agreement_ids") or [])]
        notes = (data.get("notes") or "").strip()
        if not customer_id or not name:
            self._send_json({"error": "请填写所属客户与项目名称"}, 400)
            return
        conn = get_conn()
        exist = conn.execute("SELECT id FROM projects WHERE id=?", (project_id,)).fetchone()
        if not exist:
            conn.close()
            self._send_json({"error": "项目不存在"}, 404)
            return
        user = self._current_user()
        if user and user.get("role") == "pm":
            _, owned_pids = _pm_owned_scope(conn, user["username"])
            if project_id not in owned_pids:
                conn.close()
                self._send_json({"error": "仅可编辑您本人创建的或绑定本人协议的项目"}, 403)
                return
        dup = conn.execute(
            "SELECT id FROM projects WHERE customer_id=? AND name=? AND id<>?",
            (customer_id, name, project_id),
        ).fetchone()
        if dup:
            conn.close()
            self._send_json({"error": f"该客户下已存在同名项目「{name}」"}, 400)
            return
        conn.execute(
            """UPDATE projects
               SET customer_id=?, name=?, machine_code=?, agreement_ids_json=?, notes=?
               WHERE id=?""",
            (customer_id, name, machine_code, json.dumps(agreement_ids), notes, project_id),
        )
        conn.commit()
        conn.close()
        self._send_json({"ok": True, "id": project_id})

    def _handle_delete_project(self, project_id: int) -> None:
        conn = get_conn()
        exist = conn.execute("SELECT id FROM projects WHERE id=?", (project_id,)).fetchone()
        if not exist:
            conn.close()
            self._send_json({"error": "项目不存在"}, 404)
            return
        user = self._current_user()
        if user and user.get("role") == "pm":
            _, owned_pids = _pm_owned_scope(conn, user["username"])
            if project_id not in owned_pids:
                conn.close()
                self._send_json({"error": "仅可删除您本人创建的或绑定本人协议的项目"}, 403)
                return
        conn.execute("UPDATE check_history SET project_id=NULL WHERE project_id=?", (project_id,))
        conn.execute("DELETE FROM project_overrides WHERE project_id=?", (project_id,))
        conn.execute("DELETE FROM projects WHERE id=?", (project_id,))
        conn.commit()
        conn.close()
        self._send_json({"ok": True})

    def _handle_delete_agreement(self, agreement_id: int) -> None:
        conn = get_conn()
        exist = conn.execute("SELECT id, created_by FROM agreements WHERE id=?", (agreement_id,)).fetchone()
        if not exist:
            conn.close()
            self._send_json({"error": "协议不存在"}, 404)
            return
        user = self._current_user()
        if user and user.get("role") == "pm" and (exist["created_by"] or "") != user.get("username"):
            conn.close()
            self._send_json({"error": "仅可删除您本人上传的协议"}, 403)
            return
        # 从绑定了该协议的项目中移除该 ID
        for p in conn.execute("SELECT id, agreement_ids_json FROM projects").fetchall():
            ids = json.loads(p["agreement_ids_json"] or "[]")
            if agreement_id in ids:
                ids = [x for x in ids if x != agreement_id]
                conn.execute("UPDATE projects SET agreement_ids_json=? WHERE id=?", (json.dumps(ids), p["id"]))
        conn.execute("DELETE FROM agreements WHERE id=?", (agreement_id,))
        conn.commit()
        conn.close()
        self._send_json({"ok": True})

    def _handle_list_overrides(self, project_id: int) -> None:
        user = self._current_user()
        conn = get_conn()
        if user and user.get("role") == "pm":
            _, owned_pids = _pm_owned_scope(conn, user["username"])
            if project_id not in owned_pids:
                conn.close()
                self._send_json({"error": "仅可查看您本人协议关联的项目强制指定"}, 403)
                return
        rows = conn.execute("SELECT * FROM project_overrides WHERE project_id=? ORDER BY id DESC", (project_id,)).fetchall()
        conn.close()
        items = []
        for r in rows:
            d = dict(r)
            d["allowed_models"] = json.loads(d.pop("allowed_models_json") or "[]")
            d["allowed_brands"] = json.loads(d.pop("allowed_brands_json") or "[]")
            d["conditional_brands"] = json.loads(d.pop("conditional_brands_json") or "[]")
            items.append(d)
        self._send_json({"items": items})

    def _handle_add_override(self, project_id: int) -> None:
        data = self._read_json()
        items = data.get("items") if isinstance(data.get("items"), list) else [data]
        conn = get_conn()
        proj = conn.execute("SELECT id FROM projects WHERE id=?", (project_id,)).fetchone()
        if not proj:
            conn.close()
            self._send_json({"error": "项目不存在"}, 404)
            return
        user = self._current_user()
        if user and user.get("role") == "pm":
            _, owned_pids = _pm_owned_scope(conn, user["username"])
            if project_id not in owned_pids:
                conn.close()
                self._send_json({"error": "仅可管理您本人协议关联的项目强制指定"}, 403)
                return
        ts = now_str()
        for it in items:
            cat = (it.get("category") or "").strip()
            if not cat:
                continue
            conn.execute(
                """INSERT INTO project_overrides
                   (project_id, category, allowed_models_json, allowed_brands_json, conditional_brands_json, source_note, effective_date, notes, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    project_id,
                    cat,
                    json.dumps(it.get("allowed_models") or [], ensure_ascii=False),
                    json.dumps(it.get("allowed_brands") or [], ensure_ascii=False),
                    json.dumps(it.get("conditional_brands") or [], ensure_ascii=False),
                    (it.get("source_note") or "项目强制指定").strip(),
                    (it.get("effective_date") or datetime.now().strftime("%Y-%m-%d")).strip(),
                    (it.get("notes") or "").strip(),
                    ts,
                ),
            )
        conn.commit()
        conn.close()
        self._send_json({"ok": True})

    def _handle_test_deepseek(self) -> None:
        data = self._read_json()
        saved_cfg = get_settings()
        base_url = (data.get("deepseek_base_url") or saved_cfg.get("deepseek_base_url") or "").strip()
        api_key = (data.get("deepseek_api_key") or "").strip()
        if not api_key:
            api_key = (saved_cfg.get("deepseek_api_key") or "").strip()
        model = (data.get("deepseek_model") or saved_cfg.get("deepseek_model") or "deepseek-chat").strip()
        if not base_url:
            self._send_json({"error": "请先填写 API 地址"}, 400)
            return
        t0 = time.time()
        res = test_deepseek_connection(base_url, api_key, model, timeout=60)
        res["elapsed_s"] = round(time.time() - t0, 2)
        self._send_json({"ok": True, "reply": res})


class ExclusiveThreadingHTTPServer(ThreadingHTTPServer):
    """防止 Windows 下 SO_REUSEADDR 导致多个旧进程同时占用 8765 端口并劫持流量。"""
    allow_reuse_address = False

    def server_bind(self) -> None:
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def run_server(host: str = "0.0.0.0", port: int | None = None) -> None:
    ensure_seed()
    p = port or int(os.environ.get("BOMCHECK_PORT", "8765"))
    try:
        srv = ExclusiveThreadingHTTPServer((host, p), BomCheckHandler)
    except OSError as e:
        print(f"[启动失败] 端口 {p} 已被占用（可能已有旧的 BOM 校核服务正在运行）：{e}", flush=True)
        raise SystemExit(1)
    print(f"BOM 校核系统 v2.0 已启动：http://{host}:{p}  （PID={os.getpid()}，Ctrl+C 停止）", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
