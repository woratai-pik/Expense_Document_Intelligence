"""กฎตรวจสอบต่อชนิดเอกสาร (required/checks มาจาก config/doc_types.json) ผลลัพธ์เป็น Lane A/B/C"""
from datetime import date
from decimal import Decimal
from .extract import config

TOL = Decimal("0.05")  # ค่าคลาดเคลื่อนปัดเศษ ปรับเป็น config ตามฝ่ายบัญชี


def D(f, k):
    v = f.get(k, {}).get("value")
    try:
        return Decimal(v) if v is not None else None
    except Exception:
        return None


def validate(ex, conf_threshold=60.0, field_conf=None, duplicate=False):
    f, res = ex["fields"], []
    dt = ex.get("doc_type")
    tcfg = config()["types"].get(dt) if dt else None

    def r(rule, ok, msg, lane_if_fail="B"):
        res.append({"rule": rule, "ok": ok, "message": msg, "lane_if_fail": lane_if_fail})

    if not tcfg:
        r("R0-type", False, "จำแนกชนิดเอกสารไม่ได้ (ไม่พบหัวเอกสาร) ผู้ตรวจต้องระบุชนิดเอง", "B")
        required, checks = ["issue_date", "total_amount"], ["sum"]
    else:
        required, checks = tcfg["required"], tcfg.get("checks", [])
    for k in required:
        r("R6-required", k in f, f"ต้องมีฟิลด์ {k}" + ("" if k in f else " — ไม่พบในเอกสาร ไม่เดาค่า"))
    if "issue_date" in f:
        y, m, d = map(int, f["issue_date"]["value"].split("-"))
        r("R3-date", date(y, m, d) <= date.today(), "วันที่ต้องไม่ใช่อนาคต")

    sub, vat, tot = D(f, "subtotal"), D(f, "vat_amount"), D(f, "total_amount")
    disc, svc = abs(D(f, "discount_amount") or Decimal(0)), D(f, "service_charge") or Decimal(0)  # ส่วนลดบนใบมักพิมพ์เป็น -25.00 ใช้ค่าสัมบูรณ์เสมอ
    included = "vat_included" in f
    implied_incl = False
    if "sum" in checks and tot is not None:
        if included:
            if sub is not None and vat is not None:
                c = sub + svc - disc
                f["calc_total"] = {"value": str(c), "source": "S"}
                r("R4-sum", abs(c - tot) <= TOL, f"เอกสารระบุราคารวม VAT: (subtotal+ค่าบริการ−ส่วนลด)={c} เทียบยอดรวม {tot}", "C")
            elif vat is not None:
                r("R4-vat-incl", vat <= tot, "ราคารวม VAT: VAT ต้องไม่เกินยอดรวม (ไม่มียอดก่อน VAT ให้เทียบ)")
        elif sub is not None:
            c = sub - disc + svc + (vat or Decimal(0))
            if vat and abs(c - tot) > TOL and abs(sub - disc + svc - tot) <= TOL and vat < tot / 5:
                # ยอดรวมเท่ากับ subtotal พอดี และมี VAT แสดงเป็นข้อมูล (เช่น 'ยอดก่อนภาษี 1,234.49 / VAT 86.41' แล้วรวม 1,320.90) = ราคารวม VAT แล้ว
                implied_incl = True
                f["calc_total"] = {"value": str(sub - disc + svc), "source": "S"}
                r("R4-sum", True, f"ยอดรวม {tot} เท่ากับ subtotal (ถือว่าราคารวม VAT {vat} แล้ว)", "C")
            else:
                f["calc_total"] = {"value": str(c), "source": "S"}
                r("R4-sum", abs(c - tot) <= TOL, f"subtotal−discount+ค่าบริการ+VAT={c} เทียบยอดในเอกสาร {tot}", "C")
    rate = D(f, "vat_rate_on_document")
    if rate is not None and vat is not None and sub is not None and "sum" in checks and not included and not implied_incl:
        exp = ((sub - disc + svc) * rate / 100).quantize(Decimal("0.01"))
        r("R5-vat-rate", abs(exp - vat) <= Decimal("0.5"), f"VAT ตามอัตราที่ระบุในเอกสาร {rate}% = {exp} เทียบ VAT ในเอกสาร {vat}", "C")
    items = [Decimal(i["line_amount"]) for i in ex["line_items"]]
    if "sum" in checks and items and sub is not None and not included:
        ok_lines = abs(sum(items) - sub) <= TOL or (tot is not None and abs(sum(items) - tot) <= TOL)  # รายการราคารวม VAT แล้ว ผลรวมจะเท่ายอดรวม
        r("R4-lines", ok_lines, f"ผลรวมรายการ={sum(items)} เทียบ subtotal {sub}" + (f" หรือยอดรวม {tot}" if tot is not None else ""))
    if "note_diff" in checks:
        o, c, df = D(f, "original_value"), D(f, "correct_value"), D(f, "difference")
        if None not in (o, c, df):
            r("R8-note-diff", abs(abs(o - c) - abs(df)) <= TOL, f"|(1)−(2)|={abs(o - c)} เทียบผลต่าง {df}", "C")
        elif tcfg:
            r("R8-note-diff", False, "ไม่พบมูลค่า (1)/(2)/ผลต่าง ครบ ให้ผู้ตรวจกรอก")
    if "note_total" in checks:
        df, tot2 = D(f, "difference"), tot
        rate = D(f, "vat_rate_on_document")
        if None not in (df, vat, tot2):
            r("R8-note-total", abs(abs(df) + abs(vat) - abs(tot2)) <= TOL, f"ผลต่าง+VAT={abs(df) + abs(vat)} เทียบยอดรวม {tot2}", "C")
            if rate is not None:
                r("R8-note-vat", abs(abs(df) * rate / 100 - abs(vat)) <= Decimal("0.5"), f"VAT ตามอัตราในเอกสาร {rate}% ของผลต่าง={abs(df) * rate / 100:.2f} เทียบ {vat}")
    if dt in ("full_tax_invoice", "abbreviated_tax_invoice") and vat is None and "vat_rate_on_document" not in f and not included:
        r("R5-vat", False, "ไม่พบ VAT ในเอกสาร ระบบไม่สมมติ 7% ให้ผู้ตรวจยืนยันว่าเอกสารนี้ไม่มี VAT/รวม VAT")
    for w in ex["warnings"]:
        if "checksum" in w:
            r("R1-tin", False, w + " [ข้อมูลประกอบ ไม่กระทบ Lane เพราะยังไม่ยืนยันว่า checksum ใช้กับนิติบุคคลได้]", None)
        else:
            r("R-warn", False, w)
    r("R7-dup", not duplicate, "ตรวจเอกสารซ้ำ (hash ไฟล์เดียวกัน)", "C")
    low = [k for k, c in (field_conf or {}).items() if c < conf_threshold]
    r("R9-conf", not low, "ความมั่นใจ OCR ต่ำ: " + ", ".join(low) if low else "ความมั่นใจผ่านเกณฑ์")

    fails = [x for x in res if not x["ok"] and x["lane_if_fail"] is not None]
    lane = "A" if not fails else ("C" if any(x["lane_if_fail"] == "C" for x in fails) else "B")
    return {"lane": lane, "results": res}
