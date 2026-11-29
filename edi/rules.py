"""Step 3 — deterministic Python Rule Engine (the AI reads; the rules decide).

Every rule returns PASS | FAIL | REVIEW | NOT_APPLICABLE with a Thai reason.
Rules are pure functions over (extracted values, field states, confidences, company, duplicate hits)
so they are unit-testable and give identical results on every run.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from .thai import (address_complete, digits_only, find_province, normalize_company, similarity,
                   tax_id_checksum_ok)

PASS, FAIL, REVIEW, NA = "PASS", "FAIL", "REVIEW", "NOT_APPLICABLE"
LOW_CONF = 0.80          # below → treat as "not sure", never as a hard FAIL
VAT_RATE = 0.07
AMOUNT_TOL = 1.00        # baht tolerance for rounding


@dataclass
class RuleResult:
    code: str
    name: str
    status: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Company:
    tax_id: str
    name: str = ""
    address: str = ""
    province: str = ""


@dataclass
class DocInput:
    values: dict[str, Any]
    states: dict[str, str]
    conf: dict[str, float]

    def v(self, k: str) -> Any:
        return self.values.get(k)

    def state(self, k: str) -> str:
        s = self.states.get(k)
        if s:
            return s
        return "present" if self.values.get(k) not in (None, "") else "absent"

    def c(self, k: str) -> float:
        c = float(self.conf.get(k, 1.0 if self.values.get(k) not in (None, "") else 0.0))
        # a field the reader itself marks "unreadable" is never trusted, whatever its score
        return min(c, 0.5) if self.state(k) == "unreadable" else c


# ------------------------------------------------------------------ R1
DOC_LABELS = {
    "tax_invoice_full": "ใบกำกับภาษีเต็มรูป",
    "tax_invoice_receipt": "ใบกำกับภาษี/ใบเสร็จรับเงิน",
    "tax_invoice_abbreviated": "ใบกำกับภาษีอย่างย่อ",
    "general_receipt": "ใบเสร็จรับเงินทั่วไป",
    "other": "เอกสารอื่น",
    "unknown": "ระบุไม่ได้",
}


def r1_document_type(d: DocInput) -> RuleResult:
    t = d.v("document_type") or "unknown"
    name = "R1 ประเภทเอกสาร"
    label = DOC_LABELS.get(t, t)
    if t in ("tax_invoice_full", "tax_invoice_receipt"):
        if d.c("document_type") < LOW_CONF:
            return RuleResult("R1", name, REVIEW, f"น่าจะเป็น{label} แต่ AI ไม่มั่นใจ — โปรดตรวจหัวเอกสาร", {"type": t})
        return RuleResult("R1", name, PASS, f"เป็น{label}", {"type": t})
    if t == "tax_invoice_abbreviated":
        return RuleResult("R1", name, FAIL, "เป็นใบกำกับภาษีอย่างย่อ — ไม่รับ กรุณาขอใบกำกับภาษีเต็มรูปจากร้านค้า", {"type": t})
    if t == "general_receipt":
        return RuleResult("R1", name, FAIL, "เป็นใบเสร็จทั่วไป ไม่ใช่ใบกำกับภาษี — ใช้ขอคืนภาษีซื้อไม่ได้", {"type": t})
    if t == "other":
        return RuleResult("R1", name, FAIL, "ไม่ใช่ใบกำกับภาษีหรือใบเสร็จ", {"type": t})
    return RuleResult("R1", name, REVIEW, "AI ระบุประเภทเอกสารไม่ได้ — ให้ฝ่ายบัญชีตรวจ", {"type": t})


# ------------------------------------------------------------------ R2
def r2_company_name(d: DocInput, co: Company) -> RuleResult:
    name = "R2 ชื่อบริษัทผู้ซื้อ"
    if not co.name:
        return RuleResult("R2", name, NA, "ยังไม่ได้ตั้งชื่อบริษัทใน Company Settings — ข้ามการตรวจ")
    st = d.state("buyer_name")
    buyer = d.v("buyer_name")
    if st == "absent" or (not buyer and st != "unreadable"):
        return RuleResult("R2", name, FAIL, "ไม่พบชื่อบริษัทผู้ซื้อบนเอกสาร", {"expected": co.name})
    if st == "unreadable" or not buyer:
        return RuleResult("R2", name, REVIEW, "อ่านชื่อผู้ซื้อไม่ชัด — โปรดตรวจ", {"expected": co.name, "found": buyer})
    a, b = normalize_company(buyer), normalize_company(co.name)
    sim = similarity(a, b)
    det = {"expected": co.name, "found": buyer, "similarity": round(sim, 3)}
    if a == b:
        return RuleResult("R2", name, PASS, "ชื่อผู้ซื้อตรงกับข้อมูลบริษัท", det)
    if sim >= 0.85 or d.c("buyer_name") < LOW_CONF:
        return RuleResult("R2", name, REVIEW, f"ชื่อผู้ซื้อใกล้เคียงแต่ไม่ตรงทุกตัว (\"{buyer}\") — อาจอ่านผิดหรือสะกดผิด", det)
    return RuleResult("R2", name, FAIL, f"ชื่อผู้ซื้อ \"{buyer}\" ไม่ตรงกับ \"{co.name}\"", det)


# ------------------------------------------------------------------ R3
def _diff_positions(a: str, b: str) -> list[int]:
    return [i + 1 for i in range(min(len(a), len(b))) if a[i] != b[i]]


def r3_tax_id(d: DocInput, co: Company) -> RuleResult:
    name = "R3 เลขผู้เสียภาษีผู้ซื้อ (13 หลัก)"
    expected = digits_only(co.tax_id)
    raw = d.v("buyer_tax_id")
    got = digits_only(raw)
    seller = digits_only(d.v("seller_tax_id"))
    st = d.state("buyer_tax_id")
    det: dict[str, Any] = {"expected": expected, "found": got or None}
    if not got:
        if seller == expected:
            return RuleResult("R3", name, REVIEW, "พบเลขของบริษัทในตำแหน่งผู้ขาย — AI อาจสลับช่องผู้ขาย/ผู้ซื้อ โปรดตรวจ", det)
        if st == "unreadable":
            return RuleResult("R3", name, REVIEW, "มีเลขผู้เสียภาษีผู้ซื้อแต่อ่านไม่ชัด — ห้ามสรุปว่าผิด ให้ตรวจด้วยสายตา", det)
        return RuleResult("R3", name, FAIL, "ไม่พบเลขผู้เสียภาษีของบริษัทบนเอกสาร", det)
    if got == expected:
        if d.c("buyer_tax_id") < LOW_CONF:
            return RuleResult("R3", name, REVIEW, "เลขตรงกับบริษัท แต่ AI อ่านด้วยความมั่นใจต่ำ — โปรดยืนยัน", det)
        return RuleResult("R3", name, PASS, "เลขผู้เสียภาษีตรงกับบริษัททุกหลัก", det)
    if seller and got == seller and seller != expected:
        det["note"] = "buyer == seller"
        return RuleResult("R3", name, REVIEW, "เลขในช่องผู้ซื้อเหมือนเลขผู้ขาย — AI อาจหยิบเลขผู้ขายมา โปรดตรวจ", det)
    unsure = st == "unreadable" or d.c("buyer_tax_id") < LOW_CONF
    if len(got) < 13:
        msg = f"เลขผู้เสียภาษีขาด {13 - len(got)} หลัก ({len(got)} หลัก)"
    elif len(got) > 13:
        msg = f"เลขผู้เสียภาษีเกิน {len(got) - 13} หลัก ({len(got)} หลัก)"
    else:
        pos = _diff_positions(got, expected)
        det["diff_positions"] = pos
        det["checksum_ok"] = tax_id_checksum_ok(got)
        msg = f"เลขผู้เสียภาษีไม่ตรงกับบริษัท (ต่างกันที่หลักที่ {', '.join(map(str, pos))})"
        if not det["checksum_ok"]:
            msg += " และเลข checksum ไม่ถูกต้อง"
    if unsure:
        return RuleResult("R3", name, REVIEW, msg + " — แต่ AI ไม่มั่นใจในการอ่าน ให้ตรวจด้วยสายตา", det)
    return RuleResult("R3", name, FAIL, msg, det)


# ------------------------------------------------------------------ R4
def r4_mandatory_fields(d: DocInput) -> RuleResult:
    """ม.86/4: ชื่อ/ที่อยู่/เลขผู้เสียภาษีผู้ขาย, ชื่อ/ที่อยู่ผู้ซื้อ, เลขที่และวันที่ออกเอกสาร.
    Telephone is company policy only → warning, never FAIL."""
    name = "R4 ข้อมูลบังคับ ม.86/4 (ที่อยู่ / ผู้ขาย / เลขที่ / วันที่)"
    required = {
        "seller_name": "ชื่อผู้ขาย", "seller_address": "ที่อยู่ผู้ขาย", "seller_tax_id": "เลขผู้เสียภาษีผู้ขาย",
        "buyer_address": "ที่อยู่ผู้ซื้อ", "invoice_number": "เลขที่ใบกำกับภาษี", "invoice_date": "วันที่ออกเอกสาร",
    }
    missing, unreadable, problems, warnings = [], [], [], []
    for k, label in required.items():
        st = d.state(k)
        if st == "absent" or (st != "unreadable" and not d.v(k)):
            missing.append(label)
        elif st == "unreadable" or d.c(k) < LOW_CONF:
            unreadable.append(label)
    seller = digits_only(d.v("seller_tax_id"))
    if seller and "เลขผู้เสียภาษีผู้ขาย" not in missing:
        if len(seller) != 13:
            problems.append(f"เลขผู้เสียภาษีผู้ขายมี {len(seller)} หลัก")
        elif not tax_id_checksum_ok(seller):
            unreadable.append("เลขผู้เสียภาษีผู้ขาย (checksum ไม่ผ่าน อาจอ่านผิด)")
    for k, label in (("seller_address", "ที่อยู่ผู้ขาย"), ("buyer_address", "ที่อยู่ผู้ซื้อ")):
        if d.v(k) and label not in missing:
            ok, parts = address_complete(d.v(k))
            if not ok:
                # อ่านไม่มั่นใจ หรือมีรหัสไปรษณีย์แต่หาชื่อจังหวัดไม่เจอ (มักเป็นการอ่านชื่อจังหวัดผิด) → REVIEW ไม่ใช่ FAIL
                if d.c(k) < LOW_CONF or parts == ["จังหวัด"]:
                    unreadable.append(f"{label} (อาจไม่ครบ: ขาด{'/'.join(parts)})")
                else:
                    problems.append(f"{label}ไม่ครบ (ขาด{'/'.join(parts)})")
    if not d.v("seller_phone"):
        warnings.append("ไม่พบเบอร์โทรผู้ขาย (นโยบายบริษัท — ไม่บังคับตาม ม.86/4)")
    det = {"missing": missing, "unreadable": unreadable, "problems": problems, "warnings": warnings}
    if missing or problems:
        return RuleResult("R4", name, FAIL, "ข้อมูลไม่ครบ: " + ", ".join(missing + problems), det)
    if unreadable:
        return RuleResult("R4", name, REVIEW, "อ่านไม่ชัด: " + ", ".join(unreadable), det)
    msg = "ข้อมูลบังคับครบ" + (f" (หมายเหตุ: {warnings[0]})" if warnings else "")
    return RuleResult("R4", name, PASS, msg, det)


# ------------------------------------------------------------------ R5
def r5_duplicate(dup: Optional[dict[str, Any]]) -> RuleResult:
    name = "R5 เอกสารซ้ำ"
    if not dup or dup.get("level") == "none":
        if dup and dup.get("insufficient"):
            return RuleResult("R5", name, REVIEW, "ข้อมูลไม่พอสำหรับตรวจซ้ำ (ขาดเลขผู้ขาย/เลขที่/วันที่/ยอด)", dup or {})
        return RuleResult("R5", name, PASS, "ไม่พบเอกสารซ้ำในระบบ", dup or {})
    ref = dup.get("match_receipt_id")
    if dup["level"] in ("exact_file", "same_fields"):
        return RuleResult("R5", name, FAIL, f"ซ้ำกับรายการ #{ref} ({dup['reason']}) — บล็อกการเบิกซ้ำ", dup)
    return RuleResult("R5", name, REVIEW, f"อาจซ้ำกับรายการ #{ref} ({dup['reason']}) — โปรดเทียบกับรายการเดิม", dup)


# ------------------------------------------------------------------ R6
def r6_amount_extraction(d: DocInput) -> RuleResult:
    name = "R6 สกัดยอดเงิน (Net Total)"
    total, st = d.v("total_amount"), d.state("total_amount")
    det = {"subtotal": d.v("subtotal"), "vat_amount": d.v("vat_amount"), "total_amount": total}
    if total is None or st == "unreadable":
        if st == "absent":
            return RuleResult("R6", name, FAIL, "ไม่พบยอดเงินรวมสุทธิบนเอกสาร", det)
        return RuleResult("R6", name, REVIEW, "อ่านยอดเงินรวมสุทธิไม่ได้ — ระบบไม่เดาตัวเลข ให้ตรวจ/กรอกเอง", det)
    if total <= 0:
        return RuleResult("R6", name, FAIL, "ยอดเงินรวมต้องมากกว่า 0", det)
    if d.c("total_amount") < LOW_CONF:
        return RuleResult("R6", name, REVIEW, f"ยอดรวม {total:,.2f} บาท แต่ AI ไม่มั่นใจ — โปรดยืนยัน", det)
    missing = [lab for k, lab in (("subtotal", "ยอดก่อน VAT"), ("vat_amount", "VAT")) if d.v(k) is None]
    if missing:
        return RuleResult("R6", name, REVIEW, f"ได้ยอดรวม {total:,.2f} บาท แต่ไม่พบ{'/'.join(missing)}", det)
    return RuleResult("R6", name, PASS, f"ยอดรวมสุทธิ {total:,.2f} บาท", det)


# ------------------------------------------------------------------ R7
def r7_amount_consistency(d: DocInput) -> RuleResult:
    name = "R7 ความสอดคล้องของยอด (VAT 7%)"
    sub, vat, tot = d.v("subtotal"), d.v("vat_amount"), d.v("total_amount")
    if None in (sub, vat, tot):
        return RuleResult("R7", name, NA, "ตัวเลขไม่ครบ 3 ค่า — ตรวจความสอดคล้องไม่ได้")
    exp_vat = round(sub * VAT_RATE, 2)
    det = {"expected_vat": exp_vat, "vat_diff": round(vat - exp_vat, 2), "sum_diff": round(sub + vat - tot, 2)}
    errs = []
    if abs(vat - exp_vat) > AMOUNT_TOL:
        errs.append(f"VAT {vat:,.2f} ≠ 7% ของ {sub:,.2f} ({exp_vat:,.2f})")
    if abs(sub + vat - tot) > AMOUNT_TOL:
        errs.append(f"ยอดก่อน VAT + VAT = {sub + vat:,.2f} ≠ ยอดรวม {tot:,.2f}")
    if not errs:
        return RuleResult("R7", name, PASS, "ยอดก่อน VAT + VAT 7% = ยอดรวม", det)
    low = min(d.c("subtotal"), d.c("vat_amount"), d.c("total_amount")) < LOW_CONF
    return RuleResult("R7", name, REVIEW if low else FAIL, "; ".join(errs), det)


# ------------------------------------------------------------------ category
CATEGORY_LABELS = {
    "mobility": "ค่าเดินทาง (Mobility)",
    "client_entertainment": "ค่ารับรองลูกค้า (Client Entertainment)",
    "accommodation": "ค่าที่พักต่างจังหวัด (Accommodation)",
    "not_reimbursable": "ไม่อยู่ในหมวดที่เบิกได้",
    "unknown": "ไม่แน่ใจ",
}
CAT_CONF = 0.70


def category_check(ai_cat: str, ai_conf: float, kw_cat: Optional[str], seller_address: Optional[str],
                   co: Company) -> RuleResult:
    name = "C1 หมวดค่าใช้จ่าย"
    det = {"ai": ai_cat, "ai_confidence": ai_conf, "keyword": kw_cat}
    if ai_cat == "not_reimbursable":
        return RuleResult("C1", name, FAIL, "รายการนี้ไม่อยู่ในหมวดที่เบิกได้ (เช่น ค่าโทรศัพท์ ค่าส่งพัสดุ)", det)
    if ai_cat == "unknown" or ai_conf < CAT_CONF:
        return RuleResult("C1", name, REVIEW, "AI ไม่มั่นใจหมวดค่าใช้จ่าย — โปรดเลือกหมวดเอง", det)
    if kw_cat and kw_cat != ai_cat:
        return RuleResult("C1", name, REVIEW,
                          f"AI เลือก {CATEGORY_LABELS[ai_cat]} แต่คำสำคัญชี้ไปที่ {CATEGORY_LABELS.get(kw_cat, kw_cat)}", det)
    if ai_cat == "accommodation":
        prov = find_province(seller_address)
        det["hotel_province"] = prov
        if co.province and prov and prov == co.province:
            return RuleResult("C1", name, REVIEW, f"ที่พักอยู่จังหวัดเดียวกับบริษัท ({prov}) — ต้องเป็นภารกิจต่างจังหวัด", det)
    return RuleResult("C1", name, PASS, CATEGORY_LABELS[ai_cat], det)


# ------------------------------------------------------------------ run all
def run_rules(values: dict[str, Any], states: dict[str, str], conf: dict[str, float], co: Company,
              dup: Optional[dict[str, Any]], ai_cat: str, ai_cat_conf: float, kw_cat: Optional[str]) -> list[RuleResult]:
    d = DocInput(values, states, conf)
    return [
        r1_document_type(d), r2_company_name(d, co), r3_tax_id(d, co), r4_mandatory_fields(d),
        r5_duplicate(dup), r6_amount_extraction(d), r7_amount_consistency(d),
        category_check(ai_cat, ai_cat_conf, kw_cat, values.get("seller_address"), co),
    ]


def overall_status(results: list[RuleResult]) -> str:
    statuses = {r.status for r in results}
    if FAIL in statuses:
        return FAIL
    if REVIEW in statuses:
        return REVIEW
    return PASS
