"""สกัดฟิลด์ด้วยกฎ + Normalize กฎต่อชนิดเอกสารอยู่ใน config/doc_types.json
ที่มา: D = จากเอกสาร, S = ระบบคำนวณ ไม่เดาฟิลด์ที่ไม่มีในเอกสาร"""
import re, json, os
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

CFG_PATH = os.path.join(os.path.dirname(__file__), "..", "config", "doc_types.json")
_cfg = None


def config():
    global _cfg
    if _cfg is None:
        with open(CFG_PATH, encoding="utf-8") as f:
            _cfg = json.load(f)
    return _cfg


THAI_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")
TH_MONTHS = {"ม.ค.": 1, "ก.พ.": 2, "มี.ค.": 3, "เม.ย.": 4, "พ.ค.": 5, "มิ.ย.": 6, "ก.ค.": 7, "ส.ค.": 8,
             "ก.ย.": 9, "ต.ค.": 10, "พ.ย.": 11, "ธ.ค.": 12,
             "มกราคม": 1, "กุมภาพันธ์": 2, "มีนาคม": 3, "เมษายน": 4, "พฤษภาคม": 5, "มิถุนายน": 6,
             "กรกฎาคม": 7, "สิงหาคม": 8, "กันยายน": 9, "ตุลาคม": 10, "พฤศจิกายน": 11, "ธันวาคม": 12}
EN_MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
NUM = r"-?\d[\d,]*\.\d{2}"


def money(s):
    try:
        return Decimal(s.replace(",", ""))
    except (InvalidOperation, AttributeError):
        return None


def _mk(y, mo, d):
    try:
        return date(y, mo, d)
    except ValueError:
        return None


def norm_date(s, today=None):
    """คืน (iso|None, ปฏิทิน 'BE'/'CE'/'AMBIGUOUS', raw, หมายเหตุ)
    ปี 4 หลัก > 2400 = พ.ศ. ปี 2 หลัก: ลองทั้ง พ.ศ.(25xx) และ ค.ศ.(20xx) เลือกอันที่อยู่ในช่วง 10 ปีย้อนหลัง–พรุ่งนี้
    ถ้าได้ไม่เท่ากับ 1 ตัวเลือก ไม่เดา (คืน AMBIGUOUS) เพื่อให้คนยืนยัน"""
    today = today or date.today()
    t = s.translate(THAI_DIGITS)
    m = re.search(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})", t)
    d = mo = y = None
    if m:
        d, mo, y = int(m[1]), int(m[2]), int(m[3])
    else:
        m = re.search(r"(\d{1,2})\s*([ก-ฺ.]+|[A-Za-z]{3,})\s*(\d{2,4})", t)
        if m:
            key = m[2]
            mo = TH_MONTHS.get(key) or EN_MONTHS.get(key[:3].lower())
            d, y = int(m[1]), int(m[3])
    if not (d and mo and y):
        return None
    raw = m[0]
    if y < 100:
        lo, hi = today - timedelta(days=3650), today + timedelta(days=1)
        cands = []
        for cal, yy in (("BE", 2500 + y - 543), ("CE", 2000 + y)):
            dt = _mk(yy, mo, d)
            if dt and lo <= dt <= hi:
                cands.append((dt, cal))
        if len(cands) == 1:
            return cands[0][0].isoformat(), cands[0][1], raw, "ปี 2 หลัก ตีความเป็น " + cands[0][1] + " ตามช่วงวันที่ที่สมเหตุสมผล ควรยืนยัน"
        return None if not cands else (None, "AMBIGUOUS", raw, "ปี 2 หลักตีความได้ทั้ง พ.ศ./ค.ศ. ต้องให้ผู้ตรวจยืนยัน")
    cal = "BE" if y > 2400 else "CE"
    dt = _mk(y - 543 if cal == "BE" else y, mo, d)
    return (dt.isoformat(), cal, raw, "") if dt else None


