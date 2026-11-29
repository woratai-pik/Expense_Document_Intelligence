"""งานของระบบที่หน้าเว็บเรียกใช้: รับไฟล์ → pipeline → บันทึก, แก้ค่า → ตรวจกฎซ้ำ, เปลี่ยนสถานะ, Export
ทุกการเปลี่ยนแปลงลง Audit log และสิทธิ์ถูกตรวจที่นี่ (ไม่พึ่งการซ่อนปุ่มในหน้าเว็บอย่างเดียว)"""
from __future__ import annotations

import csv
import io
import json
import os
import tempfile
import time
import zipfile
from functools import lru_cache
from typing import Any, Optional

from . import config, db
from .duplicates import Fingerprint
from .extractors import build_extractor
from .pipeline import evaluate, process_document
from .rules import CATEGORY_LABELS, Company, overall_status

CATEGORIES = {"mobility": "ค่าเดินทาง (Mobility)", "client_entertainment": "ค่ารับรองลูกค้า (Client Entertainment)",
              "accommodation": "ค่าที่พักต่างจังหวัด (Accommodation)"}
NUM_FIELDS = ("subtotal", "vat_amount", "total_amount")
FIELD_LABELS = {
    "document_type": "ประเภทเอกสาร", "invoice_number": "เลขที่ใบกำกับภาษี", "invoice_date": "วันที่ (ค.ศ. YYYY-MM-DD)",
    "seller_name": "ชื่อผู้ขาย", "seller_tax_id": "เลขผู้เสียภาษีผู้ขาย", "seller_address": "ที่อยู่ผู้ขาย",
    "seller_phone": "เบอร์โทรผู้ขาย", "buyer_name": "ชื่อผู้ซื้อ", "buyer_tax_id": "เลขผู้เสียภาษีผู้ซื้อ",
    "buyer_address": "ที่อยู่ผู้ซื้อ", "subtotal": "ยอดก่อน VAT", "vat_amount": "VAT", "total_amount": "ยอดรวมสุทธิ",
}
EDIT_FIELDS = [k for k in FIELD_LABELS if k != "document_type"]


class Denied(Exception):
    """ผู้ใช้ไม่มีสิทธิ์ทำรายการนี้ หรือสถานะไม่อนุญาต (ข้อความแสดงให้ผู้ใช้ได้)"""


@lru_cache
def extractor():
    return build_extractor(config.EXTRACTOR, config.OLLAMA_MODEL, config.OLLAMA_URL)


def reader_label() -> str:
    ex = extractor()
    if ex.name == "auto":
        return f"Vision LLM ({config.OLLAMA_MODEL} ผ่าน Ollama)" if ex.ollama_ready() else "Tesseract OCR (สำรอง เพราะไม่พบ Ollama)"
    return {"ollama": f"Vision LLM ({config.OLLAMA_MODEL} ผ่าน Ollama)", "tesseract": "Tesseract OCR",
            "tesseract_basic": "Tesseract + regex (baseline)", "mock": "MOCK MODE"}.get(ex.name, ex.name)


def is_mock() -> bool:
    return extractor().name == "mock"


def company_obj(c) -> Company:
    co = db.get_company(c)
    return Company(tax_id=co.get("tax_id") or "", name=co.get("name") or "", address=co.get("address") or "",
                   province=co.get("province") or "")


def fingerprints(c, exclude_id: Optional[int] = None) -> list[Fingerprint]:
    out = []
    for r in c.execute("SELECT id, sha256, phash, values_json FROM receipts WHERE status != 'REJECTED'").fetchall():
        if r["id"] == exclude_id:
            continue
        v = json.loads(r["values_json"] or "{}")
        out.append(Fingerprint(r["id"], r["sha256"], r["phash"], v.get("seller_tax_id"), v.get("invoice_number"),
                               v.get("invoice_date"), v.get("total_amount")))
    return out


