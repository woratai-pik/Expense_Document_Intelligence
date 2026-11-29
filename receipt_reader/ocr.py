"""OCR ในเครื่อง (Tesseract tha+eng) พร้อม preprocessing"""
import re
import difflib
import collections
import re
import cv2, numpy as np, pytesseract
from PIL import Image


def load_images(path):
    if path.lower().endswith(".pdf"):
        import subprocess, tempfile, glob, os
        d = tempfile.mkdtemp()
        subprocess.run(["pdftoppm", "-r", "250", "-png", path, os.path.join(d, "p")], check=True)
        return [cv2.imread(f) for f in sorted(glob.glob(os.path.join(d, "p*.png")))]
    img = cv2.imread(path)
    if img is None:
        raise ValueError(f"อ่านไฟล์ภาพไม่ได้: {path}")
    return [rectify(img)]


def _order(pts):
    pts = pts.reshape(4, 2).astype("float32")
    s, d = pts.sum(1), np.diff(pts, axis=1).ravel()
    return np.array([pts[s.argmin()], pts[d.argmin()], pts[s.argmax()], pts[d.argmax()]], dtype="float32")  # ซ้ายบน ขวาบน ขวาล่าง ซ้ายล่าง


def rectify(img):
    """ภาพถ่าย: หาใบเสร็จ (พื้นที่สว่างผืนใหญ่) ตัดพื้นหลังออกและดัดมุมมองให้ตรง ถ้าหาไม่เจอหรือภาพเต็มกรอบอยู่แล้วคืนภาพเดิม"""
    try:
        H, W = img.shape[:2]
        sc = 800.0 / max(H, W)
        sm = cv2.resize(img, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA)
        g = cv2.GaussianBlur(cv2.cvtColor(sm, cv2.COLOR_BGR2GRAY), (7, 7), 0)
        _, m = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (25, 25)))
        cs, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not cs:
            return img
        c = max(cs, key=cv2.contourArea)
        frac = cv2.contourArea(c) / float(sm.shape[0] * sm.shape[1])
        if frac < 0.15 or frac > 0.92:
            return img
        quad = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
        if len(quad) != 4:
            quad = cv2.boxPoints(cv2.minAreaRect(c))
        q = _order(quad) / sc
        w = int(max(np.linalg.norm(q[0] - q[1]), np.linalg.norm(q[3] - q[2])))
        h = int(max(np.linalg.norm(q[0] - q[3]), np.linalg.norm(q[1] - q[2])))
        if w < 200 or h < 200:
            return img
        M = cv2.getPerspectiveTransform(q, np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype="float32"))
        out = cv2.warpPerspective(img, M, (w, h), flags=cv2.INTER_CUBIC)
        if w > h * 1.1 and frac < 0.92:  # ใบเสร็จตั้งตรงควรสูงกว่ากว้าง ถ้าได้แนวนอนให้ถือว่าจับผิด
            return img
        return out
    except Exception:
        return img


def _gray(img):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    if g.shape[1] < 1400:  # ขยายภาพเล็กเพื่อให้ OCR อ่านง่ายขึ้น
        s = 1400 / g.shape[1]
        g = cv2.resize(g, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC)
    return g


def preprocess(img):
    g = cv2.fastNlMeansDenoising(_gray(img), None, 10)
    return cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 15)


