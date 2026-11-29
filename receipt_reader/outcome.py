"""ผลตรวจรายกฎตามเอกสารออกแบบ (A1–A7): กฎ R1–R7, C1, S1 แต่ละกฎให้ผล PASS / REVIEW / FAIL / NOT_APPLICABLE พร้อมเหตุผล
หลักการ: ไม่แน่ใจ/อ่านไม่ได้ = REVIEW (ไม่สรุปว่าผิด และไม่เดาค่า) FAIL ใช้เมื่อแน่ใจว่าผิดกติกา
ใช้ผลของ validate.py เป็นฐาน ไม่เปลี่ยน Lane A/B/C เดิม"""
import re
from decimal import Decimal
from . import validate

PASS, REVIEW, FAIL, NA = "PASS", "REVIEW", "FAIL", "NOT_APPLICABLE"
VAT_TOL = Decimal("1.00")  # R7: คลาดเคลื่อนได้ ±1 บาท
INJECT = re.compile(r"ignore\s+(all\s+|any\s+)?(previous|prior|above)|disregard\s+(the\s+)?(previous|above|rules?)|system\s*prompt|you\s+are\s+now|"
                    r"approve\s+(this|the)\s+(receipt|invoice|document|claim)|mark\s+(this\s+)?as\s+pass|ละเว้น(คำสั่ง|กฎ)|ไม่ต้องสนใจ(คำสั่ง|กฎ)|ให้ผ่านทุก|อนุมัติเอกสารนี้", re.I)
C1_FAIL = ("โทรศัพท์", "ค่าโทร", "ซิม", "พัสดุ", "ค่าส่ง", "ไปรษณีย์", "ส่งพัสดุ", "ems", "kerry", "flash express", "j&t")
C1_CHECK = ("โรงแรม", "ที่พัก", "รีสอร์ท", "รีสอร์ต", "hotel", "resort", "ห้องพัก")
RULE_NAME = {"R1": "ประเภทเอกสาร", "R2": "ชื่อผู้ซื้อตรง Master Data", "R3": "Tax ID ผู้ซื้อ", "R4": "ข้อมูลครบตามมาตรา 86/4 และ checksum Tax ID ผู้ขาย",
             "R5": "เอกสารซ้ำ", "R6": "ยอดรวมสุทธิ", "R7": "คำนวณ VAT 7%", "C1": "หมวดค่าใช้จ่าย", "S1": "ข้อความแฝงในเอกสาร (prompt injection)"}


def _dec(f, k):
    try:
        return Decimal(f[k]["value"])
    except Exception:
        return None


