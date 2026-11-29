import re
from decimal import Decimal

from . import ocr, extract, validate, store, quality

# เตรียมภาพ 3 แบบ อ่านทีละรอบ เลือกรอบที่ตัวเลขลงตัวกันที่สุด
PASSES = ("gray", "adaptive", "otsu")
FILL = ("seller_tax_id", "subtotal", "vat_amount", "total_amount", "issue_date", "document_no")
GOOD_SCORE = 10  # คะแนนที่ถือว่าลงตัวครบ หยุดอ่านรอบถัดไปได้


def _d(ex, k):
    try:
        return Decimal(ex["fields"][k]["value"])
    except Exception:
        return None


def consistency(ex):
    """คะแนนความน่าเชื่อถือของผลอ่านหนึ่งรอบ: ฟิลด์สำคัญครบ และตัวเลขลงตัวกันเอง (ยอดก่อนภาษี+VAT=ยอดรวม)"""
    sc = sum(1 for k in ("seller_tax_id", "issue_date", "document_no", "total_amount") if k in ex["fields"])
    sub, vat, tot = _d(ex, "subtotal"), _d(ex, "vat_amount"), _d(ex, "total_amount")
    if sub is not None and tot is not None:
        sc += 1
        if vat is not None and abs(sub + vat - tot) <= Decimal("0.05"):
            sc += 3
        elif vat is None and sub == tot:
            sc += 2
    items = [Decimal(i["line_amount"]) for i in ex["line_items"]]
    if items and sub is not None and abs(sum(items) - sub) <= Decimal("0.05"):
        sc += 2
    return sc


def read_images(images):
    """อ่านหลายรอบ เลือกรอบที่ตัวเลขลงตัวที่สุด แล้วเติมฟิลด์ที่ขาดจากรอบอื่น คืน (ข้อความ, คำ, ผลสกัด)"""
    header = "".join(ocr.ocr_header(im) + "\n" for im in images)
    runs = []
    for mode in PASSES:
        text, words = "", []
        try:
            for im in images:
                t, w = ocr.ocr_image(im, mode=mode)
                text += t + "\n"
                words += w
        except Exception:
            if runs:
                continue
            raise
        ex = extract.extract(text, header)
        runs.append((consistency(ex), text, words, ex))
        if runs[-1][0] >= GOOD_SCORE:
            break
    if not any("total_amount" in r[3]["fields"] for r in runs):
        # ไม่พบยอดรวมเลย: อาจเป็นแบบฟอร์มที่มีกรอบตารางซึ่ง OCR ข้ามไป ลองอ่านใหม่โดยลบเส้นตารางออกก่อน
        for mode in PASSES:
            try:
                text, words = "", []
                for im in images:
                    t, w = ocr.ocr_image(im, mode=mode, strip=True)
                    text += t + "\n"
                    words += w
                ex = extract.extract(text, header)
                runs.append((consistency(ex), text, words, ex))
                if "total_amount" in ex["fields"] and runs[-1][0] >= GOOD_SCORE:
                    break
            except Exception:
                continue
    runs.sort(key=lambda r: (-("total_amount" in r[3]["fields"]), -r[0]))
    _, text, words, ex = runs[0]
    tins = [r[3]["fields"]["seller_tax_id"]["value"] for r in runs if "seller_tax_id" in r[3]["fields"]]
    if len(set(tins)) > 1:  # แต่ละรอบอ่านเลขภาษีไม่ตรงกัน ใช้ค่าที่ได้เสียงข้างมาก (เสมอ = ใช้ของรอบที่ดีที่สุด)
        best = max(set(tins), key=lambda t: (tins.count(t), t == ex["fields"].get("seller_tax_id", {}).get("value")))
        if tins.count(best) > 1:
            ex["fields"]["seller_tax_id"] = dict(ex["fields"].get("seller_tax_id", {"raw": None}), value=best, source="vote")
    for _, _, _, other in runs[1:]:
        for k in FILL:
            if k not in ex["fields"] and k in other["fields"]:
                ex["fields"][k] = dict(other["fields"][k], source="merged")
    extract.finalize_totals(ex)
    nm = ex["fields"].get("seller_name")
    if nm and len(images) == 1:
        try:
            better = ocr.reread_name(images[0], words, nm["value"])
            if better and better != nm["value"]:
                ex["fields"]["seller_name"] = dict(nm, value=extract._clean_name(better), source="reread")
        except Exception:
            pass
    texts, exs = [r[1] for r in runs], [r[3] for r in runs]
    if len(images) == 1 and len(runs) < len(PASSES) and (ex["fields"].get("seller_name") or ex["line_items"]):
        done = {r for r in range(len(runs))}
        for mode in PASSES[len(runs):]:  # รอบที่ข้ามไปเพราะตัวเลขลงตัวแล้ว: อ่านเพิ่มเฉพาะเพื่อโหวตชื่อร้าน/ชื่อรายการ
            try:
                t, _w = ocr.ocr_image(images[0], mode=mode)
                texts.append(t); exs.append(extract.extract(t, header))
            except Exception:
                pass
    _vote_name(ex, texts)
    _vote_items(ex, exs)
    return text, words, ex