def _code(c) -> str:
    n = c.execute("SELECT COALESCE(MAX(id),0)+1 FROM receipts").fetchone()[0]
    return f"EXP-{n:05d}"


# ------------------------------------------------------------------ upload
def process_upload(c, user: dict, filename: str, data: bytes) -> dict[str, Any]:
    """คืน {"ok": False, "quality": {...}} ถ้าภาพไม่ผ่าน quality gate (ไม่บันทึก ไม่เรียก AI)
    หรือ {"ok": True, "receipt_id": id} เมื่อบันทึกเป็นฉบับร่างแล้ว"""
    if user["role"] != "employee":
        raise Denied("เฉพาะพนักงานที่ยื่นเบิกได้")
    if len(data) > config.MAX_UPLOAD_MB * 1024 * 1024:
        raise Denied(f"ไฟล์ใหญ่เกิน {config.MAX_UPLOAD_MB} MB")
    ext = os.path.splitext(filename)[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".pdf", ".webp"):
        raise Denied("รองรับเฉพาะ JPG, PNG, WEBP หรือ PDF")
    head = data[:8]  # ตรวจชนิดไฟล์จาก magic bytes ไม่เชื่อนามสกุลอย่างเดียว
    if not (head.startswith(b"\xff\xd8") or head.startswith(b"\x89PNG") or head.startswith(b"%PDF") or data[8:12] == b"WEBP"):
        raise Denied("ไฟล์ไม่ใช่ภาพหรือ PDF ที่ถูกต้อง")
    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as t:
        t.write(data)
        path = t.name
    co = company_obj(c)
    t0 = time.perf_counter()
    try:
        res = process_document(path, co, fingerprints(c), extractor())
    finally:
        os.unlink(path)
    total_ms = (time.perf_counter() - t0) * 1000
    if res.stage == "quality_failed":
        db.log_ai_call(c, None, filename, None, total_ms, ok=False, note="quality gate ปฏิเสธ (ไม่เรียก AI)")
        c.commit()
        return {"ok": False, "quality": res.quality}

    code = _code(c)
    os.makedirs(config.FILES_DIR, exist_ok=True)
    fpath = os.path.join(config.FILES_DIR, f"{code}{ext}")
    with open(fpath, "wb") as f:  # เก็บไฟล์ต้นฉบับตามที่อัปโหลด ไม่แก้ไข
        f.write(data)
    out = res.output
    ex = out.extraction if out else None
    vals = res.values or {}
    ai_cat = ex.category if ex else "unknown"
    cat = ai_cat if ai_cat in CATEGORIES else None
    cur = c.execute(
        """INSERT INTO receipts(code,user_id,status,created_at,updated_at,filename,file_path,sha256,phash,provider,model,is_mock,
           extraction_error,quality_json,ai_values_json,values_json,states_json,conf_json,edited_json,rules_json,dup_json,ai_status,
           raw_text,timings_json,ai_category,ai_category_conf,ai_category_reason,kw_category,suspicious,category)
           VALUES(?,?,'DRAFT',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'{}',?,?,?,?,?,?,?,?,?,?,?)""",
        (code, user["id"], db.now(), db.now(), filename, fpath, res.sha256, res.phash,
         out.provider if out else None, out.model if out else None, int(bool(out and out.is_mock)), res.error,
         json.dumps(res.quality, ensure_ascii=False), json.dumps(vals, ensure_ascii=False, default=str),
         json.dumps(vals, ensure_ascii=False, default=str), json.dumps(res.states, ensure_ascii=False),
         json.dumps(res.confidence), json.dumps([r.to_dict() for r in res.rules], ensure_ascii=False, default=str),
         json.dumps(res.duplicate, ensure_ascii=False, default=str), res.ai_status, ex.raw_text if ex else "",
         json.dumps(res.timings_ms), ai_cat, ex.category_confidence if ex else 0.0, ex.category_reason if ex else "",
         res.keyword_category, int(bool(ex and ex.suspicious_instructions)), cat))
    rid = cur.lastrowid
    db.log_ai_call(c, rid, filename, out, total_ms, ok=res.stage == "done", note=res.error or "")
    db.audit(c, user, "upload", rid, note=f"{filename} · อ่านด้วย {out.provider if out else '-'} · ผลระบบ {res.ai_status}")
    if res.stage == "extraction_failed":
        db.audit(c, {"display_name": "system", "role": "system"}, "extraction_failed", rid, note=res.error or "")
    c.commit()
    return {"ok": True, "receipt_id": rid}


