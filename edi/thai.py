"""Thai-specific helpers: tax-ID checksum, name normalisation, dates, provinces."""
from __future__ import annotations

import re
import unicodedata
from datetime import date
from difflib import SequenceMatcher
from typing import Optional

THAI_DIGITS = str.maketrans("๐๑๒๓๔๕๖๗๘๙", "0123456789")


def digits_only(value: Optional[str]) -> str:
    if not value:
        return ""
    return re.sub(r"\D", "", str(value).translate(THAI_DIGITS))


def tax_id_checksum_ok(tax_id: str) -> bool:
    """Thai 13-digit tax ID / citizen ID checksum (mod 11)."""
    d = digits_only(tax_id)
    if len(d) != 13:
        return False
    s = sum(int(d[i]) * (13 - i) for i in range(12))
    return (11 - s % 11) % 10 == int(d[12])


def make_valid_tax_id(prefix12: str) -> str:
    """Append the correct check digit to a 12-digit prefix (used by the dataset generator)."""
    assert len(prefix12) == 12 and prefix12.isdigit()
    s = sum(int(prefix12[i]) * (13 - i) for i in range(12))
    return prefix12 + str((11 - s % 11) % 10)


_NAME_NOISE = [
    "บริษัท", "บจก.", "บจก", "จำกัด", "(มหาชน)", "มหาชน", "ห้างหุ้นส่วนจำกัด", "หจก.", "หจก",
    "สำนักงานใหญ่", "สาขา", "co.,ltd.", "co., ltd.", "co.,ltd", "company limited", "limited", "ltd", "public",
]


def normalize_company(name: Optional[str]) -> str:
    if not name:
        return ""
    s = unicodedata.normalize("NFC", name).replace("\u0e4d\u0e32", "\u0e33").lower()
    for w in _NAME_NOISE:
        s = s.replace(w, " ")
    s = re.sub(r"[\s\.\,\(\)\-–_/\"'“”]+", "", s)
    return s


def similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def parse_iso_date(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    try:
        y, m, d = (int(x) for x in value[:10].split("-"))
        if y > 2400:  # Buddhist year slipped through
            y -= 543
        return date(y, m, d)
    except (ValueError, TypeError):
        return None


PROVINCES = [
    "กรุงเทพมหานคร", "กระบี่", "กาญจนบุรี", "กาฬสินธุ์", "กำแพงเพชร", "ขอนแก่น", "จันทบุรี", "ฉะเชิงเทรา",
    "ชลบุรี", "ชัยนาท", "ชัยภูมิ", "ชุมพร", "เชียงราย", "เชียงใหม่", "ตรัง", "ตราด", "ตาก", "นครนายก",
    "นครปฐม", "นครพนม", "นครราชสีมา", "นครศรีธรรมราช", "นครสวรรค์", "นนทบุรี", "นราธิวาส", "น่าน",
    "บึงกาฬ", "บุรีรัมย์", "ปทุมธานี", "ประจวบคีรีขันธ์", "ปราจีนบุรี", "ปัตตานี", "พระนครศรีอยุธยา",
    "พะเยา", "พังงา", "พัทลุง", "พิจิตร", "พิษณุโลก", "เพชรบุรี", "เพชรบูรณ์", "แพร่", "ภูเก็ต",
    "มหาสารคาม", "มุกดาหาร", "แม่ฮ่องสอน", "ยโสธร", "ยะลา", "ร้อยเอ็ด", "ระนอง", "ระยอง", "ราชบุรี",
    "ลพบุรี", "ลำปาง", "ลำพูน", "เลย", "ศรีสะเกษ", "สกลนคร", "สงขลา", "สตูล", "สมุทรปราการ",
    "สมุทรสงคราม", "สมุทรสาคร", "สระแก้ว", "สระบุรี", "สิงห์บุรี", "สุโขทัย", "สุพรรณบุรี",
    "สุราษฎร์ธานี", "สุรินทร์", "หนองคาย", "หนองบัวลำภู", "อ่างทอง", "อำนาจเจริญ", "อุดรธานี",
    "อุตรดิตถ์", "อุทัยธานี", "อุบลราชธานี",
]
_BKK_ALIASES = ["กรุงเทพ", "กทม", "bangkok"]


def find_province(address: Optional[str]) -> Optional[str]:
    if not address:
        return None
    low = address.lower()
    for a in _BKK_ALIASES:
        if a in low:
            return "กรุงเทพมหานคร"
    for p in PROVINCES:
        if p in address:
            return p
    return None


def address_complete(address: Optional[str]) -> tuple[bool, list[str]]:
    """Light structural check of a Thai address. Returns (ok, missing_parts)."""
    if not address or len(address.strip()) < 10:
        return False, ["ที่อยู่ทั้งหมด"]
    missing = []
    if not re.search(r"\d", address):
        missing.append("เลขที่")
    if not find_province(address):
        missing.append("จังหวัด")
    if not re.search(r"\b\d{5}\b", address.translate(THAI_DIGITS)):
        missing.append("รหัสไปรษณีย์")
    return (len(missing) == 0), missing


TH_MONTHS = {"ม.ค.": 1, "ก.พ.": 2, "มี.ค.": 3, "เม.ย.": 4, "พ.ค.": 5, "มิ.ย.": 6, "ก.ค.": 7, "ส.ค.": 8, "ก.ย.": 9,
             "ต.ค.": 10, "พ.ย.": 11, "ธ.ค.": 12, "มกราคม": 1, "กุมภาพันธ์": 2, "มีนาคม": 3, "เมษายน": 4,
             "พฤษภาคม": 5, "มิถุนายน": 6, "กรกฎาคม": 7, "สิงหาคม": 8, "กันยายน": 9, "ตุลาคม": 10,
             "พฤศจิกายน": 11, "ธันวาคม": 12}


def parse_printed_date(text: Optional[str]) -> Optional[str]:
    """Convert a date as printed on a Thai receipt to ISO (Buddhist year → Gregorian).
    Done in code, not by the model: LLM year arithmetic is a known failure mode."""
    if not text:
        return None
    t = text.translate(THAI_DIGITS).strip()
    y = m = d = None
    if mt := re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", t):
        y, m, d = (int(x) for x in mt.groups())
    elif mt := re.search(r"(\d{1,2})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{2,4})", t):
        d, m, y = (int(x) for x in mt.groups())
    else:
        for name, num in sorted(TH_MONTHS.items(), key=lambda kv: -len(kv[0])):
            if name in t:
                mt = re.search(r"(\d{1,2})\D*" + re.escape(name) + r"\D*(\d{2,4})", t)
                if mt:
                    d, m, y = int(mt.group(1)), num, int(mt.group(2))
                break
    if y is None:
        return None
    if y < 100:  # two-digit year: assume Buddhist era 25xx (e.g. 69 → 2569)
        y += 2500
    if y > 2400:
        y -= 543
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        return None
