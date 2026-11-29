"""ตรวจว่าไฟล์ที่อัปโหลดชัดพอจะอ่านได้หรือไม่ (ใช้แสดงป๊อปอัปให้อัปโหลดใหม่)
เกณฑ์ปรับได้ที่ THRESH และต้องสอบเทียบกับเอกสารจริงขององค์กรก่อนใช้งาน"""
import cv2, numpy as np

THRESH = {"sharp_min": 60.0, "bright_min": 90.0, "contrast_min": 15.0, "conf_min": 55.0, "words_min": 12}


def metrics(img, words):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    s = 1000.0 / g.shape[1]
    g = cv2.resize(g, None, fx=s, fy=s, interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
    confs = [w["conf"] for w in words]
    return {"sharpness": float(cv2.Laplacian(g, cv2.CV_64F).var()), "brightness": float(g.mean()),
            "contrast": float(g.std()), "mean_conf": float(np.mean(confs)) if confs else 0.0, "n_words": len(words)}


def check(images, words, extracted=None):
    """คืน {ok, reasons[], metrics} ถ้า ok=False ให้แจ้งผู้ใช้อัปโหลดใหม่"""
    m = metrics(images[0], words)
    T, reasons = THRESH, []
    if m["sharpness"] < T["sharp_min"]:
        reasons.append("ภาพเบลอหรือไม่คมชัด")
    if m["brightness"] < T["bright_min"] or m["contrast"] < T["contrast_min"]:
        reasons.append("ภาพมืดเกินไปหรือตัวหนังสือจางจนอ่านยาก")
    if m["n_words"] < T["words_min"] or m["mean_conf"] < T["conf_min"]:
        reasons.append("ระบบอ่านตัวอักษรได้น้อยหรือไม่มั่นใจ (อาจเห็นเอกสารไม่ครบทั้งใบ)")
    if extracted is not None and "total_amount" not in extracted["fields"]:
        reasons.append("ไม่พบยอดรวมที่อ่านได้ในเอกสาร")
    return {"ok": not reasons, "reasons": reasons, "metrics": m}