# ------------------------------------------------------------------ edits & re-check
def _coerce(field: str, value: Any) -> Any:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if field in NUM_FIELDS:
        try:
            return round(float(str(value).replace(",", "").replace("฿", "").strip()), 2)
        except ValueError:
            raise Denied(f"{FIELD_LABELS[field]} ต้องเป็นตัวเลข")
    if field.endswith("tax_id"):
        return "".join(ch for ch in str(value) if ch.isdigit()) or None
    return str(value).strip()


def recheck(c, r: dict) -> tuple[list[dict], str, dict]:
    """ตรวจกฎทั้งหมดซ้ำจากค่าปัจจุบัน (ค่าที่คนแก้ถือว่าอ่านแล้ว present ความมั่นใจ 1.0)"""
    vals, states, conf = dict(r["values"]), dict(r["states"]), dict(r["conf"])
    for k in r["edited"]:
        states[k] = "present" if vals.get(k) not in (None, "") else "absent"
        conf[k] = 1.0 if vals.get(k) not in (None, "") else 0.0
    ai_cat = r.get("category") or r.get("ai_category") or "unknown"
    ai_conf = 1.0 if r.get("category") else (r.get("ai_category_conf") or 0.0)
    rules, dup, _kw = evaluate(vals, states, conf, company_obj(c), r["sha256"], r["phash"], fingerprints(c, r["id"]),
                               ai_cat, ai_conf, r["id"], r.get("raw_text") or "", bool(r.get("suspicious")))
    return [x.to_dict() for x in rules], overall_status(rules), dup


def _can_edit(user: dict, r: dict) -> None:
    if user["role"] == "employee":
        if r["user_id"] != user["id"]:
            raise Denied("แก้ได้เฉพาะเอกสารของตัวเอง")
        if r["status"] not in db.EDITABLE_BY_EMPLOYEE:
            raise Denied("เอกสารถูกส่งแล้วและล็อกไว้ แก้ไม่ได้")
    elif user["role"] in ("accounting", "admin"):
        if r["status"] not in ("SUBMITTED", "REVIEWING"):
            raise Denied("ฝ่ายบัญชีแก้ได้เฉพาะเอกสารที่ส่งมาแล้วและยังไม่ตัดสิน")
    else:
        raise Denied("ไม่มีสิทธิ์")