def tin_checksum_ok(tin):
    """checksum แบบเลขบัตรประชาชน 13 หลัก ยังไม่ยืนยันว่าใช้กับนิติบุคคลได้ จึงใช้เป็นคำเตือนเท่านั้น"""
    if not re.fullmatch(r"\d{13}", tin):
        return False
    s = sum(int(c) * (13 - i) for i, c in enumerate(tin[:12]))
    return (11 - s % 11) % 10 == int(tin[12])


def detect_type(text):
    cfg = config()
    low = text.lower()
    hits = {}
    for name, t in cfg["types"].items():
        hits[name] = sum(1 for p in t["detect"] if re.search(p, low, re.I))
    for name in cfg["priority"]:
        if hits.get(name, 0) >= cfg["types"][name].get("min_hits", 1):
            return name, hits
    # OCR ไทยมักทำสระ/วรรณยุกต์หายในหัวเอกสารตัวใหญ่ ลองเทียบแบบตัดเครื่องหมายเหนือ/ใต้บรรทัดออกทั้งสองฝั่ง
    sk = re.sub("[\u0e31\u0e33-\u0e3a\u0e47-\u0e4e]", "", low)
    if re.search(r"ภาษ.?อยางยอ|ภาษ.?อยาง.?ยอ", sk):
        return "abbreviated_tax_invoice", hits
    if re.search(r"กา?กบภาษ|ใบกากบ|เบกากบ", sk):
        return "full_tax_invoice", hits
    if re.search(r"เสร.?จ?รบเงน|เสรจรบเงน", sk):
        return "receipt", hits
    return None, hits


def _labels(doc_type):
    cfg = config()
    labels = {k: list(v) for k, v in cfg["labels"].items()}
    if doc_type:
        for k, v in cfg["types"][doc_type].get("labels", {}).items():
            labels[k] = list(v) + labels.get(k, []) if k == "total_amount" else list(v)
    return labels


_QTY_ROW = re.compile(r"^\s*\d+(?:\.\d+)?\s*[xX×*]\s*\d")


def amount_for(lines, patterns, summary_only=False, avoid=None, start=0):
    """หาบรรทัดที่ตรงป้าย แล้วเอาตัวเลขท้ายสุดบนบรรทัดนั้น ถ้าไม่มีตัวเลขดูบรรทัดถัดไป (ฟอร์มแบบตาราง)
    summary_only=True (ค่าบริการ/ส่วนลด): ข้ามบรรทัดที่เป็น 'รายการสินค้า' (มีจำนวน×ราคา×ยอด) เพราะชื่อรายการอาจซ้ำกับป้าย เช่น รายการ 'ค่าบริการ'"""
    for p in patterns:
        for i, l in enumerate(lines):
            if i < start:
                continue
            if re.search(p, l, re.I):
                if avoid and re.search(avoid, l, re.I):
                    continue  # เช่น บรรทัด 'ยอดก่อนภาษีมูลค่าเพิ่ม / Amount before VAT' มีคำว่า VAT แต่ไม่ใช่ยอด VAT
                nums = re.findall(NUM, l)
                if summary_only and (len(nums) >= 2 or _QTY_ROW.match(l)):
                    continue
                if not nums and i + 1 < len(lines):
                    if summary_only and _QTY_ROW.match(lines[i + 1]):
                        continue
                    nxt = lines[i + 1]
                    # ใช้บรรทัดถัดไปเฉพาะเมื่อเป็นแถวตัวเลขล้วน (ฟอร์มตาราง) ไม่ใช่แถวอื่นที่มีป้ายของมันเอง เช่น 'Total Paid 1,382.31'
                    nums = [] if re.search(r"[A-Za-z\u0e01-\u0e5b]{3,}", re.sub(r"บาท|thb", "", nxt, flags=re.I)) else re.findall(NUM, nxt)
                    if nums:
                        return money(nums[-1]), l + " | " + lines[i + 1]
                if nums:
                    return money(nums[-1]), l
    return None, None


