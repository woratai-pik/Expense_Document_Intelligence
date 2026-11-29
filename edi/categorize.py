"""Keyword categoriser — a transparent cross-check on the AI's category (and the baseline's only method)."""
from __future__ import annotations

from typing import Optional

KEYWORDS: dict[str, list[str]] = {
    "mobility": ["น้ำมัน", "ดีเซล", "แก๊สโซฮอล์", "เบนซิน", "ปั๊ม", "ptt", "บางจาก", "shell", "caltex", "esso",
                 "ทางด่วน", "มอเตอร์เวย์", "easy pass", "m-flow", "ที่จอดรถ", "ค่าจอด", "parking", "taxi",
                 "แท็กซี่", "grab", "bolt", "lineman taxi"],
    "client_entertainment": ["ร้านอาหาร", "อาหาร", "เครื่องดื่ม", "กาแฟ", "coffee", "cafe", "คาเฟ่", "restaurant",
                             "บุฟเฟ่ต์", "ชาบู", "สุกี้", "ของขวัญ", "กระเช้า", "gift", "ภัตตาคาร"],
    "accommodation": ["โรงแรม", "hotel", "รีสอร์ท", "resort", "ที่พัก", "เกสต์เฮาส์", "guesthouse", "ห้องพัก",
                      "hostel"],
    "not_reimbursable": ["โทรศัพท์", "มือถือ", "ค่าบริการรายเดือน", "true move", "dtac", "ไปรษณีย์",
                         "ขนส่ง", "พัสดุ", "kerry", "flash express", "j&t"],
}


def keyword_category(seller_name: Optional[str], items: list[str] | None = None,
                     raw_text: Optional[str] = None) -> Optional[str]:
    text = " ".join([seller_name or "", *(items or [])]).lower()
    if not text.strip() and raw_text:
        text = raw_text.lower()
    scores = {c: sum(1 for k in kws if k in text) for c, kws in KEYWORDS.items()}
    best = max(scores, key=lambda c: scores[c])
    return best if scores[best] > 0 else None