def save_edits(c, user: dict, rid: int, edits: dict[str, Any], claim: Optional[dict] = None) -> dict:
    """บันทึกค่าที่แก้ (เก็บค่าที่ AI อ่านไว้เสมอ) + ข้อมูลการเบิก แล้วตรวจกฎซ้ำทันที"""
    r = db.get_receipt(c, rid)
    if not r:
        raise Denied("ไม่พบเอกสาร")
    _can_edit(user, r)
    vals, edited = dict(r["values"]), dict(r["edited"])
    changed = False
    for k, raw in edits.items():
        if k not in EDIT_FIELDS:
            continue
        new = _coerce(k, raw)
        old = vals.get(k)
        same = (old == new) or (k in NUM_FIELDS and old is not None and new is not None and abs(float(old) - float(new)) < 0.005)
        if not same:
            vals[k] = new
            edited[k] = {"by": user["display_name"], "role": user["role"], "at": db.now(), "ai_value": r["ai_values"].get(k)}
            db.audit(c, user, "edit_field", rid, field=k, old=old, new=new)
            changed = True
    sets: dict[str, Any] = {}
    if claim is not None:
        for k in ("category", "client_name", "client_company", "purpose"):
            v = (claim.get(k) or "").strip() or None
            if v != r.get(k):
                sets[k] = v
                db.audit(c, user, "edit_claim", rid, field=k, old=r.get(k), new=v)
    if changed or "category" in sets:
        r2 = dict(r, values=vals, edited=edited, category=sets.get("category", r.get("category")))
        rules, status, dup = recheck(c, r2)
        sets.update(values_json=json.dumps(vals, ensure_ascii=False, default=str),
                    edited_json=json.dumps(edited, ensure_ascii=False), rules_json=json.dumps(rules, ensure_ascii=False, default=str),
                    ai_status=status, dup_json=json.dumps(dup, ensure_ascii=False, default=str))
    if sets:
        sets["updated_at"] = db.now()
        c.execute(f"UPDATE receipts SET {', '.join(k + '=?' for k in sets)} WHERE id=?", (*sets.values(), rid))
    c.commit()
    return db.get_receipt(c, rid)


def submit_problems(r: dict) -> list[str]:
    p = []
    if not r.get("category"):
        p.append("ยังไม่ได้เลือกหมวดค่าใช้จ่าย")
    if r.get("category") == "client_entertainment" and not (r.get("client_name") and r.get("client_company")):
        p.append("ค่ารับรองลูกค้าต้องกรอกชื่อลูกค้าและชื่อบริษัทลูกค้า")
    if r["values"].get("total_amount") in (None, ""):
        p.append("ยังไม่มียอดรวมสุทธิ (อ่านไม่ได้ ให้กรอกจากต้นฉบับ)")
    dup = r.get("dup") or {}
    if dup.get("level") in ("exact_file", "same_fields"):
        p.append("เอกสารนี้ซ้ำกับรายการที่มีอยู่แล้ว ส่งเบิกซ้ำไม่ได้")
    return p


def submit(c, user: dict, rid: int) -> None:
    r = db.get_receipt(c, rid)
    if not r or r["user_id"] != user["id"]:
        raise Denied("ส่งได้เฉพาะเอกสารของตัวเอง")
    if r["status"] not in db.EDITABLE_BY_EMPLOYEE:
        raise Denied("เอกสารนี้ถูกส่งไปแล้ว")
    probs = submit_problems(r)
    if probs:
        raise Denied(" · ".join(probs))
    cur = c.execute("UPDATE receipts SET status='SUBMITTED', submitted_at=?, updated_at=? WHERE id=? AND status IN ('DRAFT','NEED_CORRECTION')",
                    (db.now(), db.now(), rid))
    if cur.rowcount == 0:  # กดส่งซ้ำ / ส่งพร้อมกันสองแท็บ
        raise Denied("เอกสารนี้ถูกส่งไปแล้ว")
    db.audit(c, user, "submit", rid, old=r["status"], new="SUBMITTED", note="ส่งเบิก (ล็อกรายการ)")
    c.commit()


def delete_draft(c, user: dict, rid: int) -> None:
    r = db.get_receipt(c, rid)
    if not r or r["user_id"] != user["id"] or r["status"] != "DRAFT":
        raise Denied("ลบได้เฉพาะฉบับร่างของตัวเอง")
    c.execute("DELETE FROM receipts WHERE id=?", (rid,))
    db.audit(c, user, "delete_draft", rid, note=r["code"])
    c.commit()
    try:
        os.remove(r["file_path"])
    except OSError:
        pass


# ------------------------------------------------------------------ accounting decisions
def _acct(user: dict) -> None:
    if user["role"] not in ("accounting", "admin"):
        raise Denied("เฉพาะฝ่ายบัญชี")


