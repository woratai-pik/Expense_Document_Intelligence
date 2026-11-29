"""ฐานข้อมูล SQLite: ผู้ใช้, ข้อมูลบริษัท, เอกสารเบิก, Audit log (เพิ่มต่อท้ายได้อย่างเดียว), ความคิดเห็น และ log การเรียก AI

หมายเหตุ: ถ้าโฮสต์บน Streamlit Community Cloud ดิสก์จะถูกล้างเมื่อแอปรีสตาร์ท ใช้ทดสอบ/สาธิตเท่านั้น
(แผนอนาคต: ย้ายไป PostgreSQL)"""
from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import secrets
import sqlite3
from typing import Any, Optional

from . import config

ROLES = {"employee": "พนักงานขาย", "accounting": "ฝ่ายบัญชี", "admin": "ผู้ดูแลระบบ"}

# สถานะเอกสาร: DRAFT → SUBMITTED → REVIEWING → APPROVED / REJECTED และ NEED_CORRECTION → (แก้) → SUBMITTED
STATUS_TH = {
    "DRAFT": "ฉบับร่าง (ยังไม่ส่ง)",
    "SUBMITTED": "ส่งแล้ว รอฝ่ายบัญชี",
    "REVIEWING": "ฝ่ายบัญชีกำลังตรวจ",
    "NEED_CORRECTION": "ส่งกลับให้แก้ไข",
    "APPROVED": "อนุมัติแล้ว",
    "REJECTED": "ไม่อนุมัติ",
}
STATUS_KIND = {"DRAFT": "muted", "SUBMITTED": "warn", "REVIEWING": "info", "NEED_CORRECTION": "bad",
               "APPROVED": "ok", "REJECTED": "bad"}
EDITABLE_BY_EMPLOYEE = ("DRAFT", "NEED_CORRECTION")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, display_name TEXT NOT NULL, dept TEXT DEFAULT '',
  role TEXT NOT NULL, pw_hash TEXT NOT NULL, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS company(
  id INTEGER PRIMARY KEY CHECK (id = 1), name TEXT, tax_id TEXT, address TEXT, province TEXT, updated_at TEXT, updated_by TEXT);
CREATE TABLE IF NOT EXISTS receipts(
  id INTEGER PRIMARY KEY, code TEXT UNIQUE, user_id INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'DRAFT',
  created_at TEXT, updated_at TEXT, submitted_at TEXT,
  filename TEXT, file_path TEXT, sha256 TEXT, phash TEXT,
  provider TEXT, model TEXT, is_mock INTEGER DEFAULT 0, extraction_error TEXT,
  quality_json TEXT, ai_values_json TEXT, values_json TEXT, states_json TEXT, conf_json TEXT, edited_json TEXT,
  rules_json TEXT, dup_json TEXT, ai_status TEXT, raw_text TEXT, timings_json TEXT,
  ai_category TEXT, ai_category_conf REAL, ai_category_reason TEXT, kw_category TEXT, suspicious INTEGER DEFAULT 0,
  category TEXT, client_name TEXT, client_company TEXT, purpose TEXT,
  reviewer TEXT, decided_at TEXT, decision_note TEXT, override_reason TEXT);
CREATE TABLE IF NOT EXISTS audit_logs(
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, actor TEXT NOT NULL, role TEXT, receipt_id INTEGER,
  action TEXT NOT NULL, field TEXT, old_value TEXT, new_value TEXT, note TEXT);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_logs BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_logs BEGIN SELECT RAISE(ABORT, 'audit_logs is append-only'); END;