def _strip_rules(g, p):
    """ลบเส้นตาราง/เส้นขอบยาวต่อเนื่อง (ใบเสร็จแบบฟอร์มมีกรอบตาราง) ที่ทำให้ Tesseract ข้ามทั้งตารางไป
    เส้นประของสลิปความร้อนมีช่องว่าง จึงไม่ถูกลบ ลบเฉพาะเส้นที่ยาว >= 12% ของความกว้าง/สูงภาพ"""
    try:
        bw = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
        H, W = bw.shape
        hk = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (max(40, int(W * 0.12)), 1)))
        vk = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(40, int(H * 0.12)))))
        m = cv2.bitwise_or(hk, vk)
        if int(m.sum() // 255) < 0.0005 * H * W:
            return p
        out = p.copy()
        out[m > 0] = 255
        return out
    except Exception:
        return p


def _binarize(img, mode, strip=False):
    g = _gray(img)
    if mode == "gray":
        p = g
    elif mode == "otsu":
        p = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    else:
        p = preprocess(img)
    return _strip_rules(g, p) if strip else p


def ocr_image(img, lang="tha+eng", mode="adaptive", strip=False):
    """คืน (ข้อความ, รายการคำพร้อม confidence และตำแหน่ง) mode = adaptive | gray | otsu (เตรียมภาพต่างกัน)"""
    p = _binarize(img, mode, strip)
    cfg = "--psm 6"
    text = pytesseract.image_to_string(p, lang=lang, config=cfg)
    d = pytesseract.image_to_data(p, lang=lang, config=cfg, output_type=pytesseract.Output.DICT)
    words = [dict(text=t, conf=float(c), x=x, y=y, w=w, h=h, line=(b, pa, ln))
             for t, c, x, y, w, h, b, pa, ln in zip(d["text"], d["conf"], d["left"], d["top"], d["width"], d["height"],
                                                   d["block_num"], d["par_num"], d["line_num"])
             if t.strip() and float(c) >= 0]
    text = _reread_amounts(_gray(img), text, words)
    return text, words


_AMT_LABEL = re.compile(r"ยอด|รวม|total|vat|ภาษี|สุทธิ|ก่อน|ส่วนลด|discount|tax|วม|ทธิ|สท", re.I)
_AMT_OK = re.compile(r"^\d{1,3}(?:,\d{3})*\.\d{2}$|^\d+\.\d{2}$")
_TAILW = re.compile(r"^[^\sA-Za-z\u0e00-\u0e7f]{0,2}[\d.,]*\d[\d.,]*\S{0,2}$|^.{0,2}\d[\d.,]{2,}$")


def _reread_amounts(g, text, words):
    """อ่านซ้ำเฉพาะช่องตัวเลขท้ายบรรทัดที่เป็นป้ายยอดเงิน โดยตัดจากภาพเทา ใช้ Otsu ขยาย 2 เท่า และจำกัดตัวอักษรเป็นตัวเลข จุด จุลภาค
    ใช้แก้กรณีตัวอักษรหนาใหญ่ (เช่น ยอดสุทธิ) ถูกทำให้เพี้ยนจากการ threshold หรือตัวเลขหาย ถ้าผลอ่านซ้ำไม่เป็นรูปจำนวนเงิน จะไม่แก้อะไร"""
    from collections import defaultdict
    by = defaultdict(list)
    for w in words:
        by[w["line"]].append(w)
    lines = text.split("\n")
    extra = []
    for ws in by.values():
        ws.sort(key=lambda w: w["x"])
        if not _AMT_LABEL.search(" ".join(w["text"] for w in ws)):
            continue
        tail = []
        for w in reversed(ws):
            if _TAILW.match(w["text"]) and re.search(r"\d", w["text"]):
                tail.insert(0, w)
            else:
                break
        head = ws[: len(ws) - len(tail)]
        if not head:
            continue
        xs = max(w["x"] + w["w"] for w in head) + 4
        y0, y1 = min(w["y"] for w in ws), max(w["y"] + w["h"] for w in ws)
        crop = g[max(0, y0 - 20): y1 + 30, xs:]
        if crop.size == 0 or crop.shape[1] < 20:
            continue
        crop = cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        _, crop = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        crop = cv2.copyMakeBorder(crop, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
        try:
            new = pytesseract.image_to_string(crop, lang="eng", config="--psm 7 -c tessedit_char_whitelist=0123456789.,").strip().replace(" ", "")
        except Exception:
            continue
        if not _AMT_OK.match(new):
            continue
        old = " ".join(w["text"] for w in tail)
        if old == new or _AMT_OK.match(old.replace(" ", "")):
            continue  # ตัวเลขเดิมอ่านได้เป็นรูปจำนวนเงินอยู่แล้ว ไม่แก้
        first, last = head[0]["text"], head[-1]["text"]
        for i, l in enumerate(lines):
            if first in l and last in l and (not old or old in l):
                lines[i] = l.replace(old, new, 1) if old else l.rstrip() + " " + new
                break
        else:
            extra.append(" ".join(w["text"] for w in head) + " " + new)
    return "\n".join(lines + extra)


def ocr_header(img, lang="tha+eng", frac=0.3):
    """OCR ส่วนหัว 30% บนด้วย psm 11 (sparse text) อ่านชื่อชนิดเอกสารตัวใหญ่ที่ psm 6 มักอ่านเพี้ยน ใช้จำแนกชนิดเท่านั้น"""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return pytesseract.image_to_string(g[: int(g.shape[0] * frac)], lang=lang, config="--psm 11")


def _norm_name(x):
    return re.sub(r"\s+", "", x or "").replace("\u0e4d\u0e32", "\u0e33")


def reread_name(img, words, name):
    """อ่านบรรทัดชื่อร้านซ้ำหลายแบบ (ขยาย 1-3 เท่า × เทา/Otsu × tha+eng/tha, psm 7) แล้วโหวต
    ใช้ผลโหวตแทนเมื่อได้เสียงข้างมากชัดเจน (>=50% ของทุกผลที่อ่านได้) ไม่งั้นคงค่าเดิม
    แก้ปัญหา OCR ทำวรรณยุกต์/สระหาย ('พรินท์', 'กรลล', 'ซ์พพลาย') ในใบที่ภาพชัดพอ ใช้กับภาพเดียวเท่านั้น (พิกัดคำเป็นของภาพนั้น)"""
    if not name or not words:
        return name
    lines = collections.defaultdict(list)
    for w in words:
        lines[w["line"]].append(w)
    best = None
    target = _norm_name(name)
    for ws in lines.values():
        r = difflib.SequenceMatcher(None, _norm_name("".join(w["text"] for w in ws)), target).ratio()
        if best is None or r > best[0]:
            best = (r, ws)
    if not best or best[0] < 0.6:
        return name
    ws = best[1]
    g = _gray(img)
    H, W = g.shape
    x0, y0 = min(w["x"] for w in ws), min(w["y"] for w in ws)
    x1, y1 = max(w["x"] + w["w"] for w in ws), max(w["y"] + w["h"] for w in ws)
    pad = int((y1 - y0) * 0.4)
    crop = g[max(0, y0 - pad):min(H, y1 + pad), max(0, x0 - 30):min(W, x1 + 30)]
    if crop.size == 0:
        return name
    cands = [re.sub(r"\s+", " ", name).strip()]
    for sc in (1.0, 1.5, 2.0, 3.0):
        c = cv2.resize(crop, None, fx=sc, fy=sc, interpolation=cv2.INTER_CUBIC) if sc != 1 else crop
        c = cv2.copyMakeBorder(c, 15, 15, 15, 15, cv2.BORDER_CONSTANT, value=255)
        for mode in ("gray", "otsu"):
            p = c if mode == "gray" else cv2.threshold(c, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
            for lang in ("tha+eng", "tha"):
                try:
                    t = pytesseract.image_to_string(p, lang=lang, config="--psm 7")
                except Exception:
                    continue
                t = re.sub(r"\s+", " ", t).replace("\u0e4d\u0e32", "\u0e33").strip()
                if t:
                    cands.append(t)
    cnt = collections.Counter(_norm_name(c) for c in cands)
    top, n = cnt.most_common(1)[0]
    if n < 0.5 * len(cands) or top == target:
        return name
    spaced = collections.Counter(c for c in cands if _norm_name(c) == top)
    # tesseract บางรอบแทรกช่องว่างกลางคำ ('จำ กั ด') เลือกแบบที่จำนวนคำใกล้ชื่อเดิมที่สุด เสมอกันเลือกแบบที่พบบ่อยกว่า
    ref = len(name.split())
    return min(spaced, key=lambda c: (abs(len(c.split()) - ref), -spaced[c]))