def start_review(c, user: dict, rid: int) -> None:
    _acct(user)
    cur = c.execute("UPDATE receipts SET status='REVIEWING', reviewer=?, updated_at=? WHERE id=? AND status='SUBMITTED'",
                    (user["display_name"], db.now(), rid))
    if cur.rowcount:
        db.audit(c, user, "start_review", rid, old="SUBMITTED", new="REVIEWING", note="รับเอกสารเข้าตรวจ")
    c.commit()


def decide(c, user: dict, rid: int, decision: str, note: str = "") -> None:
    """decision: APPROVED | REJECTED | NEED_CORRECTION — คนเป็นผู้ตัดสินเสมอ AI อนุมัติเองไม่ได้"""
    _acct(user)
    if decision not in ("APPROVED", "REJECTED", "NEED_CORRECTION"):
        raise Denied("คำสั่งไม่ถูกต้อง")
    r = db.get_receipt(c, rid)
    if not r or r["status"] not in ("SUBMITTED", "REVIEWING"):
        raise Denied("เอกสารนี้ไม่อยู่ในสถานะที่ตัดสินได้")
    note = (note or "").strip()
    if decision in ("REJECTED", "NEED_CORRECTION") and not note:
        raise Denied("ต้องระบุเหตุผลเมื่อไม่อนุมัติหรือส่งกลับแก้ไข")
    override = None
    if decision == "APPROVED" and r["ai_status"] != "PASS":
        if not note:
            raise Denied(f"ผลตรวจของระบบเป็น {r['ai_status']} — ต้องระบุเหตุผลเมื่ออนุมัติสวนผลระบบ")
        override = note
    cur = c.execute("UPDATE receipts SET status=?, reviewer=?, decided_at=?, decision_note=?, override_reason=COALESCE(?, override_reason), "
                    "updated_at=? WHERE id=? AND status IN ('SUBMITTED','REVIEWING')",
                    (decision, user["display_name"], db.now(), note or None, override, db.now(), rid))
    if cur.rowcount == 0:
        raise Denied("เอกสารนี้ถูกดำเนินการไปแล้ว")
    db.audit(c, user, {"APPROVED": "approve", "REJECTED": "reject", "NEED_CORRECTION": "return"}[decision], rid,
             old=r["status"], new=decision, note=note + (" [อนุมัติสวนผลระบบ]" if override else ""))
    c.commit()


def save_company(c, user: dict, data: dict) -> None:
    _acct(user)
    old = db.get_company(c)
    tax = "".join(ch for ch in data.get("tax_id", "") if ch.isdigit())
    if len(tax) != 13:
        raise Denied("เลขผู้เสียภาษีบริษัทต้องมี 13 หลัก")
    c.execute("UPDATE company SET name=?, tax_id=?, address=?, province=?, updated_at=?, updated_by=? WHERE id=1",
              (data.get("name", "").strip(), tax, data.get("address", "").strip(), data.get("province", "").strip(), db.now(), user["display_name"]))
    db.audit(c, user, "company_settings", None, old={k: old.get(k) for k in ("name", "tax_id", "address", "province")},
             new={**data, "tax_id": tax})
    c.commit()