CREATE TABLE IF NOT EXISTS comments(id INTEGER PRIMARY KEY, receipt_id INTEGER NOT NULL, ts TEXT, actor TEXT, role TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS ai_calls(
  id INTEGER PRIMARY KEY, ts TEXT, receipt_id INTEGER, filename TEXT, provider TEXT, model TEXT, ok INTEGER,
  latency_ms REAL, total_ms REAL, input_tokens INTEGER, output_tokens INTEGER, cost_usd REAL, note TEXT);
"""


def now() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect() -> sqlite3.Connection:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.FILES_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(config.DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    return c


# ------------------------------------------------------------------ users
def hash_pw(pw: str, salt: Optional[str] = None) -> str:
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()
    return f"{salt}${h}"


def check_pw(pw: str, stored: str) -> bool:
    try:
        salt, h = stored.split("$")
        return hmac.compare_digest(hash_pw(pw, salt).split("$")[1], h)
    except Exception:
        return False


def add_user(c, username, display_name, dept, role, password):
    if role not in ROLES:
        raise ValueError("บทบาทไม่ถูกต้อง")
    c.execute("INSERT INTO users(username,display_name,dept,role,pw_hash) VALUES(?,?,?,?,?)",
              (username.strip().lower(), display_name, dept, role, hash_pw(password)))
    c.commit()


def seed(c) -> None:
    if not c.execute("SELECT 1 FROM company WHERE id=1").fetchone():
        d = config.DEFAULT_COMPANY
        c.execute("INSERT INTO company(id,name,tax_id,address,province,updated_at,updated_by) VALUES(1,?,?,?,?,?,?)",
                  (d["name"], d["tax_id"], d["address"], d["province"], now(), "system"))
        c.commit()
    if c.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
        return
    if config.DEMO_MODE:
        pw = config.DEMO_PASSWORD
        add_user(c, "somchai", "สมชาย ใจดี", "ฝ่ายขาย", "employee", pw)
        add_user(c, "manee", "มานี มีสุข", "ฝ่ายพัฒนาธุรกิจ (BD)", "employee", pw)
        add_user(c, "wipa", "วิภา รักงาน", "ฝ่ายบัญชี", "accounting", pw)
        add_user(c, "admin", "ผู้ดูแลระบบ", "IT", "admin", pw)


def login(c, username: str, password: str) -> Optional[dict]:
    u = c.execute("SELECT * FROM users WHERE username=? AND active=1", (username.strip().lower(),)).fetchone()
    if u and check_pw(password, u["pw_hash"]):
        d = dict(u)
        d.pop("pw_hash", None)
        return d
    return None


def get_company(c) -> dict:
    r = c.execute("SELECT * FROM company WHERE id=1").fetchone()
    return dict(r) if r else dict(config.DEFAULT_COMPANY)


# ------------------------------------------------------------------ audit / comments / ai log
def audit(c, user: dict, action: str, receipt_id: Optional[int] = None, field: Optional[str] = None,
          old: Any = None, new: Any = None, note: str = "") -> None:
    def s(v):
        if v is None:
            return None
        return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    c.execute("INSERT INTO audit_logs(ts,actor,role,receipt_id,action,field,old_value,new_value,note) VALUES(?,?,?,?,?,?,?,?,?)",
              (now(), user.get("display_name", "system"), user.get("role", "system"), receipt_id, action, field, s(old), s(new), note))


def add_comment(c, user: dict, receipt_id: int, text: str) -> None:
    c.execute("INSERT INTO comments(receipt_id,ts,actor,role,text) VALUES(?,?,?,?,?)",
              (receipt_id, now(), user["display_name"], user["role"], text.strip()))
    audit(c, user, "comment", receipt_id, note=text.strip())
    c.commit()


def log_ai_call(c, receipt_id, filename, out, total_ms, ok=True, note="") -> None:
    c.execute("INSERT INTO ai_calls(ts,receipt_id,filename,provider,model,ok,latency_ms,total_ms,input_tokens,output_tokens,cost_usd,note) "
              "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
              (now(), receipt_id, filename, getattr(out, "provider", None), getattr(out, "model", None), int(ok),
               getattr(out, "latency_ms", None), total_ms, getattr(out, "input_tokens", None), getattr(out, "output_tokens", None),
               getattr(out, "cost_usd", 0.0) or 0.0, note))


# ------------------------------------------------------------------ receipts
JSON_COLS = ("quality_json", "ai_values_json", "values_json", "states_json", "conf_json", "edited_json", "rules_json",
             "dup_json", "timings_json")


def row_to_receipt(r: sqlite3.Row) -> dict:
    d = dict(r)
    for k in JSON_COLS:
        try:
            d[k[:-5]] = json.loads(d.get(k) or ("[]" if k == "rules_json" else "{}"))
        except Exception:
            d[k[:-5]] = [] if k == "rules_json" else {}
    return d


def get_receipt(c, rid: int) -> Optional[dict]:
    r = c.execute("SELECT r.*, u.display_name AS owner_name, u.dept AS owner_dept FROM receipts r JOIN users u ON u.id=r.user_id WHERE r.id=?",
                  (rid,)).fetchone()
    return row_to_receipt(r) if r else None


def list_receipts(c, user_id: Optional[int] = None, statuses: Optional[list[str]] = None) -> list[dict]:
    q = "SELECT r.*, u.display_name AS owner_name, u.dept AS owner_dept FROM receipts r JOIN users u ON u.id=r.user_id WHERE 1=1"
    args: list[Any] = []
    if user_id is not None:
        q += " AND r.user_id=?"
        args.append(user_id)
    if statuses:
        q += f" AND r.status IN ({','.join('?' * len(statuses))})"
        args += statuses
    q += " ORDER BY r.id DESC"
    return [row_to_receipt(r) for r in c.execute(q, args).fetchall()]


def history(c, rid: int) -> list[dict]:
    return [dict(r) for r in c.execute("SELECT * FROM audit_logs WHERE receipt_id=? ORDER BY id", (rid,)).fetchall()]


def comments(c, rid: int) -> list[dict]:
    return [dict(r) for r in c.execute("SELECT * FROM comments WHERE receipt_id=? ORDER BY id", (rid,)).fetchall()]