_BANNER = re.compile(r"sample|ตัวอย่าง|ทดสอบ|not valid|ใบเสร็จ|ใบกำกับ|ใบเพิ่มหนี้|ใบลดหนี้|invoice|receipt|ต้นฉบับ|สำเนา", re.I)
_ADDR = re.compile(r"ถนน|ถ\.|แขวง|เขต|ซอย|หมู่|จังหวัด|กรุงเทพ|สาขา|โทร|tel|tax\s*id|เลขประจำตัว|เลขที่|วันที่|date|\bno\b", re.I)


def _thai_ratio(l):
    ch = [c for c in l if not c.isspace()]
    return sum("\u0e01" <= c <= "\u0e5b" for c in ch) / len(ch) if ch else 0


def _clean_name(name):
    """ตัดขยะจาก OCR ที่ต้น/ท้ายชื่อ: ตัดทุกอย่างหลังคำลงท้ายนิติบุคคล (Co., Ltd. / จำกัด) และตัดโทเคนสั้น ๆ/สัญลักษณ์แปลก ๆ ที่หัวชื่อ"""
    name = re.sub("น[\u0e49\u0e4d]{0,2}า(?=มัน)", "น\u0e49\u0e33", name)
    n = re.sub("([\u0e31\u0e34-\u0e3a\u0e47-\u0e4e])\\1+", r"\1", name).strip(" ,.;:|-_'\"")
    m = re.search(r"(?:co\s*\.?\s*,?\s*ltd\.?|company\s+limited|limited|จำกัด\s*\(มหาชน\)|\(มหาชน\)|จำกัด)", n, re.I)
    if m and m.end() >= 6:
        n = n[:m.end()]
    toks = n.split()
    while len(toks) > 2 and (len(toks[0]) == 1 or re.search(r"[=|~_\[\]{}<>]", toks[0]) or (len(toks[0]) == 2 and not toks[0].isupper() and re.fullmatch(r"[A-Za-z]{2}", toks[0]))):
        toks.pop(0)
    while len(toks) > 2 and re.fullmatch(r"[=|~_\-.,:;]+", toks[-1]):
        toks.pop()
    return " ".join(toks).strip(" ,;:|-_'\"")


def _is_title(l):
    """บรรทัดที่เป็นหัวเอกสาร แม้ OCR ทำสระหาย (บเสรจรบเงน = ใบเสร็จรับเงิน)"""
    sk = re.sub("[\u0e31\u0e33-\u0e3a\u0e47-\u0e4e]", "", l)
    return bool(re.search(r"เสร.?จ|ภาษ.?อยาง|กา?กบภาษ|ใบกากบ|เบกากบ|รบเงน|รับเงิน", sk)) or bool(re.match(r"\s*[(\[].*[)\]]\W*$", l))


def _seller_name(lines):
    """ชื่อผู้ขาย: 1) บรรทัดต้นเอกสารที่มี บริษัท/ร้าน/หจก  2) ไม่เช่นนั้นบรรทัดภาษาไทยแรกก่อนที่อยู่/เลขผู้เสียภาษี
    ที่ไม่ใช่ป้ายหัวเอกสาร (เป็นกฎประมาณการ ต้องวัดกับเอกสารจริง)"""
    head = lines[:10]
    for l in head:
        if re.search(r"บริษัท|บจก|หจก|ห้างหุ้นส่วน|ร้าน|co\.?,?\s*ltd", l, re.I) and not _BANNER.search(l):
            k = re.search(r"บริษัท|บจก|หจก|ห้างหุ้นส่วน|ร้าน", l)
            return re.sub(r"\s{2,}", " ", l[k.start():] if k else l)  # ตัดขยะ OCR หน้าคำว่า บริษัท/ร้าน
    for l in head:
        if _ADDR.search(l) and re.search(r"เลขประจำตัว|tax\s*id|ถนน|แขวง", l, re.I):
            break
        if _BANNER.search(l) or _is_title(l) or re.search(r"\d|[:：]", l) or re.match(r"\s*(รายการ|จำนวน|ราคา|ลำดับ|ได้รับ|วันที่|เลขที่|ผู้รับ|ผู้จ่าย|หมายเหตุ)", l):
            continue
        if len(l.replace(" ", "")) >= 4 and _thai_ratio(l) >= 0.8:
            return l
    return None


