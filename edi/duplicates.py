"""Layered duplicate detection.

1. exact_file   — same SHA-256 of the uploaded bytes                    → FAIL
2. same_fields  — same seller tax ID + invoice no. + date + total       → FAIL
3. near_fields  — same seller tax ID + date + total, invoice no. differs
                  by ≤2 characters (likely an OCR misread)              → REVIEW
4. similar_image— perceptual hash distance ≤ PHASH_MAX *and* same total or seller → REVIEW
                  (pHash alone false-alarms on different receipts from the same shop template)

A file hash alone is never enough: re-photographing the same paper gives new bytes.
"""
from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Iterable, Optional

import imagehash
import numpy as np
from PIL import Image

from .thai import digits_only

PHASH_MAX = 8


@dataclass
class Fingerprint:
    receipt_id: Optional[int]
    sha256: str
    phash: Optional[str]
    seller_tax_id: Optional[str]
    invoice_number: Optional[str]
    invoice_date: Optional[str]
    total_amount: Optional[float]


def compute_phash(rgb: np.ndarray) -> str:
    return str(imagehash.phash(Image.fromarray(rgb), hash_size=8))


def _norm_inv(v: Optional[str]) -> str:
    return "".join(ch for ch in (v or "").upper() if ch.isalnum())


def dedup_key(seller_tax_id: Optional[str], invoice_number: Optional[str], invoice_date: Optional[str],
              total: Optional[float]) -> Optional[str]:
    s, i = digits_only(seller_tax_id), _norm_inv(invoice_number)
    if not (s and i and invoice_date and total is not None):
        return None
    return f"{s}|{i}|{invoice_date}|{total:.2f}"


def _edit_close(a: str, b: str) -> bool:
    if not a or not b or abs(len(a) - len(b)) > 2:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 2
    return SequenceMatcher(None, a, b).ratio() >= 0.85


def find_duplicate(new: Fingerprint, existing: Iterable[Fingerprint]) -> dict[str, Any]:
    new_key = dedup_key(new.seller_tax_id, new.invoice_number, new.invoice_date, new.total_amount)
    best: Optional[dict[str, Any]] = None
    rank = {"exact_file": 4, "same_fields": 3, "near_fields": 2, "similar_image": 1}

    def consider(level: str, fp: Fingerprint, reason: str, **extra):
        nonlocal best
        if best is None or rank[level] > rank[best["level"]]:
            best = {"level": level, "match_receipt_id": fp.receipt_id, "reason": reason, **extra}

    nh = imagehash.hex_to_hash(new.phash) if new.phash else None
    for fp in existing:
        if fp.receipt_id is not None and fp.receipt_id == new.receipt_id:
            continue
        if fp.sha256 == new.sha256:
            consider("exact_file", fp, "ไฟล์เดียวกันทุกไบต์")
            continue
        key = dedup_key(fp.seller_tax_id, fp.invoice_number, fp.invoice_date, fp.total_amount)
        if new_key and key == new_key:
            consider("same_fields", fp, "เลขผู้ขาย + เลขที่ใบกำกับ + วันที่ + ยอดเงิน ตรงกัน")
            continue
        if (new.seller_tax_id and digits_only(fp.seller_tax_id) == digits_only(new.seller_tax_id)
                and fp.invoice_date == new.invoice_date and fp.total_amount is not None
                and new.total_amount is not None and abs(fp.total_amount - new.total_amount) < 0.01
                and _edit_close(_norm_inv(fp.invoice_number), _norm_inv(new.invoice_number))):
            consider("near_fields", fp, "ผู้ขาย/วันที่/ยอดตรงกัน และเลขที่ใบกำกับต่างกันเล็กน้อย (อาจอ่านผิด)")
            continue
        if nh is not None and fp.phash:
            dist = nh - imagehash.hex_to_hash(fp.phash)
            # pHash alone confuses different receipts printed from the same template, so it only
            # counts when at least one business field also matches.
            same_amount = (fp.total_amount is not None and new.total_amount is not None
                           and abs(fp.total_amount - new.total_amount) < 0.01)
            same_seller = bool(new.seller_tax_id) and digits_only(fp.seller_tax_id) == digits_only(new.seller_tax_id)
            if dist <= PHASH_MAX and (same_amount or same_seller):
                consider("similar_image", fp, f"ภาพคล้ายกันมาก (pHash distance {dist})", phash_distance=int(dist))
    if best:
        return best
    return {"level": "none", "insufficient": new_key is None}