# ------------------------------------------------------------------ export
def _flat(r: dict) -> dict:
    v = r["values"]
    return {"เลขที่คำขอ": r["code"], "สถานะ": db.STATUS_TH.get(r["status"], r["status"]), "ผู้เบิก": r.get("owner_name"),
            "หน่วยงาน": r.get("owner_dept"), "วันที่ยื่น": r.get("submitted_at") or r.get("created_at"),
            "หมวด": CATEGORIES.get(r.get("category") or "", r.get("category") or ""), "ลูกค้า": r.get("client_name"),
            "บริษัทลูกค้า": r.get("client_company"), "วัตถุประสงค์": r.get("purpose"),
            "ประเภทเอกสาร": v.get("document_type"), "เลขที่ใบกำกับ": v.get("invoice_number"), "วันที่เอกสาร": v.get("invoice_date"),
            "ผู้ขาย": v.get("seller_name"), "เลขผู้เสียภาษีผู้ขาย": v.get("seller_tax_id"), "เลขผู้เสียภาษีผู้ซื้อ": v.get("buyer_tax_id"),
            "ยอดก่อน VAT": v.get("subtotal"), "VAT": v.get("vat_amount"), "ยอดรวมสุทธิ": v.get("total_amount"),
            "ผลระบบ": r.get("ai_status"), "ช่องที่คนแก้": ", ".join(r["edited"]), "ผู้ตรวจ": r.get("reviewer"),
            "วันที่ตัดสิน": r.get("decided_at"), "เหตุผล": r.get("decision_note"), "อ่านด้วย": r.get("provider"),
            "SHA-256": r.get("sha256")}


def export_csv(rows: list[dict]) -> bytes:
    buf = io.StringIO()
    flat = [_flat(r) for r in rows]
    if flat:
        w = csv.DictWriter(buf, fieldnames=list(flat[0]))
        w.writeheader()
        w.writerows(flat)
    return ("﻿" + buf.getvalue()).encode("utf-8")


def export_json(rows: list[dict]) -> bytes:
    keep = ("code", "status", "owner_name", "owner_dept", "created_at", "submitted_at", "category", "client_name", "client_company",
            "purpose", "values", "ai_values", "edited", "rules", "ai_status", "dup", "reviewer", "decided_at", "decision_note",
            "override_reason", "provider", "model", "sha256", "filename")
    return json.dumps([{k: r.get(k) for k in keep} for r in rows], ensure_ascii=False, indent=1, default=str).encode("utf-8")


def export_excel(c, rows: list[dict]) -> bytes:
    import pandas as pd
    rules = [{"เลขที่คำขอ": r["code"], "กฎ": x["code"], "ชื่อกฎ": x["name"], "ผล": x["status"], "เหตุผล": x["message"]}
             for r in rows for x in r["rules"]]
    ids = [r["id"] for r in rows] or [-1]
    audit = pd.read_sql_query(f"SELECT a.ts AS เวลา, r.code AS เลขที่คำขอ, a.actor AS ผู้ทำ, a.role AS บทบาท, a.action AS การกระทำ, "
                              f"a.field AS ช่อง, a.old_value AS ค่าเดิม, a.new_value AS ค่าใหม่, a.note AS หมายเหตุ "
                              f"FROM audit_logs a LEFT JOIN receipts r ON r.id=a.receipt_id "
                              f"WHERE a.receipt_id IN ({','.join('?' * len(ids))}) ORDER BY a.id", c, params=ids)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        pd.DataFrame([_flat(r) for r in rows]).to_excel(xw, sheet_name="รายการเบิก", index=False)
        pd.DataFrame(rules).to_excel(xw, sheet_name="ผลตรวจรายกฎ", index=False)
        audit.to_excel(xw, sheet_name="Audit log", index=False)
    return buf.getvalue()


def export_zip(rows: list[dict]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        man = io.StringIO()
        w = csv.writer(man)
        w.writerow(["เลขที่คำขอ", "ไฟล์ใน ZIP", "ชื่อไฟล์เดิม", "SHA-256", "สถานะ"])
        for r in rows:
            p = r.get("file_path")
            if p and os.path.exists(p):
                name = f"{r['code']}{os.path.splitext(p)[1]}"
                z.write(p, f"images/{name}")
                w.writerow([r["code"], f"images/{name}", r["filename"], r["sha256"], r["status"]])
        z.writestr("manifest.csv", "﻿" + man.getvalue())
        z.writestr("data.json", export_json(rows))
    return buf.getvalue()


def category_label(code: Optional[str]) -> str:
    return CATEGORIES.get(code or "", CATEGORY_LABELS.get(code or "unknown", "—"))