def extract(text, header_text=""):
    cfg = config()
    text = re.sub("น[\u0e49\u0e4d]{0,2}า(?=มัน)", "น\u0e49\u0e33", text)  # น้ำมัน ที่ OCR ทำ ้/ำ หาย
    text = re.sub("([\u0e31\u0e34-\u0e3a\u0e47-\u0e4e])\\1+", r"\1", text)  # OCR ซ้ำวรรณยุกต์/สระ เช่น น้้ำมัน
    t = text.translate(THAI_DIGITS).replace("\u0e4d\u0e32", "\u0e33")  # OCR มักให้ นิคหิต+า แทน สระอำ
    t = re.sub(r"(\d),[ \t]+(\d{3}(?:\.\d{2})?)(?!\d)", r"\1,\2", t)  # OCR มักแทรกช่องว่างหลังจุลภาค "2, 670.00" ทำให้ได้ 670.00
    t = re.sub(r"(?<![\d.,])(\d{1,3})\.(\d{3}\.\d{2})(?!\d)", r"\1,\2", t)  # OCR อ่านจุลภาค 1,150.00 เป็น 1.150.00
    lines = [l.strip() for l in t.splitlines() if l.strip()]
    doc_type, hits = detect_type(t + "\n" + header_text.translate(THAI_DIGITS).replace("\u0e4d\u0e32", "\u0e33"))
    out = {"doc_type": doc_type, "fields": {}, "line_items": [], "warnings": []}
    F = out["fields"]

    def put(k, v, src="D", raw=None):
        if v is not None:
            F[k] = {"value": v, "source": src, "raw": raw}

    if doc_type:
        put("document_type", doc_type)
    else:
        out["warnings"].append("จำแนกชนิดเอกสารไม่ได้ ให้ผู้ตรวจเลือกชนิดเอง (ไม่เดา)")

    # เลขผู้เสียภาษี (13 หลัก ตัดขีด/ช่องว่าง) กำหนดผู้ขาย/ผู้ซื้อจากป้ายและตำแหน่งเทียบบรรทัด "ลูกค้า/Customer"
    cust_idx = next((i for i, l in enumerate(lines) if re.search(r"ผู้ซื้อ|ลูกค้า|customer|sold to", l, re.I)), None)
    TIN_RE = re.compile(r"(?<!\d)(\d{13}|\d[- ]?\d{4}[- ]?\d{5}[- ]?\d{2}[- ]?\d)(?!\d)")
    for i, l in enumerate(lines):
        for m in TIN_RE.finditer(l):
            d = re.sub(r"\D", "", m[1])
            if len(d) != 13:
                continue
            labelled_seller = bool(re.search(r"เลขประจำตัว", l)) and (cust_idx is None or i < cust_idx)
            is_buyer = cust_idx is not None and i >= cust_idx and not labelled_seller
            key = "buyer_tax_id" if is_buyer else "seller_tax_id"
            if key not in F:
                put(key, d)
    if "seller_tax_id" in F and not tin_checksum_ok(F["seller_tax_id"]["value"]):
        out["warnings"].append("เลขผู้เสียภาษีผู้ขายไม่ผ่านการตรวจ checksum (เป็นคำเตือน อาจอ่าน OCR ผิดหรือเป็นเลขนิติบุคคล)")

    labels = _labels(doc_type)
    # เลขที่เอกสาร
    t_noaddr = re.sub(r"เลขที่\s*\d[\d/\-]*(?=\s*(?:ถนน|ถ\.|ซอย|หมู่|แขวง|แยก|ตำบล|ต\.|soi|road))", " ", t)  # ตัด 'เลขที่ 99/18 ถนน...' (ที่อยู่) ออก ไม่ใช่เลขที่เอกสาร
    for p in labels["document_no"]:
        m = re.search(p + r"[\s.)|:：/@#*]*(?=[A-Za-z0-9\-/]*\d)([A-Za-z0-9][A-Za-z0-9\-/]{2,})", t_noaddr, re.I)
        if m:
            put("document_no", m[m.lastindex]); break
    if "document_no" not in F:
        # ฟอร์มตาราง: ป้าย 'เลขที่เอกสาร/Document No.' อยู่บรรทัดหนึ่ง ค่าไปอยู่ 1-2 บรรทัดถัดไป ปนกับข้อความอื่น
        for i, l in enumerate(lines):
            if re.search(r"เลขที่เอกสาร|document\s*no|เลขที่ใบกำกับ|invoice\s*no|เลขที่ใบเสร็จ|receipt\s*no", l, re.I):
                mm = next((re.search(r"(?<![A-Za-z0-9])([A-Z]{2,6}[-/]?\d{3,}(?:[-/][A-Za-z0-9]+)*)", x) for x in lines[i:i + 3] if re.search(r"(?<![A-Za-z0-9])[A-Z]{2,6}[-/]?\d{3,}", x)), None)
                if mm:
                    put("document_no", mm[1]); break
    m = re.search(r"อ้างถึงใบกำกับภาษีเลขที่\s*[:：]?\s*([A-Za-z0-9][A-Za-z0-9\-/]{2,})", t)
    if m:
        put("reference_invoice_no", m[1])
    # ชื่อผู้ขาย / ผู้ซื้อ
    seller = _seller_name(lines)
    if seller:
        seller = _clean_name(seller)
    if seller:
        put("seller_name", seller)
    for l in lines:
        m = re.search(r"(?:ชื่อบริษัท|ชื่อผู้ซื้อ(?:\s*/\s*buyer)?|buyer)\s*[:：]\s*(.+)", l, re.I) or (None if re.search(r"ข้อมูลผู้ซื้อ", l) else re.search(r"(?:ผู้ซื้อ|ลูกค้า|customers?|ชื่อลูกค้า|sold to)\s*[:：]?\s*(.+)", l, re.I))
        if m and not re.fullmatch(r"[\d\- ]+", m[1].strip()) and not re.search(r"^(?:/|customers?)", m[1].strip(), re.I):
            bn = re.split(r"\s{3,}", m[1].strip())[0]
            if len(re.sub(r"[\W_]", "", bn)) >= 3:
                put("buyer_name", bn)
                break
    # วันที่
    for l in lines:
        if re.search(r"วันที่|date|\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}", l, re.I):
            nd = norm_date(l)
            if nd:
                iso, cal, raw, note = nd
                if iso:
                    put("issue_date", iso, raw=raw); F["issue_date"]["calendar"] = cal
                if note:
                    out["warnings"].append(f"วันที่ '{raw}': {note}")
                break

    # ยอดเงิน: เก็บ 'ค่าในเอกสาร' เท่านั้น ไม่สมมติ VAT 7%
    for key, pats in labels.items():
        if key in ("document_no", "reference_invoice_no"):
            continue
        start = 0
        if key == "service_charge":
            # ค่าบริการที่อยู่ 'ก่อน' บรรทัดรวมเป็นเงิน คือรายการสินค้า (เช่นโรงแรม) ไม่ใช่ค่าบริการท้ายบิล
            sub_pat = "|".join(labels.get("subtotal", [])[:4])
            start = next((i + 1 for i, l in enumerate(lines) if sub_pat and re.search(sub_pat, l, re.I) and re.search(NUM, l)), 0)
        v, raw = amount_for(lines, pats, start=start, summary_only=key in ("service_charge", "discount_amount"), avoid=(r"ก[่อ]*น\s*ภาษ|ก[่อ]*น\s*vat|before|รวม(?!\s*(?:ภาษี|vat))|total(?!\s*vat)" if key == "vat_amount" else None))
        put(key, str(v) if v is not None else None, raw=raw)
    # ส่วนลด: ถ้ามีบรรทัด 'ยอดหลังหักส่วนลด' ใช้ตรวจ/แก้ค่าส่วนลดที่ OCR อาจอ่านผิด (เช่น -25.00 อ่านเป็น 228.00)
    aft, _ = amount_for(lines, [r"หลังหัก", r"after\s*discount"])
    if aft is not None and "subtotal" in F and "discount_amount" in F:
        sub_v, dis_v = money(F["subtotal"]["value"]), money(F["discount_amount"]["value"])
        if sub_v is not None and dis_v is not None and abs(abs(dis_v) - (sub_v - aft)) > Decimal("0.01") and Decimal("0") < sub_v - aft < sub_v:
            out["warnings"].append(f"ส่วนลดที่อ่านได้ {dis_v} ไม่ตรงกับ (รวมเป็นเงิน − ยอดหลังหักส่วนลด) ใช้ค่าที่คำนวณได้ {sub_v - aft} กรุณาตรวจกับต้นฉบับ")
            put("discount_amount", str(sub_v - aft), raw="คำนวณจากยอดหลังหักส่วนลด")
    # ยอดก่อน VAT + VAT ต้องเท่ายอดรวม: ถ้า VAT ที่ OCR อ่านได้ (เช่น 14.07 → 44.07) ขัดกับ (ยอดรวม − ยอดก่อน VAT) ให้ใช้ค่าที่คำนวณและแจ้งเตือน
    base, _ = amount_for(lines, [r"ก่อน\s*v[a-z]{2}", r"ก่อนภาษี", r"before\s*v[a-z]{2}"])
    if base is not None and "total_amount" in F and "vat_amount" in F:
        tot_v, vat_v = money(F["total_amount"]["value"]), money(F["vat_amount"]["value"])
        if tot_v is not None and vat_v is not None and abs(base + vat_v - tot_v) > Decimal("0.01") and Decimal("0") < tot_v - base < tot_v * Decimal("0.15") \
                and abs(vat_v - base * Decimal("0.07")) > Decimal("0.5") and abs((tot_v - base) - base * Decimal("0.07")) <= Decimal("0.5"):
            # เปลี่ยนเฉพาะเมื่อ VAT ที่อ่านได้ไม่ตรง 7% ของยอดก่อน VAT แต่ค่าที่คำนวณตรง (= OCR อ่านตัวเลขผิด) ถ้า VAT ตรง 7% อยู่แล้วแต่ยอดรวมไม่ลงตัว แปลว่าใบผิดจริง ไม่แก้ทับ
            out["warnings"].append(f"VAT ที่อ่านได้ {vat_v} ไม่ตรงกับ (ยอดรวม − ยอดก่อน VAT) ใช้ค่าที่คำนวณได้ {tot_v - base} กรุณาตรวจกับต้นฉบับ")
            put("vat_amount", str(tot_v - base), raw="คำนวณจากยอดรวม − ยอดก่อน VAT")
    m = re.search(r"(?:vat|ภาษีมูลค่าเพิ่ม)[^\n]*?(\d{1,2}(?:\.\d+)?)\s*%", t, re.I)
    if m:
        put("vat_rate_on_document", m[1], raw=m[0])
        # OCR มักอ่าน '7%' เป็น '1%' หรือ '71%' ถ้าอัตราที่อ่านได้ไม่ใช่ 0/7 แต่ยอด VAT ตรงกับ 7% ของยอดก่อนภาษีพอดี ให้ถือว่าเป็น 7%
        try:
            rate_v = Decimal(m[1])
            if rate_v not in (Decimal(0), Decimal(7)) and "subtotal" in F and "vat_amount" in F:
                sub_v, vat_v = money(F["subtotal"]["value"]), money(F["vat_amount"]["value"])
                if sub_v and vat_v is not None and abs(vat_v - sub_v * Decimal("0.07")) <= Decimal("0.05"):
                    put("vat_rate_on_document", "7", raw=f"OCR อ่านอัตรา '{m[1]}%' ไม่ชัด ยอด VAT ตรงกับ 7% ของยอดก่อนภาษี")
        except (InvalidOperation, TypeError):
            pass
    if re.search(cfg["vat_included_pattern"], t, re.I):
        put("vat_included", "yes", raw="พบข้อความระบุว่าราคารวม VAT")

    # รายการสินค้า
    skip_words = "|".join(p for ps in labels.values() for p in ps if not p.startswith("(?<") and p not in ("\\(1\\)", "\\(2\\)"))
    skip = re.compile(r"(?<![\u0e01-\u0e3a])รวม|total|vat|ภาษี|ส่วนลด|discount|เลขที่|วันที่|tax|สุทธิ|ยอด|เลขประจำตัว|ค่าบริการ|service|ชำระ|payment|card|visa|cash|เงินสด|เงินทอน|change|คะแนน|points?|auth|promptpay|" + skip_words, re.I)
    if doc_type != "debit_credit_note":
        qline = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*[xX×%*]?\s+(" + NUM + r")\s+(" + NUM + r")\s*$")
        for i, l in enumerate(lines):
            nums = re.findall(NUM, l)
            looks_item = bool(re.search(r"ค่าบริการ|service|ส่วนลด|discount", l, re.I)) and len(nums) >= 2 and not re.search(r"รวม|total|vat|ภาษี|สุทธิ", l, re.I)
            if skip.search(l) and not looks_item:
                continue
            if not nums:
                continue
            amt = money(nums[-1])
            unit = money(nums[-2]) if len(nums) >= 2 else None
            qty = None
            mline = qline.match(l)
            munit = re.search(r"\s(\d+(?:\.\d+)?)\s+[^\d\s][^\d]{0,24}?\s+(" + NUM + r")\s+(" + NUM + r")\s*$", l)  # จำนวน หน่วย ราคา/หน่วย ยอด
            if munit and not mline:
                desc = re.sub(r"^\s*\d+[.)]?\s+", "", l[:munit.start()]).strip(" -:./")
                qty, unit, amt = Decimal(munit[1]), money(munit[2]), money(munit[3])
                if len(desc) >= 2:
                    if unit and abs(qty * unit - amt) > Decimal("0.05") + abs(qty) * Decimal("0.005"):
                        q2 = amt / unit  # จำนวนที่อ่านได้อาจเป็นตัวเลขในชื่อสินค้า (เช่น 'A4 80 แกรม') ถ้า ยอด÷ราคา เป็นจำนวนเต็มพอดี ใช้ค่านั้น
                        if q2 > 0 and q2 == q2.to_integral_value():
                            qty = q2.to_integral_value()
                    if abs(qty * unit - amt) > Decimal("0.05") + abs(qty) * Decimal("0.005"):
                        out["warnings"].append(f"รายการ '{desc}': qty×unit_price ไม่เท่ายอด")
                    out["line_items"].append({"description": desc, "qty": str(qty), "unit_price": str(unit), "line_amount": str(amt)})
                continue
            if mline and i > 0 and not re.search(NUM, lines[i - 1]) and (not skip.search(lines[i - 1]) or re.fullmatch(r"\s*(?:ค่าบริการ|service)\s*", lines[i - 1], re.I)):
                # รูปแบบ POS: ชื่อสินค้าอยู่บรรทัดก่อนหน้า, บรรทัดนี้คือ "จำนวน x ราคา  ยอด"
                desc, qty, unit = lines[i - 1].strip(" -:."), Decimal(mline[1]), money(mline[2])
            else:
                mq = re.search(r"\s(\d+\.\d{3}|\d+(?:\.\d+)?)\s*[xX×%*]?\s+" + NUM + r"(?!\d)", l) if unit is not None else None
                qty = Decimal(mq[1]) if mq else None
                desc = l[:mq.start()] if mq else re.split(NUM, l)[0]
                desc = re.sub(r"^\s*\d+[.)]?\s+", "", desc).strip(" -:.")
            if len(desc) >= 2 and amt is not None:
                if qty is not None and unit is not None and unit != 0 and mline is None and abs(qty * unit - amt) > Decimal("0.05") + abs(qty) * Decimal("0.005"):
                    # แบบตารางที่คอลัมน์จำนวนอ่านไม่ได้/ปนกับชื่อสินค้า (เช่น 'A4 80 แกรม'): ถ้า ยอด÷ราคาต่อหน่วย ได้จำนวนเต็มพอดี ให้ใช้เป็นจำนวน แทนการเดาเลขจากชื่อสินค้า
                    q2 = amt / unit
                    if q2 > 0 and q2 == q2.to_integral_value():
                        qty = q2.to_integral_value()
                if qty is not None and unit is not None and abs(qty * unit - amt) > Decimal("0.05") + abs(qty) * Decimal("0.005"):
                    out["warnings"].append(f"รายการ '{desc}': qty×unit_price ไม่เท่ายอด")
                out["line_items"].append({"description": desc, "qty": str(qty) if qty is not None else None,
                                          "unit_price": str(unit) if unit is not None else None, "line_amount": str(amt)})
    # ยอดรายการที่ OCR อ่านผิด: ถ้าผลรวมรายการไม่ตรง subtotal แต่แก้ 1 รายการเป็น จำนวน×ราคา แล้วผลรวมตรงพอดี ให้แก้และแจ้งไว้
    if "subtotal" in F and len(out["line_items"]) >= 2:
        sub_v = money(F["subtotal"]["value"])
        try:
            amts = [Decimal(i["line_amount"]) for i in out["line_items"]]
            if sub_v is not None and abs(sum(amts) - sub_v) > Decimal("0.05"):
                for k, it in enumerate(out["line_items"]):
                    if it.get("qty") and it.get("unit_price"):
                        calc = (Decimal(it["qty"]) * Decimal(it["unit_price"])).quantize(Decimal("0.01"))
                        if abs(calc - amts[k]) > Decimal("0.05") and abs(sum(amts) - amts[k] + calc - sub_v) <= Decimal("0.05"):
                            out["warnings"] = [w for w in out["warnings"] if f"'{it['description']}'" not in w]
                            out["warnings"].append(f"รายการ '{it['description']}': OCR อ่านยอด {amts[k]} แต่ จำนวน×ราคา = {calc} และทำให้ผลรวมตรง subtotal จึงใช้ {calc} (ตรวจกับต้นฉบับ)")
                            it["line_amount"] = str(calc)
                            break
        except (InvalidOperation, TypeError):
            pass
    return out