_BIZ = re.compile(r"^(?:ร้านอาหาร|ร้าน|บริษัท|บจก\.?|หจก\.?|ห้างหุ้นส่วนจำกัด)\s*")
_THAI = re.compile(r"[ก-๛]")


def _vote_name(ex, texts):
    """ชื่อร้านมักปรากฏซ้ำ (โลโก้ตัวใหญ่ + บรรทัดชื่อ) ถ้าส่วนชื่อหลักต่างจากข้อความอื่นที่อ่านได้ ให้เลือกตัวสะกดที่ปรากฏบ่อยสุดในทุกรอบ OCR
    ใช้เมื่อมีตัวเลือกที่ปรากฏซ้ำ >= 2 ครั้งและมากกว่าค่าเดิมเท่านั้น (ไม่แน่ใจ = คงค่าเดิม)"""
    import difflib, collections
    nm = ex["fields"].get("seller_name")
    if not nm:
        return
    full = nm["value"]
    m = _BIZ.match(full)
    prefix, core = (full[:m.end()], full[m.end():]) if m else ("", full)
    core = core.strip()
    if len(core) < 4 or not _THAI.search(core):
        return
    cnt = collections.Counter()
    for t in texts:
        seen = set()
        for line in t.splitlines():
            for n in (len(core) - 1, len(core), len(core) + 1):
                for i in range(0, max(0, len(line) - n + 1)):
                    c = line[i:i + n]
                    if len(_THAI.findall(c)) == n and c[0] not in "\u0e30-\u0e3a\u0e47-\u0e4e" and not re.match("[\u0e31\u0e34-\u0e3a\u0e47-\u0e4e]", c) and difflib.SequenceMatcher(None, core, c).ratio() >= 0.78:
                        seen.add(c)
        cnt.update(seen)
    if not cnt:
        return
    top = max(cnt.values())
    best = max((c for c, v in cnt.items() if v == top), key=lambda c: (difflib.SequenceMatcher(None, core, c).ratio(), len(c)))
    k = top
    if best != core and k >= 2 and k > cnt.get(core, 0):
        ex["fields"]["seller_name"] = dict(nm, value=(prefix + best).strip(), source="vote")


def _vote_items(ex, all_ex):
    """ชื่อรายการ: เลือกคำบรรยายที่อ่านเป็นภาษาไทยได้ดีที่สุดจากทุกรอบ โดยจับคู่รายการด้วย (ราคา/หน่วย, จำนวนเงิน) เดียวกัน"""
    for it in ex["line_items"]:
        best, bs = it["description"], None
        for o in all_ex:
            for j in o["line_items"]:
                if j["line_amount"] == it["line_amount"] and j.get("unit_price") == it.get("unit_price"):
                    d = j["description"]
                    junk = len(re.findall(r"[A-Za-z@~|_=*]", d))
                    sc = len(_THAI.findall(d)) - 3 * junk
                    if bs is None or sc > bs:
                        best, bs = d, sc
        d = re.sub(r"^[\W\d_]{1,4}\s+", "", best).strip(" ,.;:'\"»«|~-_")
        it["description"] = d or it["description"]


def field_conf(words, ex):
    """ความมั่นใจต่อฟิลด์ = ค่าต่ำสุดของ conf คำที่ตรงกับค่า raw/ค่าที่สกัดได้ (ประมาณการ ยังไม่ผ่านการสอบเทียบ)"""
    out = {}
    for k, v in ex["fields"].items():
        needle = str(v.get("raw") or v["value"]).replace(",", "")
        toks = [t for t in needle.split() if t]
        cs = [w["conf"] for w in words if any(t and (t in w["text"].replace(",", "") or w["text"].replace(",", "") in t) for t in toks)]
        if cs:
            out[k] = min(cs)
    return out


def process(path, db="receipts.db", user="system", store_dir="originals"):
    c = store.connect(db)
    digest = store.sha256(path)
    dup = store.is_duplicate(c, digest)
    text, words, ex = read_images(ocr.load_images(path))
    fc = field_conf(words, ex)
    val = validate.validate(ex, field_conf=fc, duplicate=bool(dup))
    if dup:
        return {"duplicate_of": dup["id"], "lane": "C", "validation": val, "extracted": ex}
    did = store.save(c, path, digest, text, ex, val, fc, store_dir, user)
    return {"document_id": did, "lane": val["lane"], "extracted": ex, "field_confidence": fc, "validation": val, "raw_text": text}


def analyze(path):
    """อ่านอย่างเดียว ไม่บันทึกไฟล์/ฐานข้อมูล (ใช้กับเว็บที่ไม่ควรเก็บข้อมูลผู้ใช้)"""
    import time
    t0 = time.perf_counter()
    images = ocr.load_images(path)
    text, words, ex = read_images(images)
    fc = field_conf(words, ex)
    val = validate.validate(ex, field_conf=fc)
    from . import outcome
    return {"text": text, "extracted": ex, "field_confidence": fc, "validation": val, "quality": quality.check(images, words, ex),
            "outcome": outcome.assess(ex, val, text), "elapsed_s": round(time.perf_counter() - t0, 2)}
