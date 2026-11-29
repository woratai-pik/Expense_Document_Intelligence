"""Step 1 — load the upload, check image quality, and prepare the image for the AI.

Quality problems are kept separate from content problems: this module only answers
"can a human/AI read this picture?", never "is the document correct?".
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageOps

# Thresholds are calibrated on the DEV split only (see eval/calibrate_quality.py).
THRESHOLDS: dict[str, float] = {
    "min_side_px": 600,          # shorter side below this → too small
    "blur_lapvar": 300.0,        # variance of Laplacian on a 1000px-wide gray image
    "dark_mean": 80.0,           # mean gray below → too dark
    "bright_mean": 248.0,        # mean gray above + low contrast → washed out
    "noise_sigma": 6.0,           # robust noise estimate
    "skew_deg": 3.0,             # |angle| above → warn
    "glare_frac": 0.015,         # saturated-blob fraction on a non-white paper
    "crop_ink_frac": 0.10,       # ink density in the outer border band
}

MESSAGES = {
    "low_resolution": ("block", "ความละเอียดภาพต่ำเกินไป", "ถ่ายใกล้ขึ้นหรือใช้กล้องความละเอียดสูงกว่าเดิม"),
    "blurry": ("block", "ภาพไม่ชัด (เบลอ)", "ถือกล้องให้นิ่ง แตะหน้าจอเพื่อโฟกัสที่ตัวหนังสือ แล้วถ่ายใหม่"),
    "too_dark": ("block", "ภาพมืดเกินไป", "ถ่ายในบริเวณที่มีแสงเพียงพอ หรือเปิดไฟแฟลช"),
    "washed_out": ("warn", "ภาพสว่างจ้าเกินไป", "หลีกเลี่ยงแสงแดดส่องตรง หรือลดความสว่าง"),
    "noisy": ("warn", "ภาพมีสัญญาณรบกวน (Noise) มาก", "ถ่ายในที่สว่างขึ้นเพื่อลด noise"),
    "skewed": ("warn", "ภาพเอียง", "วางเอกสารให้ตรงกับกรอบกล้อง (ระบบปรับให้ตรงอัตโนมัติแล้ว)"),
    "glare": ("warn", "พบแสงสะท้อนบนเอกสาร", "ปรับมุมถ่ายภาพเพื่อเลี่ยงแสงสะท้อนจากไฟหรือหน้าต่าง"),
    "cropped": ("warn", "ข้อมูลอาจถูกตัดขอบ", "ถ่ายให้เห็นเอกสารครบทั้ง 4 มุม"),
    "unreadable_file": ("block", "ไม่สามารถอ่านไฟล์ได้", "กรุณาอัปโหลดไฟล์ JPG, PNG หรือ PDF ใหม่"),
}


@dataclass
class QualityReport:
    passed: bool
    is_digital: bool
    metrics: dict[str, float] = field(default_factory=dict)
    issues: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"passed": self.passed, "is_digital": self.is_digital,
                "metrics": self.metrics, "issues": self.issues}

    def add(self, code: str) -> None:
        sev, msg, advice = MESSAGES[code]
        self.issues.append({"code": code, "severity": sev, "message": msg, "advice": advice})
        if sev == "block":
            self.passed = False


# ------------------------------------------------------------------ loading
def load_document(path: str | Path) -> tuple[np.ndarray, bool]:
    """Return (RGB uint8 array, is_digital). PDFs → first page rendered at 200 dpi."""
    path = Path(path)
    if path.suffix.lower() == ".pdf":
        import pymupdf
        with pymupdf.open(path) as doc:
            page = doc[0]
            has_text = bool(page.get_text().strip())
            pix = page.get_pixmap(dpi=200)
            img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        return np.array(img), has_text
    img = Image.open(path)
    img = ImageOps.exif_transpose(img).convert("RGB")
    return np.array(img), False


# ------------------------------------------------------------------ metrics
def _gray_resized(rgb: np.ndarray, width: int = 1000) -> np.ndarray:
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    if w != width:
        gray = cv2.resize(gray, (width, max(1, int(h * width / w))), interpolation=cv2.INTER_AREA)
    return gray


def blur_score(gray: np.ndarray) -> float:
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def noise_sigma(gray_full: np.ndarray) -> float:
    """Robust noise estimate on a full-resolution centre crop (downscaling would average noise away)."""
    h, w = gray_full.shape
    c = gray_full[max(0, h // 2 - 600):h // 2 + 600, max(0, w // 2 - 600):w // 2 + 600]
    resid = c.astype(np.float32) - cv2.medianBlur(c, 3).astype(np.float32)
    return float(np.median(np.abs(resid)) * 1.4826)


def skew_angle(gray: np.ndarray) -> float:
    """Projection-profile skew estimate in degrees (positive = counter-clockwise)."""
    small = cv2.resize(gray, (600, max(1, int(gray.shape[0] * 600 / gray.shape[1]))))
    ink = cv2.adaptiveThreshold(small, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 25, 15)
    h, w = ink.shape
    best, best_score = 0.0, -1.0
    for a in np.arange(-15, 15.5, 0.5):
        m = cv2.getRotationMatrix2D((w / 2, h / 2), a, 1.0)
        rot = cv2.warpAffine(ink, m, (w, h), flags=cv2.INTER_NEAREST)
        score = float(np.var(rot.sum(axis=1)))
        if score > best_score:
            best, best_score = float(a), score
    return -best


def glare_fraction(gray: np.ndarray) -> float:
    if float(np.median(gray)) >= 245:  # clean white / digital document — saturated pixels are just paper
        return 0.0
    sat = (gray >= 252).astype(np.uint8)
    sat = cv2.morphologyEx(sat, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    return float(sat.mean())


def crop_ink_fraction(gray: np.ndarray) -> float:
    ink = cv2.adaptiveThreshold(cv2.medianBlur(gray, 5), 1, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 25, 15)
    h, w = ink.shape
    b = max(4, int(min(h, w) * 0.015))
    bands = [ink[:b, :], ink[-b:, :], ink[:, :b], ink[:, -b:]]
    return float(max(x.mean() for x in bands))


def assess(rgb: np.ndarray, is_digital: bool) -> QualityReport:
    rep = QualityReport(passed=True, is_digital=is_digital)
    h, w = rgb.shape[:2]
    gray = _gray_resized(rgb)
    m = {
        "width": float(w), "height": float(h),
        "blur_lapvar": round(blur_score(gray), 1),
        "brightness": round(float(gray.mean()), 1),
        "contrast": round(float(gray.std()), 1),
        "noise_sigma": round(noise_sigma(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)), 2),
        "skew_deg": round(skew_angle(gray), 1),
        "glare_frac": round(glare_fraction(gray), 4),
        "crop_ink_frac": round(crop_ink_fraction(gray), 4),
    }
    rep.metrics = m
    t = THRESHOLDS
    if min(h, w) < t["min_side_px"]:
        rep.add("low_resolution")
    if is_digital:  # born-digital PDF: camera checks do not apply
        return rep
    if m["brightness"] < t["dark_mean"]:
        rep.add("too_dark")
    elif m["blur_lapvar"] < t["blur_lapvar"]:
        rep.add("blurry")
    if m["brightness"] > t["bright_mean"] and m["contrast"] < 25:
        rep.add("washed_out")
    if m["noise_sigma"] > t["noise_sigma"]:
        rep.add("noisy")
    if abs(m["skew_deg"]) > t["skew_deg"]:
        rep.add("skewed")
    if m["glare_frac"] > t["glare_frac"]:
        rep.add("glare")
    if m["crop_ink_frac"] > t["crop_ink_frac"]:
        rep.add("cropped")
    return rep


# ------------------------------------------------------------------ preparation
def prepare_for_ai(rgb: np.ndarray, skew_deg: float, max_side: int = 1600) -> bytes:
    """Deskew, gently normalise contrast and downscale → JPEG bytes sent to the AI.

    Downscaling to ≤1600px keeps image tokens (and cost) bounded.
    """
    img = rgb
    if abs(skew_deg) > 1.0:
        h, w = img.shape[:2]
        m = cv2.getRotationMatrix2D((w / 2, h / 2), -skew_deg, 1.0)
        img = cv2.warpAffine(img, m, (w, h), borderMode=cv2.BORDER_REPLICATE)
    lab = cv2.cvtColor(img, cv2.COLOR_RGB2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(8, 8)).apply(l)
    img = cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2RGB)
    pil = Image.fromarray(img)
    pil.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    pil.save(buf, format="JPEG", quality=88)
    return buf.getvalue()