def finalize_totals(out):
    """เรียกหลังรวมผลหลายรอบ OCR แล้ว: ถ้าไม่พบยอดสุทธิ ใช้ 'รวมเป็นเงิน' เมื่อใบไม่มี VAT/ส่วนลด/ค่าบริการแยก หรือแจ้งยอดที่คำนวณได้ให้ผู้ใช้กรอกเอง (ไม่ใส่ค่าเอง)"""
    F = out["fields"]
    if "total_amount" in F or "subtotal" not in F:
        return out
    vat_mentioned = "vat_amount" in F or "vat_rate_on_document" in F or "vat_included" in F
    if not any(k in F for k in ("vat_amount", "discount_amount", "service_charge")) and (not vat_mentioned or "vat_included" in F):
        F["total_amount"] = {"value": F["subtotal"]["value"], "source": "D", "raw": "ใช้ 'รวมเป็นเงิน' เป็นยอดสุทธิ (ใบนี้ไม่มีบรรทัดยอดสุทธิแยก)"}
    elif "vat_amount" in F:
        try:
            c = money(F["subtotal"]["value"]) - abs(money(F["discount_amount"]["value"]) if "discount_amount" in F else Decimal(0)) + (money(F["service_charge"]["value"]) if "service_charge" in F else Decimal(0)) + money(F["vat_amount"]["value"])
            out["warnings"].append(f"อ่านยอดสุทธิไม่ได้ (ภาพไม่ชัด/ตัวอักษรขาวบนพื้นเข้ม) ระบบคำนวณจากรายการได้ {c} กรุณากรอกยอดสุทธิจากต้นฉบับ")
        except (TypeError, InvalidOperation):
            pass
    return out