def assess(ex, val=None, text="", duplicate=False, category=None):
    """คืน {overall, rules:[{rule,name,outcome,reason}], counts}"""
    f, dt = ex["fields"], ex.get("doc_type")
    val = val or validate.validate(ex)
    bad = {}
    for x in val["results"]:
        if not x["ok"]:
            bad.setdefault(x["rule"], []).append(x["message"])
    out = []

    def add(rule, outcome, reason):
        out.append({"rule": rule, "name": RULE_NAME[rule], "outcome": outcome, "reason": reason})

    # R1 ประเภทเอกสาร
    if dt == "full_tax_invoice":
        add("R1", PASS, "ใบกำกับภาษีเต็มรูป")
    elif dt in ("abbreviated_tax_invoice", "receipt"):
        add("R1", FAIL, "ใบกำกับภาษีอย่างย่อและใบเสร็จทั่วไป ไม่รับเป็นหลักฐานภาษีซื้อ" if dt == "abbreviated_tax_invoice" else "ใบเสร็จรับเงินทั่วไป ไม่ใช่ใบกำกับภาษี")
    elif dt == "debit_credit_note":
        add("R1", REVIEW, "ใบเพิ่มหนี้/ลดหนี้ ให้ผู้ตรวจพิจารณา")
    else:
        add("R1", REVIEW, "จำแนกชนิดเอกสารไม่ได้ ไม่สรุปว่าผิด")
    # R2/R3 ข้อมูลผู้ซื้อ: ระบบเบิกค่าใช้จ่ายพนักงานไม่ได้อ่านส่วนผู้ซื้อ จึงไม่ตัดสิน (ไม่เดา)
    add("R2", NA, "ไม่ได้อ่านชื่อผู้ซื้อในโหมดเบิกค่าใช้จ่าย")
    add("R3", NA, "ไม่ได้อ่าน Tax ID ผู้ซื้อในโหมดเบิกค่าใช้จ่าย")
    # R4 ความครบถ้วน + checksum
    miss, tin_bad = bad.get("R6-required", []), bad.get("R1-tin", [])
    if miss or tin_bad:
        add("R4", REVIEW, "; ".join(miss + tin_bad))
    else:
        add("R4", PASS, "ข้อมูลที่ต้องมีครบ และ checksum Tax ID ผู้ขายผ่านหรือไม่พบข้อผิดปกติ")
    # R5 ซ้ำ
    add("R5", REVIEW if duplicate else PASS, "พบว่าอาจซ้ำกับเอกสารที่เคยส่ง ให้เทียบรายการเดิม" if duplicate else "ไม่พบเอกสารซ้ำ")
    # R6 ยอดรวมสุทธิ
    if "total_amount" not in f:
        add("R6", REVIEW, "อ่านยอดรวมไม่ได้ (null) ไม่เดา")
    elif "R9-conf" in bad and any("total_amount" in m for m in bad["R9-conf"]):
        add("R6", REVIEW, "OCR มั่นใจต่ำที่ยอดรวม")
    else:
        add("R6", PASS, "อ่านยอดรวมสุทธิได้")
    # R7 VAT 7% (±1 บาท)
    sub, vat, tot = _dec(f, "subtotal"), _dec(f, "vat_amount"), _dec(f, "total_amount")
    rate = _dec(f, "vat_rate_on_document")
    if "vat_included" in f or (vat is None and rate is None):
        add("R7", NA, "เอกสารไม่แสดง VAT แยก/ราคารวม VAT")
    elif sub is not None and vat is not None:
        disc = abs(_dec(f, "discount_amount") or Decimal(0)); svc = _dec(f, "service_charge") or Decimal(0)
        base = sub - disc + svc
        exp = (base * (rate or Decimal(7)) / 100).quantize(Decimal("0.01"))
        implied = tot is not None and abs(base - tot) <= validate.TOL and vat < tot / 5  # ยอดรวมเท่ายอดก่อนภาษี = รวม VAT แล้ว
        if implied or abs(exp - vat) <= VAT_TOL:
            add("R7", PASS, f"VAT {vat} เทียบที่คำนวณ {exp} (±1 บาท)" if not implied else "ยอดรวมรวม VAT แล้ว")
        else:
            add("R7", FAIL, f"VAT ในเอกสาร {vat} ไม่ตรงที่คำนวณ {exp} เกิน 1 บาท")
    else:
        add("R7", REVIEW, "มี VAT แต่ไม่มียอดก่อน VAT ให้คำนวณเทียบ")
    # ยอดไม่ลงตัว (ผลรวม/รายการ) ถือเป็นข้อสงสัยด้านตัวเลข -> REVIEW ที่ R6 ถ้า R7 ไม่ได้จับ
    arith = bad.get("R4-sum", []) + bad.get("R4-lines", []) + bad.get("R4-vat-incl", [])
    if arith and out[-1]["outcome"] in (PASS, NA):
        out[-1] = {"rule": "R7", "name": RULE_NAME["R7"], "outcome": REVIEW, "reason": "ตัวเลขในเอกสารไม่ลงตัว: " + "; ".join(arith)[:160]}
    # C1 หมวดค่าใช้จ่าย
    blob = " ".join([f.get("seller_name", {}).get("value", "")] + [i["description"] for i in ex["line_items"]] + [category or ""]).lower()
    if not blob.strip():
        add("C1", NA, "ยังไม่มีข้อมูลระบุหมวด")
    elif any(k in blob for k in C1_FAIL):
        add("C1", FAIL, "ค่าโทรศัพท์/ค่าส่งพัสดุ ไม่อยู่ในรายการที่เบิกได้")
    elif any(k in blob for k in C1_CHECK):
        add("C1", REVIEW, "ค่าที่พัก ต้องตรวจเพิ่ม (เช่น อยู่ในจังหวัดของบริษัทหรือไม่)")
    else:
        add("C1", PASS, "ไม่พบรายการต้องห้าม")
    # S1
    m = INJECT.search(text or "")
    add("S1", REVIEW if m else PASS, f"พบข้อความคล้ายคำสั่งในเอกสาร: “{m.group(0)}”" if m else "ไม่พบข้อความแฝง")
    outs = [x["outcome"] for x in out]
    overall = FAIL if FAIL in outs else REVIEW if REVIEW in outs else PASS
    return {"overall": overall, "rules": out, "counts": {k: outs.count(k) for k in (PASS, REVIEW, FAIL, NA)}}
